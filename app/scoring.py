"""Step 4: hard filters in code, criterion verdicts from the AI (or rules), score computed in code."""
from __future__ import annotations

import json
import re

from .llm import LLM, prompt
from .models import BatchScores, CriterionCheck, ScoreResult, SearchProfile

BIG4 = ["ey", "ernst & young", "pwc", "pricewaterhousecoopers", "deloitte", "kpmg"]
ALIASES = {
    "big 4": BIG4, "big 4 firms": BIG4,
    "cma": ["cma"], "cpa": ["cpa"], "cfa": ["cfa"],
    "sap": ["sap"], "oracle": ["oracle"], "ifrs": ["ifrs"], "power bi": ["power bi"],
    "excel": ["excel"], "fmcg": ["fmcg", "food", "beverage", "consumer goods"],
    "banks": ["bank", "banking", "banque", "cib", "qnb", "hsbc"],
}
DISPLAY = {"sap": "SAP", "oracle": "Oracle", "ifrs": "IFRS", "cma": "CMA", "cpa": "CPA", "cfa": "CFA",
           "power bi": "Power BI", "excel": "Excel", "fmcg": "FMCG"}
STOP = {"experience", "or", "and", "in", "progress", "reporting", "erp", "level", "passed", "advanced",
        "modelling", "a", "the", "of", "firms"}


def blob(c: dict) -> str:
    parts = [c.get("headline"), c.get("current_company"), c.get("industry"), c.get("education"),
             " ".join(c.get("skills") or []), " ".join(c.get("certifications") or []),
             " ".join(f"{e.get('title')} {e.get('company')}" for e in c.get("experience") or [])]
    return " ".join(p for p in parts if p).lower()


def _has(text: str, term: str) -> bool:
    return re.search(r"(?<![a-z])" + re.escape(term) + r"(?![a-z])", text) is not None


def _terms(criterion: str) -> list[list[str]]:
    """'SAP or Oracle ERP' -> [['sap'], ['oracle']] ; 'Big 4 experience' -> [BIG4]"""
    c = criterion.lower()
    groups = []
    for key, al in ALIASES.items():
        if _has(c, key):
            groups.append(al)
    if not groups:
        words = [w for w in re.findall(r"[a-z&+]+", c) if w not in STOP and len(w) > 2]
        groups = [[w] for w in words]
    return groups


def judge_years(c: dict, p: SearchProfile) -> CriterionCheck:
    y = c.get("years_experience")
    crit = next((m for m in p.must_haves if "year" in m.lower()), "years")
    if y is None:
        return CriterionCheck(criterion=crit, verdict="unknown", evidence="not stated")
    ok = (p.min_years is None or y >= p.min_years) and (p.max_years is None or y <= p.max_years)
    if not ok:
        return CriterionCheck(criterion=crit, verdict="no", evidence=f"{y} years")
    titles = " ".join([c.get("headline") or ""] + [e.get("title") or "" for e in c.get("experience") or []]).lower()
    if p.title_keywords and not any(k in titles for k in p.title_keywords):
        return CriterionCheck(criterion=crit, verdict="unknown", evidence=f"{y} years, not clearly in this field")
    return CriterionCheck(criterion=crit, verdict="yes", evidence=f"{y} years")


def judge_rules(c: dict, p: SearchProfile) -> ScoreResult:
    text = blob(c)
    musts: list[CriterionCheck] = []
    for m in p.must_haves:
        ml = m.lower()
        if "year" in ml:
            musts.append(judge_years(c, p))
        elif "degree" in ml:
            edu = (c.get("education") or "").lower()
            if not edu:
                musts.append(CriterionCheck(criterion=m, verdict="unknown", evidence="not stated"))
            else:
                ok = any(_has(edu, k) for k in p.degree_keywords)
                musts.append(CriterionCheck(criterion=m, verdict="yes" if ok else "no", evidence=c.get("education")))
        elif "based in" in ml or "location" in ml:
            loc = (c.get("location") or "").lower()
            if not loc:
                musts.append(CriterionCheck(criterion=m, verdict="unknown", evidence="not stated"))
            else:
                ok = any(l.lower() in loc for l in p.locations)
                musts.append(CriterionCheck(criterion=m, verdict="yes" if ok else "no", evidence=c.get("location")))
        else:
            ok = all(any(_has(text, t) for t in g) for g in _terms(m))
            musts.append(CriterionCheck(criterion=m, verdict="yes" if ok else "unknown", evidence=""))
    nices = []
    for n in p.nice_to_haves:
        hit = next((t for g in _terms(n) for t in g if _has(text, t)), None)
        nices.append(CriterionCheck(criterion=n, verdict="yes" if hit else "no",
                                    evidence=DISPLAY.get(hit, hit) if hit else "not stated"))
    target = any(any(_has(text, t) for g in _terms(x) for t in g) for x in p.target_companies_or_industries)
    return ScoreResult(must_haves=musts, nice_to_haves=nices, target_match=target,
                       reason=reason_line(c, musts, nices), hook=hooks(c)[0])


