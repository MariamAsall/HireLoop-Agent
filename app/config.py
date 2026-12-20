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
    # Tests set RECRUITER_IGNORE_LOCAL_CONFIG so a developer's live settings never leak into them.
    if local.exists() and not os.environ.get("RECRUITER_IGNORE_LOCAL_CONFIG"):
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

def read_jd_file(path) -> str:
    """The JD can come as a PDF or a text file. PDFs are read page by page with pypdf."""
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader
        text = "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)
    else:
        text = path.read_text()
    if not text.strip():
        raise ValueError(f"No text found in {path}. A scanned PDF needs OCR first; paste the JD as text instead.")
    return text


def load_role_file(path) -> dict:
    """One YAML file per role (the intake form). The JD is either inline (`jd:`) or a file (`jd_file:`)."""
    path = Path(path)
    role = yaml.safe_load(path.read_text())
    if role.get("jd_file") and not role.get("jd"):
        jd_path = Path(role["jd_file"])
        role["jd"] = read_jd_file(jd_path if jd_path.is_absolute() else path.parent / jd_path)
    return role

def llm_enabled(cfg: dict) -> bool:
    mode = str(cfg["llm"]["enabled"]).lower()
    if mode in ("false", "off", "no"):
        return False
    if mode in ("true", "on", "yes"):
        return True
    return bool(os.environ.get("GEMINI_API_KEY"))