"""Feature 13: HireLoop's talent pool is checked before LinkedIn, with retention and do-not-contact rules."""
from datetime import timedelta

from app import pool
from app import templates as tpl
from app.config import ROOT, load_role_file
from app.intake import intake, load_role, save_role

NEW_CLIENT = "pharos-senior-accountant"


def open_new_client_role(env):
    role = load_role_file(ROOT / "roles" / "pharos_senior_accountant.yaml")
    save_role(env.conn, role, intake(role, env.llm), env.clock.now())
    tpl.save_drafts(env.conn, role["id"], tpl.draft(load_role(env.conn, role["id"]), env.llm, env.cfg))
    tpl.approve(env.conn, role["id"], "test", env.clock.now())
    return load_role(env.conn, role["id"])


def after_first_client(env, days_later=28):
    """Run the two Nile roles for 12 days, then jump ahead and open a role for a second client."""
    env.run_days(12)
    env.clock.set(env.clock.now() + timedelta(days=days_later - 12))
    return open_new_client_role(env)


def actions_today(env, action):
    return env.conn.execute("SELECT COUNT(*) FROM action_log WHERE action=? AND day=?",
                            (action, env.guard.today())).fetchone()[0]


def test_new_role_is_filled_from_the_pool_without_searching(env):
    role = after_first_client(env)
    env.agent.source(role)
    rows = env.conn.execute("SELECT source FROM role_candidates WHERE role_id=?", (NEW_CLIENT,)).fetchall()
    assert len(rows) == role["target_count"]
    assert {r[0] for r in rows} == {"pool"}
    assert actions_today(env, "search") == 0 and actions_today(env, "profile_view") == 0


def test_pool_never_offers_open_conversations_not_interested_or_recent_applicants(env):
    env.run_days(12)
    env.clock.set(env.clock.now() + timedelta(days=2))        # applications are only days old
    role = open_new_client_role(env)
    offered = {c["public_id"] for c in pool.candidates(env.conn, env.cfg, env.clock.now(), role["id"], set())}
    barred = {r[0] for r in env.conn.execute(
        "SELECT c.linkedin_id FROM role_candidates rc JOIN candidates c ON c.id=rc.candidate_id "
        "WHERE rc.status IN ('invited','connected','messaged','followed_up','replied','not_interested','applied')")}
    assert barred and not (offered & barred)


def test_existing_connection_gets_no_invite_and_a_fitting_greeting(env):
    role = after_first_client(env)
    env.run_days(1)
    rows = env.conn.execute("SELECT invited_at, connected_at FROM role_candidates WHERE role_id=?",
                            (NEW_CLIENT,)).fetchall()
    assert rows and all(r[0] is None and r[1] for r in rows)       # nobody re-invited
    jobs = env.conn.execute(
        "SELECT m.text, m.sources_json FROM messages m JOIN role_candidates rc ON rc.id=m.role_candidate_id "
        "WHERE rc.role_id=? AND m.kind='job'", (role["id"],)).fetchall()
    assert jobs and all("good to be in touch again" in j[0] and "Thanks for connecting" not in j[0] for j in jobs)
    assert all("in touch again" in j[1] for j in jobs)              # the receipt says the greeting changed
    assert all("Pharos" not in j[0] for j in jobs)                  # still confidential


def test_replies_go_to_the_new_role_not_the_old_one(env):
    after_first_client(env)
    env.run_days(3)
    applied = env.conn.execute("SELECT COUNT(*) FROM role_candidates WHERE role_id=? AND status='applied'",
                               (NEW_CLIENT,)).fetchone()[0]
    assert applied > 0


def test_forget_deletes_a_person_everywhere_and_blocks_them(env):
    env.run_days(4)
    assert pool.forget(env.conn, "mariam-fathy", env.clock.now()) == "Mariam Fathy"
    for sql in ("SELECT COUNT(*) FROM candidates WHERE linkedin_id='mariam-fathy'",
                "SELECT COUNT(*) FROM screened WHERE linkedin_id='mariam-fathy'"):
        assert env.conn.execute(sql).fetchone()[0] == 0
    env.conn.execute("DELETE FROM screened")                         # force a full re-screen
    env.agent.source(load_role(env.conn, "nile-senior-accountant"))
    assert env.conn.execute("SELECT COUNT(*) FROM candidates WHERE linkedin_id='mariam-fathy'").fetchone()[0] == 0
    assert "mariam" not in env.conn.execute("SELECT group_concat(id_hash) FROM do_not_contact").fetchone()[0]


def test_prune_deletes_expired_profiles_but_not_open_conversations(env):
    env.run_days(1)
    old = (env.clock.now() - timedelta(days=400)).isoformat()
    env.conn.execute("UPDATE candidates SET last_seen_at=?", (old,))
    open_ids = {r[0] for r in env.conn.execute(
        "SELECT candidate_id FROM role_candidates WHERE status IN ('found','invited','connected','messaged')")}
    n = pool.prune(env.conn, env.cfg, env.clock.now())
    left = {r[0] for r in env.conn.execute("SELECT id FROM candidates")}
    assert n > 0 and left == open_ids


def test_stale_pool_profiles_are_read_again_before_scoring(env):
    role = after_first_client(env)
    stale = (env.clock.now() - timedelta(days=45)).isoformat()
    env.conn.execute("UPDATE candidates SET last_seen_at=?", (stale,))
    env.agent.source(role)
    assert actions_today(env, "profile_view") > 0 and actions_today(env, "search") == 0
    fresh = env.conn.execute("SELECT COUNT(*) FROM candidates WHERE last_seen_at > ?", (stale,)).fetchone()[0]
    assert fresh > 0


def test_pool_can_be_switched_off(make_env):
    env = make_env(overrides={"talent_pool": {"enabled": False}})
    role = after_first_client(env)
    env.agent.source(role)
    assert actions_today(env, "search") > 0
    assert not env.conn.execute("SELECT 1 FROM role_candidates WHERE source='pool'").fetchall()
