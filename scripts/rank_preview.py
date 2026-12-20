"""Preview steps 3-4 on the mock LinkedIn: search, hard filters, score, rank. No outreach, no database.

    uv run python scripts/rank_preview.py roles/senior_accountant.yaml          # AI if GEMINI_API_KEY is set
    uv run python scripts/rank_preview.py roles/senior_accountant.yaml --offline
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.adapters.mock import MockLinkedIn  # noqa: E402
from app.clock import Clock  # noqa: E402
from app.config import llm_enabled, load_config, load_role_file  # noqa: E402
from app.intake import intake  # noqa: E402
from app.llm import LLM  # noqa: E402
from app.scoring import score_batch  # noqa: E402
from app.search import build_queries  # noqa: E402

role = load_role_file(sys.argv[1] if len(sys.argv) > 1 else "roles/senior_accountant.yaml")
cfg = load_config()
llm = LLM(cfg, llm_enabled(cfg) and "--offline" not in sys.argv)
print(f"AI: {llm.label}\n")
profile = intake(role, llm)
blocked = [role["client"]["name"], *role["client"].get("sister_companies", []), *role.get("exclusions", [])]
plan = build_queries(profile, llm, blocked)
li = MockLinkedIn(str(Path(tempfile.mkdtemp()) / "mock.json"), Clock())
found = {}
for q in plan.queries:
    print(f"search: {q.boolean}  [{q.location}]")
    for r in li.search_people(q, limit=50):
        found.setdefault(r["public_id"], r)
full = [li.get_profile(pid) for pid in found]
excluded = [p for p in full if any(b.lower() in (p["current_company"] or "").lower() for b in blocked)]
to_score = [p for p in full if p not in excluded]
results = score_batch(to_score, profile, llm, int(cfg["llm"].get("score_batch_size", 8)))
ranked = sorted(zip(to_score, results), key=lambda x: (-x[1][1], x[1][2]))
floor = cfg["workflow"]["min_score_to_contact"]
print(f"\n{len(found)} found, {len(excluded)} excluded (client or sister company), {len(ranked)} scored\n")
for i, (p, (res, score, _)) in enumerate(ranked, 1):
    print(f"{i:>2}. {score:>3} {'contact' if score >= floor else 'skip   '}  {p['name']:<18} {res.reason}")
for p in excluded:
    print(f" -  excluded         {p['name']:<18} works at {p['current_company']}")
