from types import SimpleNamespace
import pytest
from google.genai import errors
from app import llm as llm_mod
from app.config import ROOT, load_config
from app.llm import LLM
from app.models import QueryPlan

class FakeModels:
    def __init__(self, outputs):
        self.outputs, self.calls = list(outputs), 0
    def generate_content(self, model, contents, config):
        self.calls += 1
        out = self.outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        return SimpleNamespace(text=out, usage_metadata=SimpleNamespace(
            prompt_token_count=100, candidates_token_count=20, thoughts_token_count=0))

@pytest.fixture
def make(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    def _make(outputs):
        fake = FakeModels(outputs)
        llm_mod._clients["gemini"] = SimpleNamespace(models=fake)
        cfg = load_config(ROOT / "config.yaml", {"llm": {"min_seconds_between_calls": 0}})
        return LLM(cfg, True), fake
    yield _make
    llm_mod._clients.clear()

GOOD = '{"queries": [{"keywords": "Senior Accountant", "boolean": "\\"senior accountant\\"", "location": "Cairo"}]}'

def test_valid_json_is_parsed_even_in_fences(make):
    llm, _ = make(["```json\n" + GOOD + "\n```"])
    out = llm.parse(system_prompt="s", user="u", schema=QueryPlan)
    assert out.queries[0].location == "Cairo"
    assert llm.calls[0]["input"] == 100

def test_invalid_output_falls_back(make):
    llm, _ = make(['{"queries": "oops"}'])
    assert llm.parse(system_prompt="s", user="u", schema=QueryPlan) is None

def test_rate_limit_is_retried_once(make):
    llm, fake = make([errors.ClientError(429, {"error": {"message": "Please retry in 2s"}}), GOOD])
    assert llm.parse(system_prompt="s", user="u", schema=QueryPlan) is not None
    assert fake.calls == 2

def test_other_errors_fall_back(make):
    llm, _ = make([errors.ServerError(500, {"error": {"message": "internal"}})])
    assert llm.parse(system_prompt="s", user="u", schema=QueryPlan) is None

def test_busy_model_is_retried_once(make):
    llm, fake = make([errors.ServerError(503, {"error": {"message": "high demand"}}), GOOD])
    assert llm.parse(system_prompt="s", user="u", schema=QueryPlan) is not None
    assert fake.calls == 2
