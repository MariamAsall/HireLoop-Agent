"""Real LinkedIn through Unipile's REST API (https://developer.unipile.com).

Endpoints used (base https://{UNIPILE_DSN}/api/v1, header X-API-KEY):
  POST /linkedin/search?account_id=...        people search (classic)
  GET  /linkedin/search/parameters            location ids
  GET  /users/{public_id}?account_id=...      full profile (counts as a profile view) -> provider_id
  POST /users/invite                          {provider_id, account_id, message}
  DELETE /users/invite/sent/{invitation_id}?account_id=...
  POST /chats                                 start a chat with a connection (multipart: account_id, attendees_ids, text)
  POST /chats/{chat_id}/messages              reply in a chat (multipart: text)
Webhooks (stored in the webhook_inbox table by `python -m app.cli webhook`):
  users source    -> event "new_relation"     (accepted invitation; Unipile polls, so up to ~8 h late)
  messaging source -> event "message_received"

Field names in profile responses vary by account type; `_profile()` maps the common ones and keeps
the rest out (data minimisation). Check them against your account before a live demo.
"""
from __future__ import annotations

import json
import logging
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Optional

import httpx

from ..models import SearchQuery
from .base import LinkedInAdapter, LinkedInError

log = logging.getLogger(__name__)

INBOX = """CREATE TABLE IF NOT EXISTS webhook_inbox (
  id INTEGER PRIMARY KEY, received_at TEXT DEFAULT CURRENT_TIMESTAMP, payload TEXT NOT NULL, processed INTEGER DEFAULT 0)"""


