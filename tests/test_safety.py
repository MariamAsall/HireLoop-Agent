"""The rules the brief says matter as much as features: caps, pacing windows, no duplicates, stop at no."""
from collections import Counter
from datetime import timedelta

from app import templates as tpl
from app.adapters.base import LinkedInError
from app.db import set_setting
from app.guard import Blocked, Guard
from app.intake import load_role


def invites_per_day(env):
    return Counter(r[0] for r in env.conn.execute("SELECT day FROM action_log WHERE action='invite' AND ok=1"))


def test_daily_invite_cap_is_respected(make_env):
    env = make_env(overrides={"limits": {"invites_per_day": 5}})
    env.run_days(6)
    per_day = invites_per_day(env)
    assert per_day and max(per_day.values()) <= 5


def test_warmup_halves_caps(make_env):
    env = make_env(overrides={"linkedin": {"account_started": "2026-12-18"}})
    assert env.guard.cap("invite") == 7      # 15 x 0.5
    env.run_days(1)
    assert max(invites_per_day(env).values()) <= 7


def test_weekly_invite_cap(make_env):
    env = make_env(overrides={"limits": {"invites_per_day": 15, "invites_per_week": 10}})
    env.run_days(7)
    assert sum(invites_per_day(env).values()) <= 10


def test_nothing_sent_outside_working_hours(env):
    env.clock.set(env.clock.now().replace(hour=20))           # Sunday 20:00
    env.agent.run_once()
    assert not env.conn.execute("SELECT 1 FROM action_log WHERE action IN ('invite','message')").fetchall()
    env.clock.set(env.clock.now() + timedelta(days=5, hours=-8))  # Friday 12:00
    env.agent.run_once()
    assert not env.conn.execute("SELECT 1 FROM action_log WHERE action IN ('invite','message')").fetchall()


def test_every_write_is_inside_working_hours(env):
    env.run_days(10)
    for (at,) in env.conn.execute("SELECT at FROM action_log WHERE action IN ('invite','message','withdraw')"):
        t = at[11:16]
        assert "09:00" <= t < "18:00", at


def test_kill_switch_stops_all_sending(env):
    set_setting(env.conn, "kill_switch", True)
    env.run_days(3)
    assert not env.conn.execute("SELECT 1 FROM action_log WHERE action IN ('invite','message')").fetchall()


def test_no_sending_before_templates_approved(make_env):
    env = make_env(approve=False)
    env.run_days(2)
    assert not env.conn.execute("SELECT 1 FROM action_log WHERE action IN ('invite','message')").fetchall()


def test_not_interested_stops_for_good(env):
    env.run_days(12)
    rows = dict((r[0], r[2]) for r in env.statuses("nile-senior-accountant"))
    assert rows["salma-mostafa"] == "not_interested"
    rc = env.conn.execute("SELECT rc.id FROM role_candidates rc JOIN candidates c ON c.id=rc.candidate_id "
                          "WHERE c.linkedin_id='salma-mostafa'").fetchone()["id"]
    kinds = [r[0] for r in env.conn.execute("SELECT kind FROM messages WHERE role_candidate_id=? AND direction='out' "
                                            "ORDER BY id", (rc,))]
    assert kinds == ["connection", "job"]           # no follow-up after the no


def test_at_most_one_follow_up_per_person(env):
    env.run_days(12)
    counts = Counter(r[0] for r in env.conn.execute(
        "SELECT role_candidate_id FROM messages WHERE kind='follow_up'"))
    assert counts and max(counts.values()) == 1
    jobs = Counter(r[0] for r in env.conn.execute("SELECT role_candidate_id FROM messages WHERE kind='job'"))
    assert max(jobs.values()) == 1


def test_one_person_never_hears_about_two_roles_of_one_client(env):
    env.run_days(12)
    contacted = Counter(r[0] for r in env.statuses() if r[2] not in ("found", "skipped"))
    assert contacted and max(contacted.values()) == 1


def test_exclusions_are_never_contacted(env):
    env.run_days(5)
    ids = {r[0] for r in env.statuses()}
    assert "ali-sayed" not in ids        # works at the client
    assert "heba-fouad" not in ids       # works at a sister company


def test_low_scores_are_never_contacted(env):
    env.run_days(5)
    for (s,) in env.conn.execute("SELECT score FROM role_candidates"):
        assert s >= env.cfg["workflow"]["min_score_to_contact"]


def test_connection_notes_fit_limit_and_have_no_links(env):
    env.run_days(2)
    notes = [r[0] for r in env.conn.execute("SELECT text FROM messages WHERE kind='connection'")]
    assert notes
    for n in notes:
        assert len(n) <= env.cfg["linkedin"]["note_char_limit"]
        assert "http" not in n and "@" not in n


def test_confidential_client_name_never_sent(env):
    env.run_days(12)
    for (t,) in env.conn.execute("SELECT text FROM messages WHERE direction='out'"):
        for name in ("Nile Harvest", "Delta Dairy"):
            assert name not in t


def test_message_matches_application_method(env):
    env.run_days(3)
    for (role_id, text) in env.conn.execute(
            "SELECT rc.role_id, m.text FROM messages m JOIN role_candidates rc ON rc.id=m.role_candidate_id WHERE kind='job'"):
        if role_id == "nile-senior-accountant":
            assert "https://hireloop.example/jobs/senior-accountant-cairo" in text
        else:
            assert "careers@hireloop.example" in text


def test_on_hold_stops_sourcing_and_reopen_resumes(env):
    env.conn.execute("UPDATE roles SET status='on_hold' WHERE id='nile-senior-accountant'")
    env.conn.commit()
    env.run_days(1)
    assert not env.statuses("nile-senior-accountant")
    env.conn.execute("UPDATE roles SET status='open' WHERE id='nile-senior-accountant'")
    env.conn.commit()
    env.run_days(1)
    assert env.statuses("nile-senior-accountant")


