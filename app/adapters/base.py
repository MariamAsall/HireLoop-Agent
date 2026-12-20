"""The only way the agent touches LinkedIn. Swap Unipile for the mock or a browser agent here."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from ..models import SearchQuery


class LinkedInError(Exception):
    """Any failed LinkedIn action. `warning=True` means LinkedIn itself pushed back (limit, restriction)."""
    def __init__(self, msg: str, warning: bool = False):
        super().__init__(msg)
        self.warning = warning


class LinkedInAdapter(ABC):
    name = "base"
    is_test_double = False   # True only for the mock: allowlist mode is not needed for fictional profiles

    @abstractmethod
    def search_people(self, query: SearchQuery, limit: int = 25) -> list[dict]:
        """Search results: at least public_id, name, headline, location."""

    @abstractmethod
    def get_profile(self, public_id: str) -> dict:
        """Full profile: experience, education, skills, certifications. Counts as a profile view."""

    @abstractmethod
    def send_invite(self, profile: dict, note: str) -> str:
        """Send a connection request with a note. Returns an invitation id."""

    @abstractmethod
    def withdraw_invite(self, invitation_id: str) -> None: ...

    @abstractmethod
    def send_message(self, profile: dict, text: str, chat_id: Optional[str]) -> str:
        """Send a message to a 1st-degree connection. Returns the chat id."""

    @abstractmethod
    def poll_events(self) -> list[dict]:
        """New events since last call. Each: {type: accepted|message|applied, public_id, text?, chat_id?,
        attachments?, at}. For Unipile these come from webhooks stored in the inbox table."""
