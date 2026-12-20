"""Loads config.yaml (+ optional config.local.yaml) and role files."""
from __future__ import annotations
import copy, os
from pathlib import Path
from typing import Any
import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
KEYS = {"gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}

def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out

def load_config(path=None, overrides: dict | None = None) -> dict[str, Any]:
    path = Path(path) if path else ROOT / "config.yaml"
    cfg = yaml.safe_load(path.read_text())
    local = path.with_name("config.local.yaml")
    if local.exists():
        cfg = _merge(cfg, yaml.safe_load(local.read_text()) or {})
    if overrides:
        cfg = _merge(cfg, overrides)
    for key in ("db_path", "mock_state_path", "export_dir"):
        p = Path(cfg["storage"][key])
        cfg["storage"][key] = str(p if p.is_absolute() else ROOT / p)
    return cfg

def load_allowlist() -> set[str]:
    p = ROOT / "allowlist.yaml"
    if not p.exists():
        return set()
    return {x["public_id"] for x in (yaml.safe_load(p.read_text()) or {}).get("profiles", [])}

def load_role_file(path) -> dict:
    return yaml.safe_load(Path(path).read_text())

def llm_enabled(cfg: dict) -> bool:
    mode = str(cfg["llm"]["enabled"]).lower()
    if mode in ("false", "off", "no"):
        return False
    if mode in ("true", "on", "yes"):
        return True
    return bool(os.environ.get(KEYS.get(cfg["llm"].get("provider", "gemini"), "")))