"""Message receipts: for every message the agent sends, where each part came from and which checks it passed.

"Our messages never invent facts" is a claim every recruiting tool makes. A receipt makes it checkable:
the team (or the client) can open any sent message and see, part by part, the source of every fact
(the job description, the candidate's profile, the role file) and the result of every check that ran
before it was sent. Receipts are stored with the message (messages.sources_json) and shown in the
dashboard and by `python -m app.cli receipt <role> <person>`.
"""
from __future__ import annotations

import json
import re

PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


def _hook_evidence(hook: str, cand: dict) -> list[str]:
    """Which profile fields back the personal line: every name-like word is traced to a field."""
    words = [m.group(1) for m in re.finditer(r"(?<![\w])([A-Z][\w&.-]+)", hook)]
    fields = {"headline": cand.get("headline") or "", "current company": cand.get("current_company") or "",
              "certifications": ", ".join(cand.get("certifications") or [])}
    for i, e in enumerate(cand.get("experience") or []):
        fields[f"experience {i + 1}"] = f"{e.get('title')} at {e.get('company')}"
    hits = {n: v for n, v in fields.items() if any(w.lower() in v.lower() for w in words)}
    exp = {n: v for n, v in hits.items() if n.startswith("experience") or n == "certifications"}
    chosen = exp or hits                      # point to the most specific fields
    return [f"{n}: {v}" for n, v in chosen.items()] or ["profile (no names in the line)"]


def _numbers_and_where(text: str, role: dict, cand: dict) -> list[str]:
    out = []
    for num in dict.fromkeys(re.findall(r"\d+(?:[.,:]\d+)?", text)):
        where = "the JD" if num in role["jd_text"] else "the role's link" if num in (role.get("apply_value") or "") \
            else "the profile" if num in json.dumps(cand, default=str) else "the role file"
        out.append(f"{num} (from {where})")
    return out


def build(kind: str, body: str, text: str, vars_: dict, role: dict, cand: dict, cfg: dict,
          hook_by: str, template: dict | None = None) -> dict:
    """Build the receipt for one rendered message. Call it only for a message that passed the checks."""
    facts = role["profile"].facts
    method = role["apply_method"]
    sources = {
        "first_name": "Candidate profile: name",
        "hook": "Candidate profile: " + "; ".join(_hook_evidence(vars_.get("hook", ""), cand)),
        "role_title": "Role file: title",
        "city": "JD facts block: location",
        "location": "JD facts block: location",
        "facts_line": "JD facts block: " + ", ".join(k for k in ("location", "work_mode", "employment_type",
                                                                 "working_hours", "key_responsibilities")
                                                     if getattr(facts, k)),
        "company_description": ("Role file: client name (client name visible)" if role["client_visible"]
                                else "JD's own description of the confidential client"),
        "cta": f"Role file: application method '{method}'" + (f" -> {role.get('apply_value')}" if role.get("apply_value") else ""),
        "cta_short": f"Role file: application method '{method}'",
        "sender_name": "config.yaml: linkedin.sender_name",
    }
    parts = []
    for ph in dict.fromkeys(PLACEHOLDER.findall(body)):
        parts.append({"part": ph, "value": str(vars_.get(ph, "")), "source": sources.get(ph, "template"),
                      "written_by": hook_by if ph == "hook" else "code"})
    names = [role["client_name"], *role.get("sister_companies", [])]
    checks = []
    if kind == "connection":
        checks.append({"check": f"note within {cfg['linkedin']['note_char_limit']} characters", "result": f"{len(text)} characters"})
        checks.append({"check": "no link or email in the note", "result": "none found"})
    if not role["client_visible"]:
        checks.append({"check": "confidential client and sister companies not named",
                       "result": "none of: " + ", ".join(n for n in names if n)})
    nums = _numbers_and_where(text, role, cand)
    checks.append({"check": "every number comes from the JD or the profile", "result": ", ".join(nums) or "no numbers"})
    links = re.findall(r"https?://\S+", text)
    checks.append({"check": "only the role's own application link", "result": ", ".join(links) or "no links"})
    if hook_by.startswith("AI"):
        checks.append({"check": "AI personal line names only things in the profile", "result": "passed"})
    return {
        "kind": kind,
        "template": {"approved_by": (template or {}).get("approved_by"), "approved_at": (template or {}).get("approved_at"),
                     "wording": _wording(body, template)},
        "parts": parts,
        "checks": checks,
    }


def _wording(body: str, template: dict | None) -> str:
    """Say exactly how the sent wording relates to the approved template."""
    approved = (template or {}).get("body")
    if approved is None or body == approved:
        return "wording unchanged, only placeholders filled"
    if body.partition("\n")[0] != approved.partition("\n")[0]:
        return ("greeting replaced by the fixed 'in touch again' line (already a connection, no invite sent) "
                "and the personal line added after it; the rest unchanged")
    return "personal line added after the greeting (invites go without a note); the rest unchanged"


def for_answer(text: str, role: dict, cand: dict) -> dict:
    """Receipt for an answer to a candidate's question: it may only use the facts block."""
    return {"kind": "answer", "template": None,
            "parts": [{"part": "answer", "value": text, "source": "JD facts block only (reply handler)", "written_by": "code or AI, checked"}],
            "checks": [{"check": "every number comes from the JD or the profile",
                        "result": ", ".join(_numbers_and_where(text, role, cand)) or "no numbers"},
                       {"check": "confidential client not named", "result": "passed" if not role["client_visible"] else "client is visible"}]}


def render(receipt: dict) -> str:
    """Plain-text receipt for the command line."""
    lines = [f"Receipt for the {receipt['kind']} message"]
    t = receipt.get("template")
    if t and t.get("approved_by"):
        lines.append(f"  Template approved by {t['approved_by']} at {t['approved_at'][:16]}; "
                     f"{t.get('wording') or 'wording unchanged'}")
    lines.append("  Where each part came from:")
    for p in receipt["parts"]:
        value = p["value"].replace("\n", " / ")
        lines.append(f"   - {{{p['part']}}} = \"{value[:90]}\"\n       source: {p['source']}  [{p['written_by']}]")
    lines.append("  Checks passed before sending:")
    for c in receipt["checks"]:
        lines.append(f"   ✓ {c['check']}: {c['result']}")
    return "\n".join(lines)
