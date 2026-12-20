"""The fake LinkedIn behaves like the real one: search, profiles, invites, accepts, replies."""
from datetime import datetime

import pytest

from app.adapters.base import LinkedInError
from app.adapters.mock import MockLinkedIn
from app.clock import CAIRO, Clock
from app.models import SearchQuery


@pytest.fixture
def li(tmp_path):
    return MockLinkedIn(str(tmp_path / "mock.json"), Clock(datetime(2026, 12, 20, 9, tzinfo=CAIRO)))


def test_profiles_are_fictional_and_complete(li):
    assert len(li.profiles) == 32
    p = li.get_profile("mariam-fathy")
    assert p["experience"] and "_mock" not in p          # test-only behaviour is never shown to the agent


def test_search_finds_accountants_in_cairo(li):
    q = SearchQuery(keywords="Senior Accountant", boolean='"senior accountant" OR "audit senior"', location="Cairo")
    found = [r["public_id"] for r in li.search_people(q)]
    assert "mariam-fathy" in found
    assert all("cairo" in li.profiles[pid]["location"].lower() for pid in found)


def test_invite_accept_and_message(li):
    p = li.get_profile("mariam-fathy")
    li.send_invite(p, "Hi Mariam")
    with pytest.raises(LinkedInError):
        li.send_invite(p, "again")                       # LinkedIn refuses a second invite
    with pytest.raises(LinkedInError):
        li.send_message(p, "job", None)                  # not connected yet
    li.clock.advance(hours=11)
    assert {"type": "accepted", "public_id": "mariam-fathy"}.items() <= li.poll_events()[0].items()
    chat = li.send_message(p, "Here is the job", None)
    li.clock.advance(hours=21)
    reply = [e for e in li.poll_events() if e["type"] == "message"][0]
    assert reply["chat_id"] == chat and "apply" in reply["text"]


def test_forced_warning(li):
    li.fail_next = "You've reached the weekly invitation limit"
    with pytest.raises(LinkedInError) as e:
        li.send_invite(li.get_profile("omar-khalil"), "Hi")
    assert e.value.warning
