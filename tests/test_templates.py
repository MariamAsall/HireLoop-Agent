"""Step 2 and the message checks: one-time approval, 3 methods x 2 languages, the AI fills only the slot,
and nothing with an invented fact or a confidential name can be sent."""
from datetime import datetime

import pytest

from app import templates as tpl
from app.config import ROOT, load_config, load_role_file
from app.db import connect
from app.intake import load_role, rule_intake, save_role

NOW = datetime(2026, 12, 20, 9)
P = {"public_id": "mariam-fathy", "name": "Mariam Fathy", "current_company": "PepsiCo Egypt",
     "certifications": ["CMA"], "experience": [{"company": "PepsiCo Egypt", "title": "Senior Accountant"},
                                               {"company": "EY", "title": "Audit Senior"}]}


class NoAI:
    enabled = False

    def parse(self, **kw):
        return None


class SlotAI:
    enabled = True

    def __init__(self, hook):
        self.hook = hook

    def parse(self, *, schema, **kw):
        return schema(hook=self.hook)


@pytest.fixture
def ctx(tmp_path):
    cfg = load_config(ROOT / "config.yaml", {"storage": {"db_path": str(tmp_path / "t.db")}})
    conn = connect(cfg["storage"]["db_path"])
    raw = load_role_file(ROOT / "roles/senior_accountant.yaml")
    save_role(conn, raw, rule_intake(raw), NOW)
    role = load_role(conn, raw["id"])
    tpl.save_drafts(conn, role["id"], tpl.draft(role, NoAI(), cfg))
    return cfg, conn, role


def test_nothing_is_approved_until_a_human_approves(ctx):
    cfg, conn, role = ctx
    assert not tpl.approved(conn, role["id"])
    assert tpl.approve(conn, role["id"], "Ayah", NOW) == []
    assert tpl.approved(conn, role["id"])


def test_editing_a_template_needs_valid_placeholders(ctx):
    cfg, conn, role = ctx
    probs = tpl.approve(conn, role["id"], "Ayah", NOW, {"job": "Hi {first_name}, apply here {salary}"})
    assert any("placeholders" in p for p in probs) and any("{cta}" in p for p in probs)


@pytest.mark.parametrize("method,value,expect", [
    ("link", "https://hireloop.example/jobs/x", "https://hireloop.example/jobs/x"),
    ("email", "careers@hireloop.example", "careers@hireloop.example"),
    ("linkedin_cv", None, "reply here with your CV"),
])
def test_job_message_changes_with_the_application_method(ctx, method, value, expect):
    cfg, conn, role = ctx
    r = dict(role, apply_method=method, apply_value=value)
    text = tpl.fill(tpl.load_templates(conn, role["id"])["job"]["body"], tpl.variables(r, P, "", cfg))
    assert expect in text
    assert tpl.message_problems(text, "job", r, P, cfg) == []


def test_arabic_messages_use_the_teams_arabic_facts(ctx):
    cfg, conn, role = ctx
    r = dict(role, language="ar")
    text = tpl.fill(tpl.DEFAULTS["ar"].job, tpl.variables(r, P, "", cfg))
    assert "محاسب أول" in text and "Nile Harvest" not in text


def test_connection_note_fits_the_limit_and_names_no_client(ctx):
    cfg, conn, role = ctx
    tpl.approve(conn, role["id"], "Ayah", NOW)
    text, probs = tpl.personalize("connection", role, P, ["your move from EY to PepsiCo Egypt"], conn, cfg, NoAI())
    assert text and len(text) <= cfg["linkedin"]["note_char_limit"] and "Nile Harvest" not in text


def test_checks_catch_leaks_and_invented_facts(ctx):
    cfg, conn, role = ctx
    assert any("confidential" in p for p in tpl.message_problems("Join Nile Harvest Foods", "job", role, P, cfg))
    assert any("number" in p for p in tpl.message_problems("Salary is 45000 EGP", "job", role, P, cfg))
    assert any("link" in p for p in tpl.message_problems("See https://evil.example", "job", role, P, cfg))
    assert any("chars" in p for p in tpl.message_problems("x" * 250, "connection", role, P, cfg))


def test_ai_fills_only_the_slot_and_invented_facts_are_rejected(ctx):
    cfg, conn, role = ctx
    tpl.approve(conn, role["id"], "Ayah", NOW)
    body = tpl.load_templates(conn, role["id"])["connection"]["body"]
    text, _ = tpl.personalize("connection", role, P, ["your work at PepsiCo Egypt"], conn, cfg,
                              SlotAI("your move from EY into PepsiCo Egypt"))
    assert "your move from EY into PepsiCo Egypt" in text
    assert text.startswith(body.split("{")[0])                 # approved wording untouched
    text, _ = tpl.personalize("connection", role, P, ["your work at PepsiCo Egypt"], conn, cfg,
                              SlotAI("your leadership at Vodafone"))
    assert "Vodafone" not in text and "your work at PepsiCo Egypt" in text
