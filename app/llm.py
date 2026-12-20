"""One wrapper for every AI call (Google Gemini), so the model can change in one file.

Every call returns a validated Pydantic object, or None. None means "use the offline rules instead"
(no API key, rate limit, network error, or output that failed validation), so the agent never acts
on unchecked AI output and the daily run never stops.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Optional, Type, TypeVar

from pydantic import BaseModel

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
PROMPTS = Path(__file__).resolve().parent / "prompts"

_clients: dict[str, object] = {}
_last_call = 0.0


def prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text()


def _json_from(text: str) -> str:
    """Models sometimes wrap JSON in ``` fences; keep only the JSON."""
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=0)
    return text[start:]


class LLM:
    def __init__(self, cfg: dict, enabled: bool):
        c = cfg["llm"]
        self.enabled = enabled
        self.smart = os.environ.get("GEMINI_MODEL") or c["smart_model"]
        self.fast = os.environ.get("GEMINI_FAST_MODEL") or c.get("fast_model") or self.smart
        self.min_gap = float(c.get("min_seconds_between_calls", 0))
        self.calls: list[dict] = []   # tokens per call, for the cost estimate

    @property
    def label(self) -> str:
        return f"gemini {self.smart}" if self.enabled else "offline rules"

    def parse(self, *, system_prompt: str, user: str, schema: Type[T], fast: bool = False,
              max_tokens: int = 4000) -> Optional[T]:
        if not self.enabled:
            return None
        model = self.fast if fast else self.smart
        try:
            text, usage = self._gemini(model, system_prompt, user, schema, max_tokens)
        except Exception as e:  # network, quota, safety block...
            log.warning("LLM call failed (%s), using offline rules: %s", type(e).__name__, str(e)[:200])
            return None
        self.calls.append({"model": model, **usage})
        try:
            return schema.model_validate_json(_json_from(text or ""))
        except Exception as e:
            log.warning("LLM output failed validation, using offline rules: %s", str(e)[:200])
            return None

    def _throttle(self) -> None:
        """Space calls out: the free tier allows only a few requests a minute."""
        global _last_call
        wait = self.min_gap - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()

    def _gemini(self, model, system_prompt, user, schema, max_tokens):
        from google import genai
        from google.genai import errors, types

        client = _clients.get("gemini")
        if client is None:
            client = _clients["gemini"] = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        system = (system_prompt + "\n\nReturn only one JSON object that matches this JSON schema:\n"
                  + json.dumps(schema.model_json_schema(), ensure_ascii=False))
        conf = types.GenerateContentConfig(system_instruction=system, temperature=0.2,
                                           max_output_tokens=max_tokens, response_mime_type="application/json")
        for attempt in range(2):
            self._throttle()
            try:
                resp = client.models.generate_content(model=model, contents=user, config=conf)
                break
            except errors.APIError as e:
                # 429 = rate limit, 503 = model busy: wait, then retry once.
                if getattr(e, "code", None) in (429, 503) and attempt == 0:
                    m = re.search(r"retry in ([\d.]+)s|retryDelay['\"]?:\s*['\"]?(\d+)", str(e))
                    delay = float(next(g for g in m.groups() if g)) if m else (30.0 if e.code == 429 else 10.0)
                    log.warning("Gemini busy (%s), waiting %.0fs and retrying", e.code, delay)
                    time.sleep(min(delay + 1, 70))
                    continue
                raise
        u = resp.usage_metadata
        usage = {"input": getattr(u, "prompt_token_count", 0) or 0,
                 "output": (getattr(u, "candidates_token_count", 0) or 0)
                           + (getattr(u, "thoughts_token_count", 0) or 0)}
        return resp.text, usage