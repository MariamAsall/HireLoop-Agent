import os
from datetime import datetime
from pathlib import Path

import pytest

os.environ["RECRUITER_IGNORE_LOCAL_CONFIG"] = "1"   # tests never read config.local.yaml


from app import templates as tpl  # noqa: E402
from app.adapters.mock import MockLinkedIn  # noqa: E402
from app.clock import CAIRO, Clock  # noqa: E402
from app.config import ROOT, load_config, load_role_file  # noqa: E402
from app.db import connect  # noqa: E402
from app.guard import Guard  # noqa: E402
from app.intake import intake, load_role, save_role  # noqa: E402
from app.llm import LLM  # noqa: E402
from app.outreach import Agent  # noqa: E402

SUNDAY_9AM = datetime(2026, 12, 20, 9, 0, tzinfo=CAIRO)


class Env:
    def __init__(self, tmp_path, overrides=None, roles=("senior_accountant", "financial_analyst"), approve=True):
        over = {"storage": {"db_path": str(tmp_path / "t.db"), "mock_state_path": str(tmp_path / "mock.json"),
                            "export_dir": str(tmp_path / "exports")},
                "llm": {"enabled": False}, "pacing": {"scale": 0}}
        for k, v in (overrides or {}).items():
            over.setdefault(k, {}).update(v)
        self.cfg = load_config(ROOT / "config.yaml", over)
        self.clock = Clock(SUNDAY_9AM)
        self.conn = connect(self.cfg["storage"]["db_path"])
        self.li = MockLinkedIn(self.cfg["storage"]["mock_state_path"], self.clock)
        self.guard = Guard(self.cfg, self.conn, self.clock, set(), True)
        self.llm = LLM(self.cfg, False)
        self.agent = Agent(self.cfg, self.conn, self.clock, self.li, self.guard, self.llm)
        for name in roles:
            role = load_role_file(ROOT / "roles" / f"{name}.yaml")
            save_role(self.conn, role, intake(role, self.llm), self.clock.now())
            tpl.save_drafts(self.conn, role["id"], tpl.draft(load_role(self.conn, role["id"]), self.llm, self.cfg))
            if approve:
                tpl.approve(self.conn, role["id"], "test", self.clock.now())

    def run_days(self, days, step=3):
        end = self.clock.now().timestamp() + days * 86400
        while self.clock.now().timestamp() < end:
            self.agent.run_once()
            self.clock.advance(hours=step)

    def statuses(self, role_id=None):
        q = "SELECT c.linkedin_id, rc.role_id, rc.status FROM role_candidates rc JOIN candidates c ON c.id=rc.candidate_id"
        rows = self.conn.execute(q).fetchall()
        return [(r[0], r[1], r[2]) for r in rows if role_id is None or r[1] == role_id]


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


@pytest.fixture
def make_env(tmp_path):
    return lambda **kw: Env(tmp_path, **kw)
