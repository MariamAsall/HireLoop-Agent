"""Self-hosted (free) adapter against a fake linkedin-api client: mapping, errors, polling, allowlist + dry run."""
import pytest

from app.adapters import make_adapter
from app.adapters.base import LinkedInError
from app.adapters.selfhosted import MEMBER, MESSAGE, SelfHostedLinkedIn
from app.db import upsert_candidate
from app.guard import Guard
from app.models import SearchQuery
from app.outreach import Agent

RAW_PROFILE = {
    "public_id": "test-profileone", "profile_id": "ACoAAP1", "firstName": "Lina", "lastName": "Test",
    "headline": "Senior Accountant", "geoLocationName": "Cairo", "industryName": "Accounting",
    "experience": [{"companyName": "Acme", "title": "Senior Accountant"}],
    "education": [{"degreeName": "BCom", "fieldOfStudy": "Accounting", "school": {"schoolName": "Cairo University"}}],
    "skills": [{"name": "IFRS"}, {"name": "Excel"}], "certifications": [{"name": "CMA"}],
}


class FakeApi:
    def __init__(self, fail_writes=False):
        self.calls, self.fail_writes = [], fail_writes
        self.distance = {}
        self.conversations, self.events = [], {}

    def search_people(self, **kw):
        self.calls.append(("search", kw))
        return [{"urn_id": "ACoAAP1", "name": "Lina Test", "jobtitle": "Senior Accountant", "location": "Cairo"},
                {"urn_id": "ACoAAP2", "name": "Omar Test", "jobtitle": "Accountant", "location": "Giza"}]

    def get_profile(self, public_id=None, urn_id=None):
        self.calls.append(("profile", public_id or urn_id))
        if (public_id or urn_id) == "boom":
            raise RuntimeError("Request failed: get_profile")
        return dict(RAW_PROFILE)

    def add_connection(self, public_id, message="", profile_urn=None):
        self.calls.append(("invite", public_id, message, profile_urn))
        return self.fail_writes

    def send_message(self, text, conversation_urn_id=None, recipients=None):
        self.calls.append(("message", text, conversation_urn_id, recipients))
        return self.fail_writes

    def get_conversation_details(self, urn):
        return {"id": "conv1"}

    def get_profile_network_info(self, public_id):
        self.calls.append(("network", public_id))
        return {"distance": {"value": self.distance.get(public_id, "DISTANCE_2")}}

    def get_conversations(self):
        return {"elements": self.conversations}

    def get_conversation(self, cid):
        return {"elements": self.events.get(cid, [])}


def make(env, api=None):
    return SelfHostedLinkedIn(env.cfg, env.conn, env.clock, client=api or FakeApi())


def test_needs_cookies(env, monkeypatch):
    monkeypatch.delenv("LINKEDIN_LI_AT", raising=False)
    monkeypatch.delenv("LINKEDIN_JSESSIONID", raising=False)
    env.cfg["linkedin"]["adapter"] = "selfhosted"
    with pytest.raises(RuntimeError, match="LINKEDIN_LI_AT"):
        make_adapter(env.cfg, env.conn, env.clock)


def test_search_and_profile_mapping(env):
    api = FakeApi()
    env.cfg["linkedin"]["selfhosted"] = {"regions": {"Cairo": "106155005"}}
    u = make(env, api)
    res = u.search_people(SearchQuery(keywords="senior accountant", boolean="", location="Cairo"), limit=1)
    assert api.calls[0] == ("search", {"keywords": "senior accountant", "limit": 1, "regions": ["106155005"]})
    assert res == [{"public_id": "ACoAAP1", "provider_id": "ACoAAP1", "name": "Lina Test", "headline": "Senior Accountant",
                    "location": "Cairo", "current_company": None, "profile_url": None}]
    p = u.get_profile("ACoAAP1")
    assert api.calls[-1] == ("profile", "ACoAAP1")
    assert p["public_id"] == "test-profileone" and p["provider_id"] == "ACoAAP1" and p["name"] == "Lina Test"
    assert p["current_company"] == "Acme" and p["skills"] == ["IFRS", "Excel"] and p["certifications"] == ["CMA"]
    assert p["education"] == "BCom Accounting, Cairo University"
    # once stored, a search result keeps the person's real public id
    upsert_candidate(env.conn, p)
    assert u.search_people(SearchQuery(keywords="x", boolean="", location="Alex"))[0]["public_id"] == "test-profileone"
    assert "regions" not in api.calls[-1][1]


