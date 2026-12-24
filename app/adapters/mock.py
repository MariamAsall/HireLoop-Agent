"""A fake LinkedIn backed by fixtures/mock_profiles.json, so the whole loop runs with no account.

It simulates people accepting invites, replying from a script, and applying through the HireLoop link,
on the agent's clock, so a 10-day run takes seconds.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from ..config import ROOT
from ..models import SearchQuery
from .base import LinkedInAdapter, LinkedInError

REPLIES = {
    "interested": "Hi, thanks for reaching out! Sounds interesting, I'd like to apply.",
    "not_interested": "Thanks for thinking of me, but I'm not looking for a change right now.",
    "cv": "Thanks! Here is my CV.",
}
ACCEPT_AFTER_H = 10
APPLY_AFTER_H = 6
WITHDRAWN_REINVITE_DAYS = 21   # LinkedIn: a withdrawn invitation cannot be re-sent for about 3 weeks
NEW_TOPIC_DAYS = 7


class MockLinkedIn(LinkedInAdapter):
    name = "mock"
    is_test_double = True

    def __init__(self, state_path: str, clock):
        self.clock = clock
        self.path = Path(state_path)
        self.profiles = {p["public_id"]: p for p in json.loads((ROOT / "fixtures" / "mock_profiles.json").read_text())}
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {"invites": {}, "chats": {}}
        self.fail_next: Optional[str] = None   # tests can force a LinkedIn warning

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.state, indent=1, default=str))

    def _now(self) -> datetime:
        return self.clock.now()

    @staticmethod
    def _public(p: dict) -> dict:
        return {k: v for k, v in p.items() if k != "_mock"}

    # --- read ---
    def search_people(self, query: SearchQuery, limit: int = 25) -> list[dict]:
        words = [w.lower() for w in re.findall(r'"([^"]+)"', query.boolean)] or [query.keywords.lower()]
        loc = query.location.lower()
        out = []
        for p in self.profiles.values():
            text = " ".join([p["headline"], " ".join(e["title"] for e in p["experience"])]).lower()
            if any(w in text for w in words) or any(w in text for w in query.keywords.lower().split()[:2]):
                if loc.split()[0] in p["location"].lower() or loc in ("egypt",):
                    out.append({k: p[k] for k in ("public_id", "provider_id", "name", "headline", "location",
                                                  "current_company", "profile_url")})
            if query.company_filter and not any(c.lower() in p["current_company"].lower() or
                                                any(c.lower() in e["company"].lower() for e in p["experience"])
                                                for c in query.company_filter):
                if out and out[-1]["public_id"] == p["public_id"]:
                    out.pop()
        return out[:limit]

    def get_profile(self, public_id: str) -> dict:
        return self._public(self.profiles[public_id])

    # --- write ---
    def send_invite(self, profile: dict, note: str) -> str:
        if self.fail_next:
            msg, self.fail_next = self.fail_next, None
            raise LinkedInError(msg, warning=True)
        pid = profile["public_id"]
        prev = self.state["invites"].get(pid)
        if prev and (prev["accepted"] or not prev["withdrawn"] or
                     self._now() < datetime.fromisoformat(prev["sent_at"]) + timedelta(days=WITHDRAWN_REINVITE_DAYS)):
            raise LinkedInError(f"already invited {pid}")   # LinkedIn blocks re-inviting for 3 weeks
        inv = "inv_" + uuid.uuid4().hex[:8]
        self.state["invites"][pid] = {"id": inv, "note": note, "sent_at": self._now().isoformat(),
                                      "accepted": False, "withdrawn": False}
        self._save()
        return inv

    def withdraw_invite(self, invitation_id: str) -> None:
        for inv in self.state["invites"].values():
            if inv["id"] == invitation_id:
                inv["withdrawn"] = True
        self._save()

    def send_message(self, profile: dict, text: str, chat_id: Optional[str]) -> str:
        pid = profile["public_id"]
        inv = self.state["invites"].get(pid)
        if not inv or not inv["accepted"]:
            raise LinkedInError(f"{pid} is not a connection")
        chat = self.state["chats"].setdefault(pid, {"id": "chat_" + uuid.uuid4().hex[:8], "msgs": [], "script": 0})
        if chat["msgs"] and self._now() > datetime.fromisoformat(chat["msgs"][-1]["at"]) + timedelta(days=NEW_TOPIC_DAYS):
            chat["script"], chat["applied"] = 0, None   # a new role weeks later: the persona answers afresh
        chat["msgs"].append({"dir": "out", "text": text, "at": self._now().isoformat()})
        self._save()
        return chat["id"]

    # --- simulated other side ---
    def poll_events(self) -> list[dict]:
        now = self._now()
        ev = []
        for pid, inv in self.state["invites"].items():
            persona = self.profiles[pid]["_mock"]
            sent = datetime.fromisoformat(inv["sent_at"])
            if not inv["accepted"] and not inv["withdrawn"] and persona["accepts"] \
                    and now >= sent + timedelta(hours=ACCEPT_AFTER_H):
                inv["accepted"] = True
                ev.append({"type": "accepted", "public_id": pid, "at": now.isoformat()})
        for pid, chat in self.state["chats"].items():
            persona = self.profiles[pid]["_mock"]
            outs = [m for m in chat["msgs"] if m["dir"] == "out"]
            if not outs:
                continue
            last_out = datetime.fromisoformat(outs[-1]["at"])
            due = now >= last_out + timedelta(hours=persona.get("reply_delay_hours", 20))
            step = chat["script"]
            reply = persona.get("reply")
            text, att = None, []
            if step == 0 and reply and due:
                if reply.startswith("question:"):
                    text = reply.split(":", 1)[1]
                elif reply == "cv":
                    text, att = REPLIES["cv"], [f"cv_{pid}.pdf"]
                else:
                    text = REPLIES[reply]
            elif step == 1 and reply and reply.startswith("question:") and due and chat["msgs"][-1]["dir"] == "out":
                text = "Great, thanks. I'll apply."
            if text:
                chat["script"] += 1
                chat["msgs"].append({"dir": "in", "text": text, "at": now.isoformat(), "attachments": att})
                ev.append({"type": "message", "public_id": pid, "chat_id": chat["id"], "text": text,
                           "attachments": att, "at": now.isoformat()})
            # people who said they'd apply do so via the HireLoop link a few hours later
            if chat.get("applied") is None and chat["msgs"][-1]["dir"] == "in" and \
                    re.search(r"apply", chat["msgs"][-1]["text"], re.I) and \
                    now >= datetime.fromisoformat(chat["msgs"][-1]["at"]) + timedelta(hours=APPLY_AFTER_H):
                chat["applied"] = now.isoformat()
                ev.append({"type": "applied", "public_id": pid, "at": now.isoformat()})
        self._save()
        return ev