def test_linkedin_warning_pauses_account(env):
    env.li.fail_next = "You've reached the weekly invitation limit"
    env.agent.run_once()
    assert env.guard.paused_reason()
    before = env.conn.execute("SELECT COUNT(*) FROM action_log WHERE ok=1 AND action='invite'").fetchone()[0]
    env.clock.advance(hours=1)
    env.agent.run_once()
    after = env.conn.execute("SELECT COUNT(*) FROM action_log WHERE ok=1 AND action='invite'").fetchone()[0]
    assert before == after == 0


def test_allowlist_blocks_real_profiles(env):
    g = Guard(env.cfg, env.conn, env.clock, {"test-profile-one"}, adapter_is_test_double=False)
    g.check("invite", "test-profile-one")
    try:
        g.check("invite", "someone-real")
        raise AssertionError("should have been blocked")
    except Blocked as b:
        assert "allowlist" in str(b)


def test_fact_check_rejects_invented_numbers_and_leaks(env):
    role = load_role(env.conn, "nile-senior-accountant")
    cand = {"name": "Mariam Fathy", "public_id": "x"}
    assert tpl.message_problems("Salary is 45,000 EGP", "job", role, cand, env.cfg)
    assert tpl.message_problems("This role is at Nile Harvest Foods", "job", role, cand, env.cfg)
    assert tpl.message_problems("apply at https://evil.example", "job", role, cand, env.cfg)
    assert not tpl.message_problems("Hours are 9:00 to 17:00", "job", role, cand, env.cfg)


def test_questions_answered_from_jd_and_salary_escalated(env):
    env.run_days(4)
    flags = {r[0]: r[1] for r in env.conn.execute(
        "SELECT c.linkedin_id, rc.human_note FROM role_candidates rc JOIN candidates c ON c.id=rc.candidate_id "
        "WHERE rc.needs_human=1")}
    assert "salary" in flags.get("ahmed-tarek", "")
    answers = [r[0] for r in env.conn.execute("SELECT text FROM messages WHERE kind='answer'")]
    assert any("on site" in a for a in answers) and any("Sunday to Thursday" in a for a in answers)


def test_cv_in_chat_is_logged(env):
    env.run_days(4)
    r = env.conn.execute("SELECT rc.status, rc.cv_ref FROM role_candidates rc JOIN candidates c ON c.id=rc.candidate_id "
                         "WHERE c.linkedin_id='nour-hassan'").fetchone()
    assert r["status"] == "applied" and r["cv_ref"].endswith(".pdf")


def test_stale_invites_are_withdrawn(env):
    env.run_days(23, step=6)
    rows = dict((r[0], r[2]) for r in env.statuses("nile-senior-accountant"))
    assert rows["hana-ibrahim"] == "withdrawn"


def test_working_days_skip_the_egyptian_weekend():
    from datetime import datetime
    from app.clock import CAIRO, add_working_days
    wed = datetime(2026, 12, 23, 11, tzinfo=CAIRO)
    days = ["sun", "mon", "tue", "wed", "thu"]
    assert add_working_days(wed, 2, days).strftime("%a %d") == "Sun 27"     # Thu, (Fri, Sat skipped), Sun
    assert add_working_days(wed, 1, days).strftime("%a") == "Thu"


def test_follow_up_waits_two_working_days(env):
    env.run_days(14)
    for (m, f) in env.conn.execute("SELECT messaged_at, followed_up_at FROM role_candidates WHERE followed_up_at IS NOT NULL"):
        from datetime import datetime
        from app.clock import add_working_days
        assert datetime.fromisoformat(f) >= add_working_days(datetime.fromisoformat(m), 2, env.cfg["pacing"]["active_days"])


def test_shared_candidate_goes_to_the_role_they_fit_best(env):
    """Assumption 8: someone found for two roles of one client is kept only for the higher-scoring role."""
    from app.db import upsert_candidate
    cid = upsert_candidate(env.conn, env.li.get_profile("mariam-fathy"))
    env.conn.execute("INSERT INTO role_candidates(role_id, candidate_id, score, status, hook) "
                     "VALUES('nile-financial-analyst', ?, 61, 'found', '[]')", (cid,))
    env.agent.source(load_role(env.conn, "nile-senior-accountant"))
    rows = dict(((r[1], r[2]) for r in env.statuses() if r[0] == "mariam-fathy"))
    assert rows == {"nile-financial-analyst": "skipped", "nile-senior-accountant": "found"}


def test_contacted_candidate_never_moves_roles(env):
    from app.db import upsert_candidate
    cid = upsert_candidate(env.conn, env.li.get_profile("mariam-fathy"))
    env.conn.execute("INSERT INTO role_candidates(role_id, candidate_id, score, status, hook) "
                     "VALUES('nile-financial-analyst', ?, 61, 'invited', '[]')", (cid,))
    env.agent.source(load_role(env.conn, "nile-senior-accountant"))
    assert [r[1] for r in env.statuses() if r[0] == "mariam-fathy"] == ["nile-financial-analyst"]


def test_without_notes_invites_are_blank_and_job_message_is_personal(make_env):
    """Assumption 3 fallback: free accounts get ~5 notes a month, so invite without one and personalise later."""
    env = make_env(overrides={"linkedin": {"invite_notes": False}})
    env.run_days(4)
    notes = [inv["note"] for inv in env.li.state["invites"].values()]
    assert notes and all(n == "" for n in notes)
    jobs = [m[0] for m in env.conn.execute("SELECT text FROM messages WHERE kind='job'")]
    assert jobs and all("I noticed" in j for j in jobs)
