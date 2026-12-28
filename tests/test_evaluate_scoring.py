"""The CV evaluation script: label mapping, metrics, and an offline run on the sample CVs."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("evaluate_scoring", ROOT / "scripts" / "evaluate_scoring.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


def test_bucket_matches_contact_threshold():
    assert [ev.bucket(s) for s in (100, 60, 59, 41, 40, 0)] == ["good", "good", "maybe", "maybe", "no", "no"]


def test_metrics():
    rows = [{"label": "good", "agent": "good", "score": 90}, {"label": "maybe", "agent": "good", "score": 70},
            {"label": "no", "agent": "no", "score": 30}, {"label": "good", "agent": "maybe", "score": 55}]
    m = ev.metrics(rows)
    assert m["exact_agreement"] == 0.5 and m["contact_agreement"] == 0.5
    assert m["precision_good"] == 0.5 and m["recall_good"] == 0.5
    assert m["confusion"]["good"]["maybe"] == 1 and round(m["spearman"], 2) == 0.63


def test_offline_run_on_sample(tmp_path, capsys):
    out = tmp_path / "results.csv"
    ev.main(["score", "--cvs", str(ROOT / "eval" / "sample_cvs.csv"), "--labels",
             str(ROOT / "eval" / "sample_labels.csv"), "--offline", "--out", str(out)])
    summary = json.loads(out.with_suffix(".json").read_text())
    assert summary["cvs"] == 4 and summary["scorer"] == "offline rules"
    assert "Same contact decision" in capsys.readouterr().out


def test_sample_writes_label_sheet(tmp_path):
    out = tmp_path / "labels.csv"
    ev.main(["sample", "--cvs", str(ROOT / "eval" / "sample_cvs.csv"), "--out", str(out), "--n", "2",
             "--categories", "ACCOUNTANT"])
    lines = out.read_text().splitlines()
    assert lines[0] == "ID,category,label,cv_preview" and len(lines) == 3


def test_ai_path_sends_full_cv_text(tmp_path, monkeypatch):
    """With the AI on, each CV goes to the scorer as `cv_text`, and the AI's verdicts decide the score."""
    from app.llm import LLM
    from app.models import BatchScores, SearchProfile

    seen = []

    def fake_parse(self, *, system_prompt, user, schema, **kw):
        if schema is SearchProfile:
            return None                                   # intake falls back to rules
        data = json.loads(user)
        seen.extend(data["profiles"])
        must, nice = data["role"]["must_haves"], data["role"]["nice_to_haves"]
        yes = lambda c, v: {"criterion": c, "verdict": v, "evidence": ""}  # noqa: E731
        return BatchScores(results=[{
            "public_id": p["public_id"], "target_match": False, "reason": "ai", "hook": "x",
            "must_haves": [yes(c, "yes" if p["public_id"] == "s1" else "no") for c in must],
            "nice_to_haves": [yes(c, "yes") for c in nice]} for p in data["profiles"]])

    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(LLM, "parse", fake_parse)
    monkeypatch.setattr("time.sleep", lambda s: None)
    out = tmp_path / "r.csv"
    ev.main(["score", "--cvs", str(ROOT / "eval" / "sample_cvs.csv"), "--labels",
             str(ROOT / "eval" / "sample_labels.csv"), "--out", str(out), "--allow-fallback"])
    assert len(seen) == 4 and all("cv_text" in p and not p["headline"] for p in seen)
    rows = out.read_text().splitlines()[1:]
    assert rows[0].startswith("s1,ACCOUNTANT,good,90,good,ai")


def test_refuses_mixed_result_when_gemini_is_busy(tmp_path, monkeypatch):
    """If the AI keeps failing, the script retries, then stops instead of mixing AI and rule scores."""
    import pytest
    from app.llm import LLM

    calls = []
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(LLM, "parse", lambda self, **kw: calls.append(kw["schema"].__name__))
    monkeypatch.setattr("time.sleep", lambda s: None)
    out = tmp_path / "r.csv"
    with pytest.raises(SystemExit) as e:
        ev.main(["score", "--cvs", str(ROOT / "eval" / "sample_cvs.csv"), "--labels",
                 str(ROOT / "eval" / "sample_labels.csv"), "--out", str(out), "--retries", "2"])
    assert "could not read the role" in str(e.value) and not out.exists()
    assert calls.count("SearchProfile") == 3        # the role call is retried too
    assert calls.count("BatchScores") == 3          # first try + 2 retries