def test_invite_and_message(env):
    api = FakeApi()
    u = make(env, api)
    prof = {"public_id": "test-profileone", "provider_id": "ACoAAP1"}
    assert u.send_invite(prof, "n" * 400) == "ACoAAP1"
    assert api.calls[-1] == ("invite", "test-profileone", "n" * 300, "ACoAAP1")
    assert u.send_message(prof, "job text", None) == "conv1"
    assert api.calls[-1] == ("message", "job text", None, ["ACoAAP1"])
    assert u.send_message(prof, "follow up", "conv1") == "conv1"
    assert api.calls[-1] == ("message", "follow up", "conv1", None)
    u.withdraw_invite("ACoAAP1")            # not supported by the library: logged, never raises


def test_failures_are_warnings(env):
    u = make(env, FakeApi(fail_writes=True))
    with pytest.raises(LinkedInError) as e:
        u.send_invite({"public_id": "a", "provider_id": "b"}, "hi")
    assert e.value.warning
    with pytest.raises(LinkedInError) as e:
        u.get_profile("boom")
    assert e.value.warning


def test_polling_finds_accepts_and_replies(env):
    api = FakeApi()
    u = make(env, api)
    cid = upsert_candidate(env.conn, u._profile(RAW_PROFILE))
    env.conn.execute("INSERT INTO role_candidates(role_id, candidate_id, status, invited_at) VALUES(?,?, 'invited', ?)",
                     ("nile-senior-accountant", cid, env.clock.now().isoformat()))
    assert u.poll_events() == []
    api.distance["test-profileone"] = "DISTANCE_1"
    since = int(env.clock.now().timestamp() * 1000)
    me = {"from": {MEMBER: {"miniProfile": {"publicIdentifier": "the-sender"}}}}
    them = {"from": {MEMBER: {"miniProfile": {"publicIdentifier": "test-profileone"}}}}
    api.conversations = [{"entityUrn": "urn:li:fs_conversation:conv1", "lastActivityAt": since + 20}]
    api.events["conv1"] = [
        {"entityUrn": "e0", "createdAt": since - 5, **them, "eventContent": {MESSAGE: {"attributedBody": {"text": "old"}}}},
        {"entityUrn": "e1", "createdAt": since + 10, **me, "eventContent": {MESSAGE: {"attributedBody": {"text": "ours"}}}},
        {"entityUrn": "e2", "createdAt": since + 20, **them,
         "eventContent": {MESSAGE: {"attributedBody": {"text": "What are the hours?"}, "attachments": [{"name": "cv.pdf"}]}}},
    ]
    ev = u.poll_events()
    assert [e["type"] for e in ev] == ["accepted", "message"]
    assert ev[1]["public_id"] == "test-profileone" and ev[1]["chat_id"] == "conv1"
    assert ev[1]["text"] == "What are the hours?" and ev[1]["attachments"] == ["cv.pdf"]
    assert [e["type"] for e in u.poll_events()] == ["accepted"]     # the reply is reported once


def test_respects_allowlist_and_dry_run(env):
    api = FakeApi()
    u = make(env, api)
    env.cfg["linkedin"]["dry_run"] = False
    guard = Guard(env.cfg, env.conn, env.clock, {"allowed-person"}, adapter_is_test_double=False)
    agent = Agent(env.cfg, env.conn, env.clock, u, guard, env.llm)
    res = agent._write("invite", "someone-real", lambda: u.send_invite({"public_id": "someone-real"}, "x"))
    assert "allowlist" in str(res) and not api.calls
    env.cfg["linkedin"]["dry_run"] = True
    res = agent._write("invite", "allowed-person", lambda: u.send_invite({"public_id": "allowed-person"}, "x"))
    assert res == "dry-invite" and not api.calls
