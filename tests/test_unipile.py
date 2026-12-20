"""Unipile adapter against a fake HTTP server: request shapes, webhook parsing, warnings, allowlist + dry run."""
import json

import httpx
import pytest

from app.adapters.base import LinkedInError
from app.adapters.unipile import UnipileLinkedIn
from app.guard import Guard
from app.outreach import Agent


@pytest.fixture
def calls():
    return []


def fake(calls, status=200):
    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path, req.content.decode() if req.content else ""))
        if status != 200:
            return httpx.Response(status, text="limit reached")
        if req.url.path.endswith("/users/invite"):
            return httpx.Response(200, json={"invitation_id": "inv1"})
        if req.url.path.endswith("/chats"):
            return httpx.Response(200, json={"chat_id": "c1"})
        return httpx.Response(200, json={})
    return httpx.MockTransport(handler)


def make(env, calls, monkeypatch, status=200):
    monkeypatch.setenv("UNIPILE_DSN", "api.example:1")
    monkeypatch.setenv("UNIPILE_API_KEY", "k")
    return UnipileLinkedIn(env.cfg, env.conn, env.clock, transport=fake(calls, status))


def test_invite_and_message_shapes(env, calls, monkeypatch):
    u = make(env, calls, monkeypatch)
    assert u.send_invite({"provider_id": "P1"}, "hi") == "inv1"
    assert u.send_message({"provider_id": "P1"}, "job text", None) == "c1"
    u.send_message({"provider_id": "P1"}, "follow up", "c1")
    assert calls[0][:2] == ("POST", "/api/v1/users/invite")
    assert json.loads(calls[0][2]) == {"provider_id": "P1", "account_id": "test-sender", "message": "hi"}
    assert calls[1][1] == "/api/v1/chats" and "attendees_ids" in calls[1][2]
    assert calls[2][1] == "/api/v1/chats/c1/messages"


def test_rate_limit_is_a_warning(env, calls, monkeypatch):
    u = make(env, calls, monkeypatch, status=429)
    with pytest.raises(LinkedInError) as e:
        u.send_invite({"provider_id": "P1"}, "hi")
    assert e.value.warning


def test_webhooks_become_events(env, calls, monkeypatch):
    u = make(env, calls, monkeypatch)
    env.conn.execute("INSERT INTO webhook_inbox(payload) VALUES(?)", (json.dumps(
        {"event": "new_relation", "user_public_identifier": "test-profileone"}),))
    env.conn.execute("INSERT INTO webhook_inbox(payload) VALUES(?)", (json.dumps(
        {"event": "message_received", "chat_id": "c1", "message": "What are the hours?",
         "account_info": {"user_id": "ME"}, "sender": {"attendee_provider_id": "P9",
                                                        "attendee_profile_url": "https://www.linkedin.com/in/test-profileone"}}),))
    env.conn.execute("INSERT INTO webhook_inbox(payload) VALUES(?)", (json.dumps(
        {"event": "message_received", "chat_id": "c1", "message": "our own message",
         "account_info": {"user_id": "ME"}, "sender": {"attendee_provider_id": "ME"}}),))
    ev = u.poll_events()
    assert [e["type"] for e in ev] == ["accepted", "message"]
    assert ev[1]["public_id"] == "test-profileone"
    assert u.poll_events() == []           # processed once


def test_live_adapter_respects_allowlist_and_dry_run(env, calls, monkeypatch):
    u = make(env, calls, monkeypatch)
    env.cfg["linkedin"]["dry_run"] = False
    guard = Guard(env.cfg, env.conn, env.clock, {"allowed-person"}, adapter_is_test_double=False)
    agent = Agent(env.cfg, env.conn, env.clock, u, guard, env.llm)
    res = agent._write("invite", "someone-real", lambda: u.send_invite({"provider_id": "P"}, "x"))
    assert "allowlist" in str(res) and not calls
    env.cfg["linkedin"]["dry_run"] = True
    res = agent._write("invite", "allowed-person", lambda: u.send_invite({"provider_id": "P"}, "x"))
    assert res == "dry-invite" and not calls       # dry run never calls LinkedIn