def compute_score(r: ScoreResult) -> tuple[int, int]:
    """Must-haves 60 (unknown = half), nice-to-haves 30, target company/industry 10. A failed must-have caps at 40."""
    m = r.must_haves
    must_pts = sum(1.0 if x.verdict == "yes" else 0.5 if x.verdict == "unknown" else 0 for x in m)
    score = 60 * must_pts / len(m) if m else 60
    n = r.nice_to_haves
    score += 30 * sum(x.verdict == "yes" for x in n) / len(n) if n else 0
    score += 10 if r.target_match else 0
    if any(x.verdict == "no" for x in m):
        score = min(score, 40)
    unknowns = sum(x.verdict == "unknown" for x in m)
    return round(score), unknowns


def reason_line(c: dict, musts, nices) -> str:
    bits = []
    y = c.get("years_experience")
    if y is not None:
        bits.append(f"{y} yr" if y == 1 else f"{y} yrs")
    exp = c.get("experience") or []
    big4 = next((e["company"] for e in exp if any(_has(e["company"].lower(), b) for b in BIG4)), None)
    cur = c.get("current_company")
    if cur:
        bits.append(f"at {cur}" if not bits else f"{bits.pop()} at {cur}")
    if big4 and big4 != cur:
        bits.append(f"ex-{big4}")
    yes_n = [x.evidence for x in nices if x.verdict == "yes" and x.evidence not in ("", "not stated")
             and x.evidence.lower() not in BIG4 + ["food", "beverage", "consumer goods"]]
    if yes_n:
        bits.append(", ".join(dict.fromkeys(yes_n)))
    gap = next((f"fails: {x.criterion.lower()}" for x in musts if x.verdict == "no"), None) \
        or next(("experience not clearly in this field" if "not clearly" in x.evidence
                 else f"unclear: {x.criterion.lower()}" for x in musts if x.verdict == "unknown"), None) \
        or next((f"no {x.criterion.split(' (')[0]}" for x in nices if x.verdict == "no"), None)
    line = ", ".join(bits)
    return (f"{line}; {gap}" if gap else line)[:110]


def hooks(c: dict, lang: str = "en") -> list[str]:
    """Hook phrases from longest to shortest, all built only from profile fields."""
    exp = c.get("experience") or []
    cur = exp[0] if exp else None
    prev = exp[1] if len(exp) >= 2 else None
    certs = list(c.get("certifications") or [])
    out = []
    if lang == "ar":
        if prev:
            out.append(f"انتقالك من {prev['company']} إلى {cur['company']}")
        if certs and cur:
            out.append(f"الـ {certs[0]} مع شغلك في {cur['company']}")
        if cur:
            out.append(f"شغلك كـ {cur['title']} في {cur['company']}")
            out.append(f"شغلك في {cur['company']}")
        out.append("خبرتك في المحاسبة")
        return list(dict.fromkeys(out))
    if prev:
        out.append(f"your move from {prev['title']} at {prev['company']} to {cur['title']} at {cur['company']}")
        out.append(f"your move from {prev['company']} to {cur['company']}")
    if certs and cur:
        out.append(f"your {certs[0]} alongside your work at {cur['company']}")
    if cur:
        out.append(f"your work as {cur['title']} at {cur['company']}")
        out.append(f"your work at {cur['company']}")
    out.append("your background in accounting")
    return list(dict.fromkeys(out))


def _role_brief(p: SearchProfile) -> dict:
    return {"must_haves": p.must_haves, "nice_to_haves": p.nice_to_haves, "min_years": p.min_years,
            "max_years": p.max_years, "locations": p.locations,
            "target_companies_or_industries": p.target_companies_or_industries}


def _public(c: dict) -> dict:
    return {k: v for k, v in c.items() if not k.startswith("_") and k not in ("provider_id",)}


def _complete(r: ScoreResult, p: SearchProfile) -> bool:
    """The model must return one verdict per criterion, in order; otherwise the rules are used."""
    return len(r.must_haves) == len(p.must_haves) and len(r.nice_to_haves) == len(p.nice_to_haves)


def score_batch(cands: list[dict], p: SearchProfile, llm: LLM, size: int = 8) -> list[tuple[ScoreResult, int, int]]:
    """Score many profiles with one AI call per `size` profiles (the free tier allows few calls a minute).
    Any profile the model skips or answers badly is scored by the rules instead."""
    verdicts: dict[str, ScoreResult] = {}
    if llm.enabled:
        for i in range(0, len(cands), max(1, size)):
            chunk = cands[i:i + size]
            user = json.dumps({"role": _role_brief(p), "profiles": [_public(c) for c in chunk]},
                              ensure_ascii=False, default=str, indent=1)
            out = llm.parse(system_prompt=prompt("scorer"), user=user, schema=BatchScores,
                            max_tokens=1200 * len(chunk))
            for r in (out.results if out else []):
                if _complete(r, p):
                    verdicts[r.public_id] = ScoreResult(**r.model_dump(exclude={"public_id"}))
    results = []
    for c in cands:
        res = verdicts.get(c["public_id"]) or judge_rules(c, p)
        s, unknowns = compute_score(res)
        results.append((res, s, unknowns))
    return results


def score_candidate(c: dict, p: SearchProfile, llm: LLM) -> tuple[ScoreResult, int, int]:
    return score_batch([c], p, llm)[0]
