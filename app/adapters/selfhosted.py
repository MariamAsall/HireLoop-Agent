"""Real LinkedIn through the free, open-source `linkedin-api` library (MIT, https://github.com/tomquirk/linkedin-api).

No monthly API bill: the library talks to LinkedIn's own web endpoints with the session cookie of the
sender account. The trade-off is risk, not money. This breaks LinkedIn's user agreement more directly
than a hosted provider, LinkedIn changes these endpoints without notice, and a flagged account can be
restricted. Use a dedicated test account only, keep the safety caps as they are, and keep dry run and
allowlist mode on until you have checked a few actions by hand.

Install:  uv sync --extra selfhosted
Login:    copy the `li_at` and `JSESSIONID` cookies of the logged-in sender account from the browser
          into .env as LINKEDIN_LI_AT and LINKEDIN_JSESSIONID. No password is stored.

How it maps to the agent:
  search_people   -> Linkedin.search_people(keywords, regions)       results only carry the member urn
  get_profile     -> Linkedin.get_profile(public_id | urn_id)         counts as a profile view
  send_invite     -> Linkedin.add_connection(public_id, note, urn)
  withdraw_invite -> not offered by the library; logged so it can be withdrawn by hand
  send_message    -> Linkedin.send_message(conversation | recipients)
  poll_events     -> no webhooks, so it polls: network distance of invited people (accepts) and the
                     newest conversations of known candidates (replies). Both are read-only calls.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

from ..models import SearchQuery
from .base import LinkedInAdapter, LinkedInError

log = logging.getLogger(__name__)

STATE = """CREATE TABLE IF NOT EXISTS selfhosted_state (key TEXT PRIMARY KEY, value TEXT)"""
SEEN = """CREATE TABLE IF NOT EXISTS selfhosted_seen (event_urn TEXT PRIMARY KEY)"""

MEMBER = "com.linkedin.voyager.messaging.MessagingMember"
MESSAGE = "com.linkedin.voyager.messaging.event.MessageEvent"


def _client_from_env():
    li_at, jsession = os.environ.get("LINKEDIN_LI_AT"), os.environ.get("LINKEDIN_JSESSIONID")
    if not li_at or not jsession:
        raise RuntimeError("Set LINKEDIN_LI_AT and LINKEDIN_JSESSIONID (see .env.example)")
    try:
        from linkedin_api import Linkedin
        from requests.cookies import RequestsCookieJar
    except ImportError as e:
        raise RuntimeError("The self-hosted adapter needs the optional extra: uv sync --extra selfhosted") from e
    jar = RequestsCookieJar()
    for name, value in (("li_at", li_at), ("JSESSIONID", jsession.strip('"'))):
        jar.set(name, f'"{value}"' if name == "JSESSIONID" else value, domain=".www.linkedin.com", path="/")
    return Linkedin("", "", cookies=jar)


class SelfHostedLinkedIn(LinkedInAdapter):
    name = "selfhosted"

    def __init__(self, cfg: dict, conn, clock, client=None):
        self.cfg, self.conn, self.clock = cfg, conn, clock
        self.api = client if client is not None else _client_from_env()
        opts = cfg["linkedin"].get("selfhosted") or {}
        self.regions: dict[str, str] = {k.lower(): str(v) for k, v in (opts.get("regions") or {}).items()}
        self.accept_checks = int(opts.get("accept_checks_per_run", 20))
        self.chats_per_run = int(opts.get("conversations_per_run", 20))
        conn.execute(STATE)
        conn.execute(SEEN)
        if not self._state("since"):     # replies older than the first run are not new events
            self._set_state("since", str(int(clock.now().timestamp() * 1000)))
        conn.commit()

    # ---------- small helpers ----------
    def _state(self, key: str) -> Optional[str]:
        row = self.conn.execute("SELECT value FROM selfhosted_state WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def _set_state(self, key: str, value: str) -> None:
        self.conn.execute("INSERT INTO selfhosted_state(key, value) VALUES(?,?) "
                          "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def _call(self, what: str, fn, *a, **kw):
        """Library calls raise on reads and return True on failed writes. Both become LinkedInError."""
        try:
            res = fn(*a, **kw)
        except LinkedInError:
            raise
        except Exception as e:  # noqa: BLE001 -- the library raises plain RuntimeError/KeyError/requests errors
            # A failed read usually means an expired cookie, a challenge or a limit: pause rather than push on.
            raise LinkedInError(f"{what}: {e}", warning=True) from e
        return res

    def _known_public_id(self, urn_id: str) -> Optional[str]:
        row = self.conn.execute("SELECT linkedin_id FROM candidates WHERE provider_id=?", (urn_id,)).fetchone()
        return row[0] if row else None

    # ---------- reads ----------
    def search_people(self, query: SearchQuery, limit: int = 25) -> list[dict]:
        kw: dict = {"keywords": query.keywords, "limit": limit}
        region = self.regions.get((query.location or "").lower())
        if region:
            kw["regions"] = [region]
        res = self._call("search", self.api.search_people, **kw) or []
        out = []
        for it in res[:limit]:
            urn = it.get("urn_id")
            if not urn:
                continue
            # Search results carry no public id. A known person keeps their stored id, so the agent's
            # "already screened" checks still work; a new one is looked up by urn in get_profile.
            out.append({"public_id": self._known_public_id(urn) or urn, "provider_id": urn,
                        "name": it.get("name"), "headline": it.get("jobtitle"), "location": it.get("location"),
                        "current_company": None, "profile_url": None})
        return out

    @staticmethod
    def _profile(d: dict) -> dict:
        exp = [{"company": e.get("companyName") or (e.get("company") or {}).get("name"),
                "title": e.get("title"), "years": None} for e in d.get("experience") or []]
        edu = "; ".join(", ".join(x for x in (" ".join(y for y in (e.get("degreeName"), e.get("fieldOfStudy")) if y),
                                              (e.get("school") or {}).get("schoolName") or e.get("schoolName")) if x)
                        for e in d.get("education") or [])
        pid = d.get("public_id")
        return {
            "public_id": pid, "provider_id": d.get("profile_id") or d.get("urn_id"),
            "name": " ".join(x for x in (d.get("firstName"), d.get("lastName")) if x),
            "headline": d.get("headline"), "location": d.get("geoLocationName") or d.get("locationName"),
            "current_company": exp[0]["company"] if exp else None, "industry": d.get("industryName"),
            "years_experience": None,   # the scorer infers it from the experience dates
            "education": edu, "skills": [s.get("name") for s in d.get("skills") or [] if s.get("name")],
            "certifications": [c.get("name") for c in d.get("certifications") or [] if c.get("name")],
            "experience": exp, "profile_url": f"https://www.linkedin.com/in/{pid}",
        }

    def get_profile(self, public_id: str) -> dict:
        # An id from search_people may be a member urn ("ACoAA..."); the library accepts either.
        is_urn = public_id.startswith("ACo")
        d = self._call("profile", self.api.get_profile, **({"urn_id": public_id} if is_urn else {"public_id": public_id}))
        if not d or not d.get("public_id"):
            raise LinkedInError(f"profile {public_id}: empty response (cookie expired or profile hidden)", warning=True)
        return self._profile(d)

    # ---------- writes ----------
    def send_invite(self, profile: dict, note: str) -> str:
        failed = self._call("invite", self.api.add_connection, profile["public_id"], message=(note or "")[:300],
                            profile_urn=profile.get("provider_id"))
        if failed:
            raise LinkedInError("invite refused by LinkedIn (limit reached or invite not allowed)", warning=True)
        return profile.get("provider_id") or profile["public_id"]

    def withdraw_invite(self, invitation_id: str) -> None:
        log.warning("The free library cannot withdraw invitations. Withdraw %s by hand under "
                    "My Network > Manage > Sent if you want it gone.", invitation_id)

    def send_message(self, profile: dict, text: str, chat_id: Optional[str]) -> str:
        urn = profile.get("provider_id")
        if chat_id:
            failed = self._call("message", self.api.send_message, text, conversation_urn_id=chat_id)
        else:
            if not urn:
                raise LinkedInError("no member urn for this person; open their profile first")
            failed = self._call("message", self.api.send_message, text, recipients=[urn])
        if failed:
            raise LinkedInError("message refused by LinkedIn", warning=True)
        if chat_id:
            return chat_id
        conv = self._call("conversation", self.api.get_conversation_details, urn) or {}
        return conv.get("id") or ""

    # ---------- events ----------
    def poll_events(self) -> list[dict]:
        now = self.clock.now().isoformat()
        out = self._accepted(now) + self._messages()
        self.conn.commit()
        return out

    def _accepted(self, now: str) -> list[dict]:
        """Invited people who are now 1st-degree connections. Oldest checks first, a few per run."""
        rows = self.conn.execute(
            "SELECT DISTINCT c.linkedin_id FROM role_candidates rc JOIN candidates c ON c.id=rc.candidate_id "
            "WHERE rc.status='invited' ORDER BY rc.invited_at LIMIT ?", (self.accept_checks,)).fetchall()
        out = []
        for r in rows:
            info = self._call("network info", self.api.get_profile_network_info, r[0]) or {}
            if (info.get("distance") or {}).get("value") == "DISTANCE_1":
                out.append({"type": "accepted", "public_id": r[0], "at": now})
        return out

    def _messages(self) -> list[dict]:
        since = int(self._state("since") or 0)
        convs = (self._call("conversations", self.api.get_conversations) or {}).get("elements") or []
        out, newest = [], since
        for conv in convs[:self.chats_per_run]:
            if int(conv.get("lastActivityAt") or 0) <= since:
                continue
            cid = (conv.get("entityUrn") or "").split(":")[-1]
            events = (self._call("conversation", self.api.get_conversation, cid) or {}).get("elements") or []
            for ev in events:
                at = int(ev.get("createdAt") or 0)
                urn = ev.get("entityUrn") or f"{cid}:{at}"
                body = (ev.get("eventContent") or {}).get(MESSAGE)
                if at <= since or not body or self.conn.execute(
                        "SELECT 1 FROM selfhosted_seen WHERE event_urn=?", (urn,)).fetchone():
                    continue
                self.conn.execute("INSERT INTO selfhosted_seen(event_urn) VALUES(?)", (urn,))
                newest = max(newest, at)
                mini = ((ev.get("from") or {}).get(MEMBER) or {}).get("miniProfile") or {}
                pid = mini.get("publicIdentifier")
                # Only people the agent knows; this also skips our own outgoing messages.
                if not pid or not self.conn.execute("SELECT 1 FROM candidates WHERE linkedin_id=?", (pid,)).fetchone():
                    continue
                text = (body.get("attributedBody") or {}).get("text") or body.get("body") or ""
                out.append({"type": "message", "public_id": pid, "chat_id": cid, "text": text,
                            "attachments": [a.get("name") or a.get("id") for a in body.get("attachments") or []],
                            "at": self.clock.now().isoformat()})
        self._set_state("since", str(newest))
        return out
