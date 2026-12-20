"""The safety guard on its own: caps, warm-up, working hours, kill switch, allowlist, auto-pause."""
from datetime import datetime, timedelta

import pytest

from app.clock import CAIRO, Clock
from app.config import ROOT, load_config
from app.db import connect, set_setting
from app.guard import Blocked, Guard

SUNDAY_10AM = datetime(2026, 12, 20, 10, 0, tzinfo=CAIRO)


@pytest.fixture
def make(tmp_path):
    def _make(overrides=None, test_double=True, allowlist=()):
        over = {"storage": {"db_path": str(tmp_path / "t.db")}, "linkedin": {"account_started": "2026-11-01"}}
        for k, v in (overrides or {}).items():
            over.setdefault(k, {}).update(v)
        cfg = load_config(ROOT / "config.yaml", over)
        return Guard(cfg, connect(cfg["storage"]["db_path"]), Clock(SUNDAY_10AM), set(allowlist), test_double,
                     sleep=lambda s: None)
    return _make


def test_daily_cap(make):
    g = make({"limits": {"invites_per_day": 3}})
    for _ in range(3):
        g.check("invite", "x")
        g.record("invite")
    with pytest.raises(Blocked, match="daily cap"):
        g.check("invite", "x")


def test_weekly_cap(make):
    g = make({"limits": {"invites_per_day": 10, "invites_per_week": 4}})
    for day in range(2):
        g.clock.set(SUNDAY_10AM + timedelta(days=day))
        for _ in range(2):
            g.record("invite")
    g.clock.set(SUNDAY_10AM + timedelta(days=2))
    assert g.remaining("invite") == 0


def test_warmup_halves_caps(make):
    g = make({"linkedin": {"account_started": "2026-12-18"}})
    assert g.cap("invite") == 7 and g.cap("message") == 12


def test_working_hours_and_days(make):
    g = make()
    g.check("invite", "x")                                     # Sunday 10:00
    g.clock.set(SUNDAY_10AM.replace(hour=19))
    with pytest.raises(Blocked, match="active hours"):
        g.check("invite", "x")
    g.clock.set(SUNDAY_10AM + timedelta(days=5))                # Friday
    with pytest.raises(Blocked, match="active hours"):
        g.check("message", "x")


def test_kill_switch_and_pause(make):
    g = make()
    set_setting(g.conn, "kill_switch", True)
    with pytest.raises(Blocked, match="kill switch"):
        g.check("invite", "x")
    set_setting(g.conn, "kill_switch", False)
    g.pause("LinkedIn warning")
    with pytest.raises(Blocked, match="paused"):
        g.check("message", "x")


def test_reading_is_allowed_while_paused(make):
    g = make()
    g.pause("test")
    g.check("search", write=False)                              # searches/views still counted, not blocked


def test_allowlist_mode_on_a_real_account(make):
    g = make(test_double=False, allowlist=["teammate-1"])
    g.check("invite", "teammate-1")
    with pytest.raises(Blocked, match="allowlist"):
        g.check("invite", "real-candidate")


def test_pacing_waits_between_actions(make):
    waits = []
    g = make()
    g.sleep = waits.append
    g.pace()
    assert 45 <= waits[0] <= 180


def _invites(g, n, accepted):
    g.conn.execute("INSERT OR IGNORE INTO clients(id, name) VALUES(1, 'Acme')")
    g.conn.execute("INSERT OR IGNORE INTO roles(id, client_id, title, jd_text, must_haves, nice_to_haves, target_companies,"
                   " exclusions, target_count, apply_method, client_visible, status, created_at)"
                   " VALUES('r', 1, 't', 'jd', '[]', '[]', '[]', '[]', 40, 'link', 0, 'open', 'x')")
    g.conn.execute("DELETE FROM role_candidates")
    old = (SUNDAY_10AM - timedelta(days=5)).isoformat()
    for i in range(n):
        g.conn.execute("INSERT OR IGNORE INTO candidates(id, linkedin_id) VALUES(?, ?)", (i + 1, f"p{i}"))
        g.conn.execute("INSERT INTO role_candidates(role_id, candidate_id, status, invited_at, connected_at)"
                       " VALUES('r', ?, 'invited', ?, ?)", (i + 1, old, old if i < accepted else None))


def test_adaptive_safety_slows_down_then_recovers(make):
    g = make()
    _invites(g, 20, accepted=6)                                 # 30%: weak, not critical
    g.check_health()
    assert g.slow_reason() and g.cap("invite") == 7 and not g.paused_reason()
    _invites(g, 20, accepted=12)                                # 60%: healthy again
    g.check_health()
    assert not g.slow_reason() and g.cap("invite") == 15


def test_very_low_acceptance_pauses(make):
    g = make()
    _invites(g, 20, accepted=2)
    g.check_health()
    assert "acceptance" in g.paused_reason()