class UnipileLinkedIn(LinkedInAdapter):
    name = "unipile"

    def __init__(self, cfg: dict, conn, clock, transport: httpx.BaseTransport | None = None):
        dsn, key = os.environ.get("UNIPILE_DSN"), os.environ.get("UNIPILE_API_KEY")
        if not dsn or not key:
            raise RuntimeError("Set UNIPILE_DSN and UNIPILE_API_KEY (see .env.example)")
        self.account = cfg["linkedin"]["account_id"]
        self.http = httpx.Client(base_url=f"https://{dsn}/api/v1", timeout=30, transport=transport,
                                 headers={"X-API-KEY": key, "accept": "application/json"})
        self.conn, self.clock = conn, clock
        conn.execute(INBOX)
        self._loc_cache: dict[str, str] = {}

    def _call(self, method: str, path: str, **kw) -> dict:
        try:
            r = self.http.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise LinkedInError(f"network: {e}") from e
        if r.status_code in (403, 422, 429) or r.status_code >= 500:
            # LinkedIn-side limits/restrictions surface as 4xx with a provider error; treat as a warning -> pause.
            raise LinkedInError(f"{r.status_code}: {r.text[:300]}", warning=r.status_code in (403, 422, 429))
        if r.status_code >= 400:
            raise LinkedInError(f"{r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}

    def _location_id(self, name: str) -> Optional[str]:
        if name not in self._loc_cache:
            res = self._call("GET", "/linkedin/search/parameters",
                             params={"account_id": self.account, "type": "LOCATION", "keywords": name, "limit": 5})
            items = res.get("items") or []
            self._loc_cache[name] = items[0]["id"] if items else None
        return self._loc_cache[name]

    def search_people(self, query: SearchQuery, limit: int = 25) -> list[dict]:
        body: dict = {"api": "classic", "category": "people", "keywords": query.keywords}
        loc = self._location_id(query.location)
        if loc:
            body["location"] = [loc]
        res = self._call("POST", "/linkedin/search", params={"account_id": self.account, "limit": limit}, json=body)
        out = []
        for it in res.get("items", [])[:limit]:
            pid = it.get("public_identifier") or (it.get("profile_url") or "").rstrip("/").split("/")[-1]
            out.append({"public_id": pid, "provider_id": it.get("id"), "name": it.get("name"),
                        "headline": it.get("headline"), "location": it.get("location"),
                        "current_company": None, "profile_url": it.get("profile_url")})
        return out

    @staticmethod
    def _profile(d: dict, public_id: str) -> dict:
        exp = [{"company": e.get("company"), "title": e.get("position") or e.get("title"),
                "years": None} for e in (d.get("work_experience") or d.get("experience") or [])]
        edu = d.get("education") or []
        edu_s = "; ".join(f"{e.get('degree') or ''} {e.get('field_of_study') or ''}, {e.get('school') or ''}".strip(", ")
                          for e in edu) if isinstance(edu, list) else str(edu)
        return {
            "public_id": public_id, "provider_id": d.get("provider_id"),
            "name": " ".join(x for x in (d.get("first_name"), d.get("last_name")) if x) or d.get("name"),
            "headline": d.get("headline"), "location": d.get("location"),
            "current_company": exp[0]["company"] if exp else None, "industry": d.get("industry"),
            "years_experience": d.get("years_experience"),   # usually absent: the scorer infers it from dates
            "education": edu_s, "skills": [s.get("name", s) if isinstance(s, dict) else s for s in d.get("skills") or []],
            "certifications": [c.get("name", c) if isinstance(c, dict) else c for c in d.get("certifications") or []],
            "experience": exp, "profile_url": f"https://www.linkedin.com/in/{public_id}",
        }

    def get_profile(self, public_id: str) -> dict:
        d = self._call("GET", f"/users/{public_id}",
                       params={"account_id": self.account, "linkedin_sections": "*"})
        return self._profile(d, public_id)

    def send_invite(self, profile: dict, note: str) -> str:
        res = self._call("POST", "/users/invite", json={"provider_id": profile["provider_id"],
                                                        "account_id": self.account, "message": note})
        return res.get("invitation_id") or res.get("id") or "sent"

    def withdraw_invite(self, invitation_id: str) -> None:
        self._call("DELETE", f"/users/invite/sent/{invitation_id}", params={"account_id": self.account})

    def send_message(self, profile: dict, text: str, chat_id: Optional[str]) -> str:
        if chat_id:
            self._call("POST", f"/chats/{chat_id}/messages", data={"text": text})
            return chat_id
        res = self._call("POST", "/chats", data={"account_id": self.account,
                                                 "attendees_ids": profile["provider_id"], "text": text})
        return res.get("chat_id") or res.get("id")

    def poll_events(self) -> list[dict]:
        out = []
        rows = self.conn.execute("SELECT id, payload FROM webhook_inbox WHERE processed=0 ORDER BY id").fetchall()
        for r in rows:
            p = json.loads(r["payload"])
            ev = p.get("event")
            if ev == "new_relation":
                out.append({"type": "accepted", "public_id": p.get("user_public_identifier"), "at": self.clock.now().isoformat()})
            elif ev == "message_received":
                sender = p.get("sender") or {}
                me = (p.get("account_info") or {}).get("user_id")
                if sender.get("attendee_provider_id") != me:      # skip our own outgoing messages
                    pid = self._public_id_for(sender.get("attendee_provider_id"), sender.get("attendee_profile_url"))
                    out.append({"type": "message", "public_id": pid, "chat_id": p.get("chat_id"),
                                "text": p.get("message") or "", "at": self.clock.now().isoformat(),
                                "attachments": [a.get("id") for a in p.get("attachments") or []]})
            self.conn.execute("UPDATE webhook_inbox SET processed=1 WHERE id=?", (r["id"],))
        self.conn.commit()
        return out

    def _public_id_for(self, provider_id, url) -> str:
        row = self.conn.execute("SELECT linkedin_id FROM candidates WHERE provider_id=?", (provider_id,)).fetchone()
        if row:
            return row["linkedin_id"]
        return (url or "").rstrip("/").split("/")[-1]


def serve_webhooks(conn, port: int = 8787) -> None:
    """Tiny receiver: Unipile POSTs JSON here; we store it and the next run processes it.
    Expose it with a tunnel (for example cloudflared) and register the URL with POST /webhooks."""
    conn.execute(INBOX)
    secret = os.environ.get("WEBHOOK_SECRET")

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            if secret and self.headers.get("X-Webhook-Secret") != secret:
                self.send_response(401); self.end_headers(); return
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            try:
                json.loads(body)
                conn.execute("INSERT INTO webhook_inbox(payload) VALUES(?)", (body.decode(),))
                conn.commit()
                self.send_response(200)
            except ValueError:
                self.send_response(400)
            self.end_headers()

        def log_message(self, *a):
            pass

    print(f"Listening for Unipile webhooks on :{port}")
    HTTPServer(("0.0.0.0", port), H).serve_forever()
