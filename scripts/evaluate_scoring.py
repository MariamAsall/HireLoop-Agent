"""Measure how well the agent's scoring agrees with a human on real CVs.

Works with any CSV of CVs. The column names of the public Kaggle "Resume Dataset"
(https://www.kaggle.com/datasets/snehaanbhawal/resume-dataset, file Resume.csv: ID, Resume_str, Category)
are the defaults.

1. Pick CVs and write a labelling sheet:
     uv run python scripts/evaluate_scoring.py sample --cvs Resume.csv --out eval/my_labels.csv \
         --categories ACCOUNTANT FINANCE BANKING --n 30
2. Open eval/my_labels.csv, read each CV and type good, maybe or no in the `label` column
   (good = you would contact them, maybe = borderline, no = not a fit). Do this BEFORE step 3.
3. Score the same CVs with the agent and compare:
     uv run python scripts/evaluate_scoring.py score --cvs Resume.csv --labels eval/my_labels.csv
   With GEMINI_API_KEY in .env it uses the AI scorer; add --offline to use the rule fallback only.

The agent's 0-100 score is turned into the same three labels: 60 or more = good (the agent would contact
them), 41-59 = maybe, 40 or less = no (a failed must-have caps the score at 40).
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

csv.field_size_limit(10_000_000)
LABELS = ["no", "maybe", "good"]


def read_cvs(path: Path, id_col: str, text_col: str, cat_col: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if rows and (id_col not in rows[0] or text_col not in rows[0]):
        sys.exit(f"{path} needs the columns {id_col!r} and {text_col!r}; it has {list(rows[0])}")
    return [{"id": str(r[id_col]).strip(), "text": " ".join(str(r[text_col]).split()),
             "category": (r.get(cat_col) or "").strip()} for r in rows]


def bucket(score: int) -> str:
    return "good" if score >= 60 else "maybe" if score > 40 else "no"


def cmd_sample(a) -> None:
    cvs = read_cvs(Path(a.cvs), a.id_col, a.text_col, a.cat_col)
    if a.categories:
        wanted = {c.upper() for c in a.categories}
        cvs = [c for c in cvs if c["category"].upper() in wanted]
    random.Random(a.seed).shuffle(cvs)
    picked = cvs[:a.n]
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ID", "category", "label", "cv_preview"])
        for c in picked:
            w.writerow([c["id"], c["category"], "", c["text"][:600]])
    print(f"Wrote {len(picked)} CVs to {out}. Fill in the label column (good / maybe / no), then run `score`.")


def profile_from_cv(cv: dict, with_text: bool) -> dict:
    """A CV as the scorer sees a profile. The AI reads the whole text; the rule fallback reads the same text
    through the headline field, since a raw CV has no structured fields."""
    p = {"public_id": cv["id"], "name": None, "headline": cv["text"][:6000], "location": None,
         "current_company": None, "industry": None, "years_experience": None, "education": None,
         "skills": [], "certifications": [], "experience": []}
    if with_text:
        p["headline"] = None
        p["cv_text"] = cv["text"][:12000]
    return p


def spearman(x: list[float], y: list[float]) -> float | None:
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(v):
            j = i
            while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2
            i = j + 1
        return r
    if len(x) < 3:
        return None
    rx, ry = ranks(x), ranks(y)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else None


def metrics(rows: list[dict]) -> dict:
    n = len(rows)
    exact = sum(r["label"] == r["agent"] for r in rows)
    contact = sum((r["label"] == "good") == (r["agent"] == "good") for r in rows)
    tp = sum(r["label"] == "good" and r["agent"] == "good" for r in rows)
    pred, actual = sum(r["agent"] == "good" for r in rows), sum(r["label"] == "good" for r in rows)
    rho = spearman([LABELS.index(r["label"]) for r in rows], [r["score"] for r in rows])
    confusion = {h: {g: sum(r["label"] == h and r["agent"] == g for r in rows) for g in LABELS} for h in LABELS}
    return {"cvs": n, "exact_agreement": exact / n if n else 0, "contact_agreement": contact / n if n else 0,
            "precision_good": tp / pred if pred else None, "recall_good": tp / actual if actual else None,
            "spearman": rho, "confusion": confusion}


def cmd_score(a) -> None:
    from app.config import llm_enabled, load_config, load_role_file
    from app.intake import intake
    from app.llm import LLM
    from app.scoring import score_batch

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    cfg = load_config()
    if a.offline:
        cfg["llm"]["enabled"] = False
    llm = LLM(cfg, llm_enabled(cfg))

    with open(a.labels, newline="", encoding="utf-8") as f:
        labels = {str(r["ID"]).strip(): (r.get("label") or "").strip().lower() for r in csv.DictReader(f)}
    bad = {k: v for k, v in labels.items() if v not in LABELS}
    if bad:
        sys.exit(f"Every CV needs a label of good, maybe or no. Missing or wrong for: {', '.join(list(bad)[:10])}")
    cvs = [c for c in read_cvs(Path(a.cvs), a.id_col, a.text_col, a.cat_col) if c["id"] in labels]
    missing = set(labels) - {c["id"] for c in cvs}
    if missing:
        sys.exit(f"These labelled IDs are not in {a.cvs}: {', '.join(sorted(missing)[:10])}")

    if llm.enabled:
        _patient(llm, a.retries, a.wait)
    role = load_role_file(a.role)
    profile = intake(role, llm)
    print(f"Scoring {len(cvs)} CVs for '{role['title']}' with {llm.label}...")
    profiles = [profile_from_cv(c, llm.enabled) for c in cvs]
    scored = score_batch(profiles, profile, llm, size=a.batch)

    if llm.enabled and not llm.intake_ok and not a.allow_fallback:
        sys.exit("\nGemini could not read the role (it is busy), so the backup rules built the requirements. "
                 "Nothing was saved. Try again later or try another model with GEMINI_MODEL=...")
    if llm.enabled and llm.scored < len(cvs) and not a.allow_fallback:
        sys.exit(f"\nGemini scored only {llm.scored} of {len(cvs)} CVs; the rest would use the backup rules, which "
                 "would mix two scorers in one result. Nothing was saved. Try again later, try another model with "
                 "GEMINI_MODEL=..., or add --allow-fallback to accept a mixed result.")

    rows = []
    for cv, (res, score, _unknowns) in zip(cvs, scored):
        rows.append({"ID": cv["id"], "category": cv["category"], "label": labels[cv["id"]], "score": score,
                     "agent": bucket(score), "reason": (res.reason or "").lstrip("; ")})
    m = metrics(rows)

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    out.with_suffix(".json").write_text(json.dumps({"scorer": llm.label, "role": role["title"], **m}, indent=2))

    pct = lambda v: "n/a" if v is None else f"{v:.0%}"  # noqa: E731
    print(f"\nScorer: {llm.label}   CVs: {m['cvs']}")
    print(f"Same label as you (good / maybe / no):    {pct(m['exact_agreement'])}")
    print(f"Same contact decision (good vs not):      {pct(m['contact_agreement'])}")
    print(f"Precision on 'good' (agent's picks right): {pct(m['precision_good'])}")
    print(f"Recall on 'good' (your picks it found):    {pct(m['recall_good'])}")
    print(f"Rank correlation (Spearman):              {'n/a' if m['spearman'] is None else f'{m['spearman']:.2f}'}")
    print("\nConfusion (rows = you, columns = agent):")
    print(f"{'':>8}" + "".join(f"{g:>8}" for g in LABELS))
    for h in LABELS:
        print(f"{h:>8}" + "".join(f"{m['confusion'][h][g]:>8}" for g in LABELS))
    print(f"\nPer-CV results: {out}   Summary: {out.with_suffix('.json')}")


def _patient(llm, retries: int, wait: float) -> None:
    """Gemini's free tier often answers 503 (busy). Retry each call a few times with growing waits, and count
    how many CVs the AI actually scored, so a run that silently fell back to rules can be refused."""
    import time
    from app.models import BatchScores

    original = llm.parse
    llm.scored = 0
    llm.intake_ok = False

    def parse(**kw):
        for attempt in range(retries + 1):
            out = original(**kw)
            if out is not None:
                if kw.get("schema") is BatchScores:
                    llm.scored += len(out.results)
                else:
                    llm.intake_ok = True
                return out
            if attempt < retries:
                delay = wait * (attempt + 1)
                print(f"  Gemini did not answer, trying again in {delay:.0f}s ({attempt + 1}/{retries})", flush=True)
                time.sleep(delay)
        return None

    llm.parse = parse


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("sample", "score"):
        s = sub.add_parser(name)
        s.add_argument("--cvs", required=True, help="CSV with one CV per row")
        s.add_argument("--id-col", default="ID")
        s.add_argument("--text-col", default="Resume_str")
        s.add_argument("--cat-col", default="Category")
    s = sub.choices["sample"]
    s.add_argument("--out", default="eval/my_labels.csv")
    s.add_argument("--n", type=int, default=30)
    s.add_argument("--categories", nargs="*", help="only these categories, e.g. ACCOUNTANT FINANCE")
    s.add_argument("--seed", type=int, default=7)
    s = sub.choices["score"]
    s.add_argument("--labels", required=True, help="CSV with ID and label (good / maybe / no)")
    s.add_argument("--role", default=str(ROOT / "eval" / "roles" / "accountant.yaml"))
    s.add_argument("--out", default="eval/results.csv")
    s.add_argument("--batch", type=int, default=5, help="CVs per AI call")
    s.add_argument("--offline", action="store_true", help="use the rule fallback, no AI calls")
    s.add_argument("--retries", type=int, default=4, help="extra tries per AI call when Gemini is busy")
    s.add_argument("--wait", type=float, default=20, help="seconds before the first retry (grows each time)")
    s.add_argument("--allow-fallback", action="store_true",
                   help="report even if some CVs had to be scored by the backup rules")
    a = ap.parse_args(argv)
    cmd_sample(a) if a.cmd == "sample" else cmd_score(a)


if __name__ == "__main__":
    main()
