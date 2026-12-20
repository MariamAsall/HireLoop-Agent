"""Safety guard: every LinkedIn action passes through here first.

Daily/weekly caps (with warm-up), working hours, human-like gaps, the kill switch, auto-pause,
and allowlist mode. Counts come from the action_log table, so they survive restarts.
"""
from __future__ import annotations

import logging
import random
import time
from datetime import date, datetime, timedelta

from .db import get_setting, set_setting

log = logging.getLogger(__name__)
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
CAP_KEYS = {"invite": "invites_per_day", "message": "messages_per_day",
            "profile_view": "profile_views_per_day", "search": "searches_per_day"}


class Blocked(Exception):
    """The guard said no. `reason` is shown in logs and the dashboard."""


class Guard:
    def __init__(self, cfg: dict, conn, clock, allowlist: set[str], adapter_is_test_double: bool,
                 sleep=time.sleep):
        self.cfg, self.conn, self.clock = cfg, conn, clock
        self.allowlist = allowlist
        self.test_double = adapter_is_test_double
        self.sleep = sleep
        self.account = cfg["linkedin"]["account_id"]

    # ---- state ----
    def now(self) -> datetime:
        return self.clock.now()

    def today(self) -> str:
        return self.now().date().isoformat()

    def paused_reason(self) -> str | None:
        if self.cfg["safety"]["kill_switch"] or get_setting(self.conn, "kill_switch", False):
            return "kill switch is on"
        p = get_setting(self.conn, f"paused:{self.account}")
        return f"account paused: {p}" if p else None

    def pause(self, reason: str) -> None:
        log.error("PAUSING account %s: %s", self.account, reason)
        set_setting(self.conn, f"paused:{self.account}", reason)

    def in_active_hours(self) -> bool:
        p = self.cfg["pacing"]
        n = self.now()
        if DAYS[n.weekday()] not in p["active_days"]:
            return False
        hhmm = n.strftime("%H:%M")
        return p["active_start"] <= hhmm < p["active_end"]

    def factor(self) -> float:
        """Caps multiplier: warm-up for a new account, times slow mode when acceptance is weak."""
        lim = self.cfg["limits"]
        f = 1.0
        started = self.cfg["linkedin"].get("account_started")
        if started:
            started = started if isinstance(started, date) else date.fromisoformat(str(started))
            if (self.now().date() - started).days < lim["warmup_days"]:
                f *= lim["warmup_factor"]
        if self.slow_reason():
            f *= float(self.cfg["safety"].get("slow_down_factor", 0.5))
        return f

    def slow_reason(self) -> str | None:
        return get_setting(self.conn, f"slow:{self.account}")

    def cap(self, action: str) -> int:
        return int(self.cfg["limits"][CAP_KEYS[action]] * self.factor())

    def used(self, action: str, day: str | None = None) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM action_log WHERE account_id=? AND action=? AND day=? AND ok=1",
                                 (self.account, action, day or self.today())).fetchone()[0]

    def used_week(self, action: str) -> int:
        since = (self.now().date() - timedelta(days=6)).isoformat()
        return self.conn.execute("SELECT COUNT(*) FROM action_log WHERE account_id=? AND action=? AND day>=? AND ok=1",
                                 (self.account, action, since)).fetchone()[0]

    def remaining(self, action: str) -> int:
        left = self.cap(action) - self.used(action)
        if action == "invite":
            week = int(self.cfg["limits"]["invites_per_week"] * self.factor())
            left = min(left, week - self.used_week("invite"))
        return max(0, left)

    # ---- checks ----
    def check(self, action: str, public_id: str | None = None, write: bool = True) -> None:
        if write:
            r = self.paused_reason()
            if r:
                raise Blocked(r)
            if not self.in_active_hours():
                raise Blocked("outside active hours")
            if public_id and self.cfg["linkedin"]["allowlist_mode"] and not self.test_double \
                    and public_id not in self.allowlist:
                raise Blocked(f"{public_id} is not on the test allowlist")
        if action in CAP_KEYS and self.remaining(action) <= 0:
            raise Blocked(f"daily cap reached for {action}")

    def record(self, action: str, ok: bool = True, detail: str = "") -> None:
        n = self.now()
        self.conn.execute("INSERT INTO action_log(account_id, action, day, at, ok, detail) VALUES(?,?,?,?,?,?)",
                          (self.account, action, n.date().isoformat(), n.isoformat(), int(ok), detail[:500]))
        self.conn.commit()

    def pace(self) -> None:
        p = self.cfg["pacing"]
        gap = random.uniform(p["min_gap_seconds"], p["max_gap_seconds"]) * float(p["scale"])
        if gap > 0:
            self.sleep(gap)

    def check_health(self) -> None:
        """Adaptive safety. Once enough invites are out, judge the acceptance rate:
        - below the pause floor (20%): stop all sending until a human clears it;
        - below the slow-down line (35%): halve every cap until acceptance recovers;
        - otherwise: normal caps again. LinkedIn treats low acceptance as a spam signal, so the agent
          backs off on its own before LinkedIn has a reason to restrict the account."""
        s = self.cfg["safety"]
        rows = self.conn.execute(
            "SELECT COUNT(*) AS n, SUM(CASE WHEN connected_at IS NOT NULL THEN 1 ELSE 0 END) AS acc "
            "FROM role_candidates WHERE invited_at IS NOT NULL AND invited_at <= ?",
            ((self.now() - timedelta(days=3)).isoformat(),)).fetchone()
        n, acc = rows["n"] or 0, rows["acc"] or 0
        if n < s["auto_pause_min_invites"]:
            return
        rate = acc / n
        if rate < s["auto_pause_acceptance_below"]:
            self.pause(f"acceptance rate {acc}/{n} below {s['auto_pause_acceptance_below']:.0%}")
        elif rate < s.get("slow_down_acceptance_below", 0):
            if not self.slow_reason():
                log.warning("Slowing down: acceptance %s/%s", acc, n)
            set_setting(self.conn, f"slow:{self.account}",
                        f"acceptance {rate:.0%} under {s['slow_down_acceptance_below']:.0%}, caps halved")
        elif self.slow_reason():
            set_setting(self.conn, f"slow:{self.account}", None)
