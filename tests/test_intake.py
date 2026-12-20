"""Step 1: the JD and the form inputs become a search profile and a facts block."""
from datetime import datetime

from app.config import ROOT, load_role_file
from app.db import connect
from app.intake import intake, load_role, rule_intake, save_role

ROLE = load_role_file(ROOT / "roles/senior_accountant.yaml")


def test_rules_build_a_search_profile():
    p = rule_intake(ROLE)
    assert "Senior Accountant" in p.titles and len(p.titles) > 3
    assert (p.min_years, p.max_years) == (4, 6)
    assert "New Cairo" in p.locations and "Giza" in p.locations
    assert p.must_haves == ROLE["must_haves"] and p.nice_to_haves == ROLE["nice_to_haves"]


def test_facts_come_only_from_the_jd():
    f = rule_intake(ROLE).facts
    assert f.work_mode == "on site" and f.employment_type == "full time"
    assert f.salary is None                                  # the JD states no salary
    assert "Private medical insurance" in f.benefits


def test_confidential_client_name_never_in_facts():
    f = rule_intake(ROLE).facts
    assert ROLE["client"]["name"] not in f.model_dump_json()
    assert f.company_description == "a leading FMCG manufacturer in Egypt"


def test_ai_output_cannot_change_the_teams_lists_or_leak_the_name():
    class FakeLLM:
        enabled = True

        def parse(self, *, schema, **kw):
            p = rule_intake(ROLE)
            p.must_haves = ["something the AI made up"]
            p.facts.company_description = "Nile Harvest Foods"
            return p
    p = intake(ROLE, FakeLLM())
    assert p.must_haves == ROLE["must_haves"]
    assert "Nile Harvest" not in p.facts.company_description


def test_jd_can_be_a_file(tmp_path):
    (tmp_path / "jd.txt").write_text(ROLE["jd"])
    role_file = tmp_path / "role.yaml"
    role_file.write_text("id: x\ntitle: Senior Accountant\njd_file: jd.txt\n")
    assert load_role_file(role_file)["jd"].startswith("Senior Accountant - Cairo")


def test_role_is_saved_and_loaded(tmp_path):
    conn = connect(str(tmp_path / "t.db"))
    save_role(conn, ROLE, rule_intake(ROLE), datetime(2026, 12, 20, 9))
    r = load_role(conn, "nile-senior-accountant")
    assert r["client_name"] == "Nile Harvest Foods" and r["apply_method"] == "link"
    assert r["profile"].min_years == 4 and r["client_visible"] is False