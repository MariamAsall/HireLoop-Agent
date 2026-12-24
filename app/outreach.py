"""Steps 3 to 9 as one state machine. `Agent.run_once()` does whatever is due right now, within the caps.

Statuses move forward only: found -> invited -> connected -> messaged -> followed_up -> replied -> applied,
with end states not_interested, no_response, withdrawn (and skipped for people the team removes).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

from . import pool
from . import templates as tpl
from .adapters.base import LinkedInAdapter, LinkedInError
from .clock import add_working_days
from .db import OPEN_STATES, candidate_dict, get_setting, set_setting, upsert_candidate
from .guard import Blocked, Guard
from .intake import load_role
from .llm import LLM
from .replies import decide
from .scoring import hooks, score_batch
from .search import build_queries

log = logging.getLogger(__name__)


class Agent:
    def __init__(self, cfg: dict, conn, clock, adapter: LinkedInAdapter, guard: Guard, llm: LLM):
        self.cfg, self.conn, self.clock, self.li, self.guard, self.llm = cfg, conn, clock, adapter, guard, llm
        self.events: list[str] = []   # human-readable run log

    # ---------- helpers ----------
    def now(self) -> datetime:
        return self.clock.now()

    def note(self, msg: str) -> None:
        log.info(msg)
        self.events.append(f"{self.now():%a %d %b %H:%M} {msg}")

    def set_status(self, rc_id: int, status: str, **fields) -> None:
        cols = {"status": status, **fields}
        sets = ", ".join(f"{k}=?" for k in cols)
        self.conn.execute(f"UPDATE role_candidates SET {sets} WHERE id=?", (*cols.values(), rc_id))
        self.conn.commit()

    def log_msg(self, rc_id: int, direction: str, kind: str, text: str, classification: str | None = None,
                receipt: dict | None = None) -> None:
        self.conn.execute("INSERT INTO messages(role_candidate_id, direction, kind, text, classification, sources_json,"
                          " sent_at) VALUES(?,?,?,?,?,?,?)",
                          (rc_id, direction, kind, text, classification,
                           json.dumps(receipt, ensure_ascii=False) if receipt else None, self.now().isoformat()))
        self.conn.commit()

    def open_roles(self) -> list[dict]:
        return [load_role(self.conn, r["id"]) for r in
                self.conn.execute("SELECT id FROM roles WHERE status='open' ORDER BY created_at")]

    def rows(self, role_id: str, status: str):
        return self.conn.execute(
            "SELECT rc.*, c.linkedin_id, c.name FROM role_candidates rc JOIN candidates c ON c.id=rc.candidate_id "
            "WHERE rc.role_id=? AND rc.status=? ORDER BY rc.score DESC, rc.unknowns ASC", (role_id, status)).fetchall()

    def cand(self, candidate_id: int) -> dict:
        return candidate_dict(self.conn.execute("SELECT * FROM candidates WHERE id=?", (candidate_id,)).fetchone())

    def _write(self, action: str, public_id: str, fn):
        """Run one LinkedIn write through the guard: check -> pace -> act -> record. Returns result or None."""
        try:
            self.guard.check(action, public_id)
        except Blocked as b:
            return Blocked(str(b))
        if self.cfg["linkedin"]["dry_run"] and not self.li.is_test_double:
            self.guard.record(action, True, f"DRY RUN {public_id}")
            self.note(f"[dry run] would {action} {public_id}")
            return f"dry-{action}"
        self.guard.pace()
        try:
            res = fn()
        except LinkedInError as e:
            self.guard.record(action, False, str(e))
            if e.warning:
                self.guard.pause(f"LinkedIn warning on {action}: {e}")
            self.note(f"FAILED {action} for {public_id}: {e}")
            return None
        self.guard.record(action, True, public_id)
        return res

    # ---------- step 3-4: source ----------
    def contacted_count(self, role_id: str) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM role_candidates WHERE role_id=? AND status NOT IN "
                                 "('found','skipped')", (role_id,)).fetchone()[0]

    def blocked_ids(self, role: dict) -> set[int]:
        """Candidate ids that must not be picked for this role:
        - anyone with a row for this role already (never contacted twice for the same role);
        - anyone already contacted (or closed) for another role of the same client, so one person never hears
          about two roles of one client. People only *found* for another role are not blocked here: they go to
          whichever role they fit best (see `_claim_from_other_roles`);
        - anyone who said 'not interested' to this client in the last N days (kept explicit for clarity)."""
        days = self.cfg["workflow"]["not_interested_block_days"]
        since = (self.now() - timedelta(days=days)).isoformat()
        q = """SELECT rc.candidate_id FROM role_candidates rc JOIN roles r ON r.id=rc.role_id
               WHERE rc.role_id=?
                  OR (r.client_id=? AND rc.role_id<>? AND rc.status NOT IN ('skipped','found'))
                  OR (r.client_id=? AND rc.status='not_interested' AND COALESCE(rc.closed_at, rc.replied_at) >= ?)"""
        return {r[0] for r in self.conn.execute(q, (role["id"], role["client_id"], role["id"], role["client_id"], since))}

    def excluded_company(self, role: dict, cand: dict) -> bool:
        """Current employees of the client, its sister companies, or anything on the role's exclusion list."""
        names = [role["client_name"], *role["sister_companies"], *role["exclusions"]]
        cur = (cand.get("current_company") or "").lower()
        return any(n and (n.lower() in cur or cand.get("public_id") == n) for n in names)

    def source(self, role: dict, report: bool = True) -> list[dict]:
        """Talent pool first, then LinkedIn search; filter, score and pick. New picks get status 'found'.
        Returns all scored rows for reporting, each with `source` = pool or search."""
        need = role["target_count"] - self.contacted_count(role["id"]) - len(self.rows(role["id"], "found"))
        p = role["profile"]
        floor = self.cfg["workflow"]["min_score_to_contact"]
        size = int(self.cfg["llm"].get("score_batch_size", 8))
        blocked = self.blocked_ids(role)
        rescreen = (self.now() - timedelta(days=30)).isoformat()
        screened = {r[0] for r in self.conn.execute(
            "SELECT linkedin_id FROM screened WHERE role_id=? AND screened_at>=?", (role["id"], rescreen))}
        scored: list[dict] = []

        # 1. HireLoop's talent pool: no search, and no profile view unless the stored profile is stale.
        pooled, refreshed = [], 0
        for full in pool.candidates(self.conn, self.cfg, self.now(), role["id"], blocked):
            if full.pop("_stale"):
                try:
                    self.guard.check("profile_view", write=False)
                except Blocked:
                    continue
                full = self.li.get_profile(full["public_id"])
                self.guard.record("profile_view", True, full["public_id"])
                upsert_candidate(self.conn, full, self.now().isoformat())
                refreshed += 1
            if self.excluded_company(role, full):
                scored.append({"public_id": full["public_id"], "name": full["name"], "excluded": True})
                continue
            pooled.append(full)
        scored += self._score(role, pooled, "pool", size)
        from_pool = sum(1 for s in scored if not s.get("excluded") and s["score"] >= floor)

        # 2. LinkedIn search, only if the pool cannot fill the role.
        seen: dict[str, dict] = {}
        if from_pool < need:
            plan = build_queries(p, self.llm, [role["client_name"], *role["sister_companies"]])
            for q in plan.queries:
                try:
                    self.guard.check("search", write=False)
                except Blocked as b:
                    self.note(f"search stopped: {b}")
                    break
                results = self.li.search_people(q, limit=50)
                self.guard.record("search", True, q.keywords)
                for r in results:
                    seen.setdefault(r["public_id"], r)
        done = {s["public_id"] for s in scored}
        to_score = []
        for pid in seen:
            row = self.conn.execute("SELECT id FROM candidates WHERE linkedin_id=?", (pid,)).fetchone()
            if pid in done or (row and row["id"] in blocked) or pid in screened or pool.is_forgotten(self.conn, pid):
                continue
            try:
                self.guard.check("profile_view", write=False)
            except Blocked as b:
                self.note(f"profile views stopped: {b}")
                break
            full = self.li.get_profile(pid)
            self.guard.record("profile_view", True, pid)
            if self.excluded_company(role, full):
                scored.append({"public_id": pid, "name": full["name"], "excluded": True})
                continue
            to_score.append(full)
        scored += self._score(role, to_score, "search", size)

        ranked = sorted([s for s in scored if not s.get("excluded")], key=lambda s: (-s["score"], s["unknowns"]))
        eligible = [s for s in ranked if s["score"] >= floor and self._claim_from_other_roles(role, s)]
        picked = eligible[:max(0, need)]
        for s in picked:
            cid = upsert_candidate(self.conn, s["profile"])
            self.conn.execute(
                "INSERT OR IGNORE INTO role_candidates(role_id, candidate_id, score, reason, hook, unknowns, status, "
                "found_at, source) VALUES(?,?,?,?,?,?, 'found', ?, ?)",
                (role["id"], cid, s["score"], s["reason"], json.dumps(self._hooks(s, role["language"])), s["unknowns"],
                 self.now().isoformat(), s["source"]))
        self.conn.commit()
        if report:
            n_pool = sum(1 for s in picked if s["source"] == "pool")
            if pooled:
                self.note(f"[{role['id']}] talent pool: {len(pooled)} known profiles scored "
                          f"({refreshed} refreshed), {n_pool} picked" + ("" if seen else ", LinkedIn search skipped"))
            self.note(f"[{role['id']}] sourced {len(seen)} profiles, {len(ranked)} scored, "
                      f"{sum(1 for s in scored if s.get('excluded'))} excluded, picked {len(picked)} (need {need})")
        return ranked

    def _score(self, role: dict, profiles: list[dict], source: str, size: int) -> list[dict]:
        """Score profiles, remember the screening for this role, and keep every profile in the talent pool."""
        out = []
        batch = score_batch(profiles, role["profile"], self.llm, size)
        for full, (res, score, unknowns) in zip(profiles, batch):
            pid = full["public_id"]
            self.conn.execute("INSERT OR REPLACE INTO screened(role_id, linkedin_id, score, screened_at) VALUES(?,?,?,?)",
                              (role["id"], pid, score, self.now().isoformat()))
            if source == "search":
                upsert_candidate(self.conn, full, self.now().isoformat())
            out.append({"public_id": pid, "name": full["name"], "headline": full["headline"],
                        "company": full["current_company"], "score": score, "unknowns": unknowns,
                        "reason": res.reason, "hook": res.hook, "profile": full, "result": res, "source": source})
        self.conn.commit()
        return out

    def _claim_from_other_roles(self, role: dict, s: dict) -> bool:
        """Assumption 8: a person who fits two roles of the same client goes to the role where they score
        higher. Only people not yet contacted can move; the other role's row is marked skipped."""
        rows = self.conn.execute(
            "SELECT rc.id, rc.role_id, rc.score FROM role_candidates rc JOIN roles r ON r.id=rc.role_id "
            "JOIN candidates c ON c.id=rc.candidate_id WHERE c.linkedin_id=? AND r.client_id=? AND rc.role_id<>? "
            "AND rc.status='found'", (s["public_id"], role["client_id"], role["id"])).fetchall()
        if any((r["score"] or 0) >= s["score"] for r in rows):
            return False
        for r in rows:
            self.set_status(r["id"], "skipped", closed_at=self.now().isoformat(),
                            human_note=f"moved to {role['id']} (scores {s['score']} there vs {r['score']})")
            self.note(f"[{r['role_id']}] {s['name']} moved to {role['id']}, a better fit")
        return True

    @staticmethod
    def _hooks(s: dict, lang: str) -> list[str]:
        """The scorer's hook first (English), then rule-built fallbacks in the role's language."""
        rule = hooks(s["profile"], lang)
        return rule if lang == "ar" else [s["hook"]] + [x for x in rule if x != s["hook"]]

    # ---------- steps 5-7 ----------
    def invite(self, role: dict, allowance: int) -> int:
        sent = 0
        for r in self.rows(role["id"], "found"):
            if sent >= allowance:
                break
            cand = self.cand(r["candidate_id"])
            prev = self._existing_connection(r)
            if prev is not None:     # talent pool: already a connection from an earlier role, no invite needed
                self.set_status(r["id"], "connected", connected_at=self.now().isoformat(), chat_id=prev["chat_id"])
                self.note(f"[{role['id']}] {cand['name']} is already a connection - no invite needed")
                continue
            if self.cfg["linkedin"].get("invite_notes", True):
                text, probs, receipt = tpl.personalize_with_receipt(
                    "connection", role, cand, json.loads(r["hook"] or "[]"), self.conn, self.cfg, self.llm)
            else:   # assumption 3 fallback: free account, invite without a note; the job message is personalised
                text, probs, receipt = "", [], None
            if text is None:
                self.set_status(r["id"], "found", needs_human=1, human_note="note failed checks: " + "; ".join(probs[:3]))
                continue
            res = self._write("invite", cand["public_id"], lambda: self.li.send_invite(cand, text))
            if isinstance(res, Blocked):
                self.note(f"[{role['id']}] invites paused: {res}")
                break
            if res is None:
                self.set_status(r["id"], "skipped", needs_human=1, human_note="invite failed, see action log",
                                closed_at=self.now().isoformat())
                continue
            self.set_status(r["id"], "invited", invited_at=self.now().isoformat(), invitation_id=res)
            if text:
                self.log_msg(r["id"], "out", "connection", text, receipt=receipt)
            self.note(f"[{role['id']}] invited {cand['name']} ({r['score']}) - "
                      + (f"{len(text)} chars" if text else "no note"))
            sent += 1
        return sent

    def _existing_connection(self, r):
        """An earlier row (any role, any client) where this person accepted our invitation."""
        return self.conn.execute(
            "SELECT chat_id FROM role_candidates WHERE candidate_id=? AND id<>? AND connected_at IS NOT NULL "
            "ORDER BY connected_at DESC LIMIT 1", (r["candidate_id"], r["id"])).fetchone()

    def send_job_messages(self, role: dict) -> None:
        for r in self.rows(role["id"], "connected"):
            cand = self.cand(r["candidate_id"])
            text, probs, receipt = tpl.personalize_with_receipt("job", role, cand, json.loads(r["hook"] or "[]"),
                                                                self.conn, self.cfg, self.llm,
                                                                already_connected=r["invited_at"] is None)
            if not text:
                self.set_status(r["id"], "connected", needs_human=1, human_note="; ".join(probs[:3]))
                continue
            res = self._write("message", cand["public_id"], lambda: self.li.send_message(cand, text, r["chat_id"]))
            if isinstance(res, Blocked):
                self.note(f"[{role['id']}] job messages paused: {res}")
                return
            if res:
                self.set_status(r["id"], "messaged", messaged_at=self.now().isoformat(), chat_id=res)
                self.log_msg(r["id"], "out", "job", text, receipt=receipt)
                self.note(f"[{role['id']}] sent job message to {cand['name']}")

    def follow_ups(self, role: dict) -> None:
        wf, days = self.cfg["workflow"], self.cfg["pacing"]["active_days"]
        for r in self.rows(role["id"], "messaged"):
            if self.now() < add_working_days(datetime.fromisoformat(r["messaged_at"]), wf["follow_up_after_days"], days):
                continue
            cand = self.cand(r["candidate_id"])
            text, _, receipt = tpl.personalize_with_receipt("follow_up", role, cand, json.loads(r["hook"] or "[]"),
                                                            self.conn, self.cfg, self.llm)
            if not text:
                continue
            res = self._write("message", cand["public_id"], lambda: self.li.send_message(cand, text, r["chat_id"]))
            if isinstance(res, Blocked):
                return
            if res:
                self.set_status(r["id"], "followed_up", followed_up_at=self.now().isoformat())
                self.log_msg(r["id"], "out", "follow_up", text, receipt=receipt)
                self.note(f"[{role['id']}] followed up with {cand['name']}")
        for r in self.rows(role["id"], "followed_up"):
            if self.now() >= add_working_days(datetime.fromisoformat(r["followed_up_at"]),
                                              wf["no_response_after_days"], days):
                self.set_status(r["id"], "no_response", closed_at=self.now().isoformat())
                self.note(f"[{role['id']}] {r['name']} marked no response")

    def withdraw_stale(self, role: dict) -> None:
        cutoff = (self.now() - timedelta(days=self.cfg["limits"]["withdraw_invites_after_days"])).isoformat()
        for r in self.rows(role["id"], "invited"):
            if r["invited_at"] <= cutoff:
                res = self._write("withdraw", r["linkedin_id"], lambda: self.li.withdraw_invite(r["invitation_id"]) or "ok")
                if res and not isinstance(res, Blocked):
                    self.set_status(r["id"], "withdrawn", closed_at=self.now().isoformat())
                    self.note(f"[{role['id']}] withdrew stale invite to {r['name']}")

    # ---------- events (accepts, replies, applications) ----------
    def _row_for(self, public_id: str):
        """The open row for this person. Cross-role rule means there is at most one per client."""
        return self.conn.execute(
            "SELECT rc.*, c.linkedin_id, c.name FROM role_candidates rc JOIN candidates c ON c.id=rc.candidate_id "
            "WHERE c.linkedin_id=? AND rc.status NOT IN ('found','skipped','withdrawn') "
            f"ORDER BY rc.status IN ({','.join(repr(x) for x in sorted(OPEN_STATES))}) DESC, "
            "COALESCE(rc.messaged_at, rc.connected_at, rc.invited_at) DESC LIMIT 1", (public_id,)).fetchone()

    def handle_events(self) -> None:
        for ev in self.li.poll_events():
            r = self._row_for(ev["public_id"])
            if not r:
                continue
            if ev["type"] == "accepted" and r["status"] == "invited":
                self.set_status(r["id"], "connected", connected_at=ev["at"])
                self.note(f"{r['name']} accepted")
            elif ev["type"] == "applied" and r["status"] not in ("not_interested", "applied"):
                self.set_status(r["id"], "applied", closed_at=ev["at"])
                self.note(f"{r['name']} applied")
            elif ev["type"] == "message":
                self.handle_reply(r, ev)

    def handle_reply(self, r, ev: dict) -> None:
        role = load_role(self.conn, r["role_id"])
        text, att = ev.get("text") or "", ev.get("attachments") or []
        thread = [dict(direction=m["direction"], text=m["text"]) for m in
                  self.conn.execute("SELECT direction, text FROM messages WHERE role_candidate_id=? ORDER BY id", (r["id"],))]
        _, cta_short = tpl.CTA[role["language"]][role["apply_method"]]
        hint = cta_short.format(apply_value=role.get("apply_value") or "", role_title=role["title"])
        d = decide(text, att, thread, role["profile"].facts, hint, role["client_visible"], self.llm)
        self.log_msg(r["id"], "in", "reply", text + (f" [attachments: {', '.join(att)}]" if att else ""), d.classification)
        now = self.now().isoformat()
        if d.classification == "not_interested":
            self.set_status(r["id"], "not_interested", replied_at=now, closed_at=now)
            self.note(f"{r['name']} is not interested - stopped for good")
            return
        if d.classification == "cv_sent":
            self.set_status(r["id"], "applied", replied_at=now, closed_at=now, cv_ref=",".join(att) or "in chat")
            self.note(f"{r['name']} sent a CV in chat - logged as applied")
            return
        status = "replied"
        fields = {"replied_at": now}
        if d.escalate:
            fields.update(needs_human=1, human_note=d.escalation_reason or "needs a human")
            self.note(f"{r['name']} asked something the agent can't answer - flagged: {d.escalation_reason}")
        if d.answer and role["status"] == "open":
            cand = self.cand(r["candidate_id"])
            probs = tpl.message_problems(d.answer, "answer", role, cand, self.cfg)
            if probs:
                fields.update(needs_human=1, human_note="draft answer failed checks: " + "; ".join(probs))
            else:
                fields["pending_reply"] = d.answer     # sent by send_pending() inside working hours
        self.set_status(r["id"], status, **fields)
        if fields.get("pending_reply"):
            self.send_pending(role)

    def send_pending(self, role: dict) -> None:
        for r in self.conn.execute("SELECT rc.*, c.name FROM role_candidates rc JOIN candidates c ON c.id=rc.candidate_id "
                                   "WHERE rc.role_id=? AND rc.pending_reply IS NOT NULL", (role["id"],)).fetchall():
            if r["status"] in ("not_interested",):
                self.set_status(r["id"], r["status"], pending_reply=None)
                continue
            cand = self.cand(r["candidate_id"])
            text = r["pending_reply"]
            res = self._write("message", cand["public_id"], lambda: self.li.send_message(cand, text, r["chat_id"]))
            if isinstance(res, Blocked):
                return
            if res:
                self.set_status(r["id"], r["status"], pending_reply=None)
                from .receipts import for_answer
                self.log_msg(r["id"], "out", "answer", text, receipt=for_answer(text, role, cand))
                self.note(f"answered {r['name']}: {text[:80]}...")

    # ---------- the loop ----------
    def split_invites(self, roles: list[dict]) -> dict[str, int]:
        """Share today's invite budget across roles in proportion to how many people each still needs."""
        budget = self.guard.remaining("invite")
        needs = {r["id"]: max(0, r["target_count"] - self.contacted_count(r["id"])) for r in roles}
        total = sum(needs.values())
        if not total or not budget:
            return {k: 0 for k in needs}
        alloc = {k: (budget * v) // total for k, v in needs.items()}
        left = budget - sum(alloc.values())
        for k in sorted(needs, key=lambda k: -needs[k]):
            if left <= 0:
                break
            if needs[k] > alloc[k]:
                alloc[k] += 1
                left -= 1
        return alloc

    def run_once(self) -> list[str]:
        from .templates import approved
        self.events = []
        self.handle_events()             # reading accepts/replies is always allowed
        paused = self.guard.paused_reason()
        if paused:
            self.note(f"sending is off: {paused}")
            return self.events
        if not self.guard.in_active_hours():
            return self.events
        if get_setting(self.conn, "pool_pruned") != self.guard.today():   # retention rule, once a day
            n = pool.prune(self.conn, self.cfg, self.now())
            if n:
                self.note(f"talent pool: deleted {n} profiles past the retention period")
            set_setting(self.conn, "pool_pruned", self.guard.today())
        roles = [r for r in self.open_roles() if approved(self.conn, r["id"])]
        for r in self.open_roles():
            if r not in roles:
                self.note(f"[{r['id']}] waiting for template approval - nothing sent")
        for role in roles:
            self.send_pending(role)
            self.send_job_messages(role)
            self.follow_ups(role)
            self.withdraw_stale(role)
            key = f"sourced:{role['id']}"
            if get_setting(self.conn, key) != self.guard.today():
                self.source(role)
                set_setting(self.conn, key, self.guard.today())
        alloc = self.split_invites(roles)
        for role in roles:
            if alloc.get(role["id"]):
                self.invite(role, alloc[role["id"]])
        self.guard.check_health()
        return self.events
