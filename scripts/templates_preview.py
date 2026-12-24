"""Preview step 2: draft the 3 templates for a role and render them for one candidate,
for every application method, in English and Arabic. Nothing is saved or sent.

    uv run python scripts/templates_preview.py roles/senior_accountant.yaml [--offline]
"""
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import templates as tpl  # noqa: E402
from app.config import ROOT, llm_enabled, load_config, load_role_file  # noqa: E402
from app.db import connect  # noqa: E402
from app.intake import intake, load_role, save_role  # noqa: E402
from app.llm import LLM  # noqa: E402
from app.scoring import hooks  # noqa: E402

cfg = load_config(overrides={"storage": {"db_path": str(Path(tempfile.mkdtemp()) / "preview.db")}})
llm = LLM(cfg, llm_enabled(cfg) and "--offline" not in sys.argv)
raw = load_role_file(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else ROOT / "roles/senior_accountant.yaml")
conn = connect(cfg["storage"]["db_path"])
save_role(conn, raw, intake(raw, llm), datetime.now())
role = load_role(conn, raw["id"])
cand = {"public_id": "mariam-fathy", "name": "Mariam Fathy", "current_company": "PepsiCo Egypt", "certifications": ["CMA"],
        "experience": [{"company": "PepsiCo Egypt", "title": "Senior Accountant"}, {"company": "EY", "title": "Audit Senior"}]}
methods = {"link": "https://hireloop.example/jobs/demo", "email": "careers@hireloop.example", "linkedin_cv": None}
print(f"AI: {llm.label}")
for lang in ("en", "ar"):
    r = dict(role, language=lang)
    t = tpl.draft(r, llm, cfg)
    problems = tpl.template_problems(t)
    print(f"\n######## {lang.upper()} templates {'OK' if not problems else problems}")
    for kind in tpl.KINDS:
        body = getattr(t, kind)
        print(f"\n=== {kind} (template)\n{body}")
        for m in (["link"] if kind == "connection" else methods):
            rr = dict(r, apply_method=m, apply_value=methods[m])
            for h in hooks(cand, lang):      # longest true detail first; shorter ones if the note is too long
                text = tpl.fill(body, tpl.variables(rr, cand, h, cfg))
                probs = tpl.message_problems(text, kind, rr, cand, cfg)
                if not probs:
                    break
            print(f"--- rendered [{m}] {len(text)} chars {'OK' if not probs else probs}\n{text}")
