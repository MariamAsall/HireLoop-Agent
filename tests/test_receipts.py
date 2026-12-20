"""Message receipts and tracking: every sent message carries where its parts came from and the checks it passed."""
import csv
import json

from app.receipts import render
from app.sheets import export


def receipts(env, kind=None):
    q = "SELECT kind, text, sources_json FROM messages WHERE direction='out'" + (f" AND kind='{kind}'" if kind else "")
    return [(k, t, json.loads(s) if s else None) for k, t, s in env.conn.execute(q)]


def test_every_sent_message_has_a_receipt(env):
    env.run_days(6)
    sent = receipts(env)
    assert sent and all(r is not None for _, _, r in sent)


def test_job_receipt_traces_facts_to_the_jd_and_the_link_to_the_role(env):
    env.run_days(3)
    kind, text, rec = receipts(env, "job")[0]
    parts = {p["part"]: p for p in rec["parts"]}
    assert parts["facts_line"]["source"].startswith("JD facts block")
    assert "application method 'link'" in parts["cta"]["source"]
    checks = {c["check"]: c["result"] for c in rec["checks"]}
    assert "from the JD" in checks["every number comes from the JD or the profile"]
    assert "Nile Harvest Foods" in checks["confidential client and sister companies not named"]


def test_personal_line_is_traced_to_profile_fields(env):
    env.run_days(1)
    _, text, rec = receipts(env, "connection")[0]
    hook = next(p for p in rec["parts"] if p["part"] == "hook")
    assert hook["value"] in text and "experience" in hook["source"]
    assert "Template approved by test" in render(rec)


def test_tracking_sheet_has_one_row_per_person_per_role(env):
    env.run_days(4)
    out = export(env.cfg, env.conn)
    rows = list(csv.DictReader(open(env.cfg["storage"]["export_dir"] + "/tracking.csv")))
    assert "wrote" in out[0] and rows
    assert len({(r["role_id"], r["candidate"]) for r in rows}) == len(rows)
