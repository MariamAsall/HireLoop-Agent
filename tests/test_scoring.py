"""Step 4: hard filters and criterion verdicts, with the score computed in code."""
import json

from app.config import ROOT, load_role_file
from app.intake import rule_intake
from app.models import CriterionCheck, ScoreResult
from app.scoring import compute_score, judge_rules

P = {p["public_id"]: p for p in json.loads((ROOT / "fixtures/mock_profiles.json").read_text())}
SA = rule_intake(load_role_file(ROOT / "roles/senior_accountant.yaml"))


def cc(v):
    return CriterionCheck(criterion="x", verdict=v)


def test_rubric_weights():
    full = ScoreResult(must_haves=[cc("yes")] * 3, nice_to_haves=[cc("yes")] * 4, target_match=True, reason="", hook="")
    assert compute_score(full)[0] == 100
    unknown = ScoreResult(must_haves=[cc("yes"), cc("yes"), cc("unknown")], nice_to_haves=[cc("no")] * 4,
                          target_match=False, reason="", hook="")
    assert compute_score(unknown) == (50, 1)


def test_failed_must_have_caps_at_40():
    r = ScoreResult(must_haves=[cc("no"), cc("yes"), cc("yes")], nice_to_haves=[cc("yes")] * 4, target_match=True,
                    reason="", hook="")
    assert compute_score(r)[0] == 40


def test_rules_on_known_profiles():
    assert compute_score(judge_rules(P["mariam-fathy"], SA))[0] == 100
    assert compute_score(judge_rules(P["ramy-ezzat"], SA))[0] == 40      # Alexandria
    assert compute_score(judge_rules(P["waleed-hosny"], SA))[0] == 40    # 14 years
    s, unknowns = compute_score(judge_rules(P["sherif-hamdy"], SA))       # years not stated
    assert unknowns == 1 and s < 60


def test_hook_uses_only_profile_facts():
    r = judge_rules(P["mariam-fathy"], SA)
    assert "EY" in r.hook and "PepsiCo" in r.hook


def test_batch_scoring_uses_one_call_per_batch_and_rules_for_gaps():
    """The AI scores profiles in batches; a profile it skips or answers incompletely is scored by the rules."""
    from app.models import BatchScores, ScoredProfile
    from app.scoring import score_batch
    cands = [{k: v for k, v in p.items() if k != "_mock"} for p in list(P.values())[:5]]

    class FakeLLM:
        enabled, calls = True, 0

        def parse(self, *, user, **kw):
            FakeLLM.calls += 1
            first = cands[0]
            good = ScoredProfile(public_id=first["public_id"],
                                 must_haves=[cc("yes") for _ in SA.must_haves],
                                 nice_to_haves=[cc("yes") for _ in SA.nice_to_haves],
                                 target_match=True, reason="ai", hook="ai hook")
            bad = ScoredProfile(public_id=cands[1]["public_id"], must_haves=[], nice_to_haves=[],
                                target_match=False, reason="incomplete", hook="x")
            return BatchScores(results=[good, bad]) if first["public_id"] in user else BatchScores(results=[])

    out = score_batch(cands, SA, FakeLLM(), size=3)
    assert FakeLLM.calls == 2                        # 5 profiles, batches of 3
    assert out[0][0].reason == "ai" and out[0][1] == 100
    assert out[1][0].reason == judge_rules(cands[1], SA).reason   # incomplete answer -> rules


def test_rule_queries_cover_target_industries():
    from app.search import rule_queries
    plan = rule_queries(SA)
    assert 2 <= len(plan.queries) <= 5
    assert any(q.company_filter for q in plan.queries)          # Big 4 query
    assert all("intern" not in q.keywords.lower() for q in plan.queries)
