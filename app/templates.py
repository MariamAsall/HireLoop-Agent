"""Step 2 (draft + one-time approval) and step 5-7 rendering, with fact checks before anything is sent."""
from __future__ import annotations

import json
import re
from datetime import datetime

from .llm import LLM, prompt
from .models import Templates

KINDS = ("connection", "job", "follow_up")

DEFAULTS = {
    "en": Templates(
        connection=("Hi {first_name}, I noticed {hook}. I'm hiring a {role_title} in {city} for "
                    "{company_description} and thought of you. Open to connect?"),
        job=("Thanks for connecting, {first_name}.\n\n"
             "I'm recruiting for {company_description}, who are hiring a {role_title}:\n"
             "{facts_line}\n\n"
             "{cta}\n\n"
             "Happy to answer any questions here.\n{sender_name}, HireLoop"),
        follow_up=("Hi {first_name}, a quick follow-up on the {role_title} role. If it's of interest, {cta_short}. "
                   "If the timing isn't right, no problem at all; just tell me and I won't message again."),
    ),
    "ar": Templates(
        connection=("أهلاً {first_name}، لفت نظري {hook}. بنرشّح حالياً لوظيفة {role_title} في {city} "
                    "لدى {company_description}، وحسيت إن خبرتك مناسبة. يسعدني نتواصل."),
        job=("شكراً على قبول الدعوة يا {first_name}.\n\n"
             "بنرشّح لوظيفة {role_title} لدى {company_description}:\n"
             "{facts_line}\n\n"
             "{cta}\n\n"
             "لو عندك أي سؤال، اكتبلي هنا.\n{sender_name}، HireLoop"),
        follow_up=("أهلاً {first_name}، حبيت أتابع معاك بخصوص وظيفة {role_title}. لو مهتم، {cta_short}. "
                   "ولو التوقيت مش مناسب مفيش أي مشكلة، قولّي ومش هبعت تاني."),
    ),
}

CTA = {
    "en": {
        "link": ("If it sounds interesting, you can apply in a couple of minutes here: {apply_value}",
                 "you can apply here: {apply_value} (it takes a couple of minutes)"),
        "email": ('If it sounds interesting, please send your CV to {apply_value} with "{role_title}" in the subject.',
                  "you can send your CV to {apply_value}"),
        "linkedin_cv": ("If it sounds interesting, just reply here with your CV (PDF) and I'll pass it straight "
                        "to the hiring team.", "you can simply reply here with your CV"),
    },
    "ar": {
        "link": ("لو الفرصة مناسبة ليك، تقدر تقدّم من هنا في دقيقتين: {apply_value}", "تقدر تقدّم من هنا: {apply_value} (مش هياخد غير دقيقتين)"),
        "email": ('لو الفرصة مناسبة ليك، ابعت السي في على {apply_value} واكتب "{role_title}" في العنوان.',
                  "تقدر تبعت السي في على {apply_value}"),
        "linkedin_cv": ("لو الفرصة مناسبة ليك، ابعتلي السي في هنا في الشات وأنا هوصّله لفريق التوظيف مباشرة.",
                        "تقدر تبعت السي في هنا في الشات"),
    },
}

LABELS = {"en": ("Location", "Hours", "Main work"), "ar": ("المكان", "المواعيد", "طبيعة الشغل")}
PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
ALLOWED_PLACEHOLDERS = {"first_name", "hook", "role_title", "company_description", "location", "city",
                        "facts_line", "cta", "cta_short", "sender_name"}


def facts_line(role: dict, lang: str) -> str:
    f = role["profile"].facts
    loc_l, hrs_l, work_l = LABELS[lang]
    tr = (role.get("translations") or {}).get(lang)
    if tr:
        return "\n".join(f"- {label}: {tr[key]}" for label, key in
                         ((loc_l, "location"), (hrs_l, "working_hours"), (work_l, "main_work")) if tr.get(key))
    lines = []
    loc = ", ".join(x for x in (f.location, f.work_mode, f.employment_type) if x)
    if loc:
        lines.append(f"- {loc_l}: {loc}")
    if f.working_hours:
        lines.append(f"- {hrs_l}: {f.working_hours}")
    if f.key_responsibilities:
        lines.append(f"- {work_l}: {f.key_responsibilities[0].rstrip('.')}")
    return "\n".join(lines)


def city(role: dict) -> str:
    loc = role["profile"].facts.location or (role["profile"].locations or ["Egypt"])[0]
    return loc.split("(")[0].strip()


def variables(role: dict, cand: dict, hook: str, cfg: dict) -> dict:
    lang = role.get("language", "en")
    cta, cta_short = CTA[lang][role["apply_method"]]
    fmt = {"apply_value": role.get("apply_value") or "", "role_title": role["title"]}
    tr = (role.get("translations") or {}).get(lang) or {}
    if tr.get("role_title"):
        fmt["role_title"] = tr["role_title"]
    return {
        "first_name": (cand.get("name") or "").split()[0] if cand.get("name") else "there",
        "hook": hook,
        "role_title": tr.get("role_title", role["title"]),
        "company_description": role["client_name"] if role["client_visible"]
        else tr.get("company_description", role["profile"].facts.company_description),
        "location": tr.get("location", role["profile"].facts.location or ""),
        "city": tr.get("city", city(role)),
        "facts_line": facts_line(role, lang),
        "cta": cta.format(**fmt),
        "cta_short": cta_short.format(**fmt),
        "sender_name": cfg["linkedin"].get("sender_name", "HireLoop"),
    }


def fill(template: str, vars_: dict) -> str:
    return PLACEHOLDER.sub(lambda m: str(vars_.get(m.group(1), m.group(0))), template)


# ---------- checks ----------

def template_problems(t: Templates) -> list[str]:
    probs = []
    for kind in KINDS:
        body = getattr(t, kind)
        bad = set(PLACEHOLDER.findall(body)) - ALLOWED_PLACEHOLDERS
        if bad:
            probs.append(f"{kind}: unknown placeholders {sorted(bad)}")
    if re.search(r"https?://|@|\{cta", t.connection):
        probs.append("connection: must not contain a link, email or application step")
    if "{cta}" not in t.job:
        probs.append("job: must contain {cta}")
    if "{cta_short}" not in t.follow_up:
        probs.append("follow_up: must contain {cta_short}")
    return probs


def message_problems(text: str, kind: str, role: dict, cand: dict, cfg: dict) -> list[str]:
    """Reject anything that could be an invented fact or a leak, before it goes out."""
    probs = []
    if PLACEHOLDER.search(text):
        probs.append("unfilled placeholder")
    if kind == "connection" and len(text) > cfg["linkedin"]["note_char_limit"]:
        probs.append(f"note is {len(text)} chars, limit {cfg['linkedin']['note_char_limit']}")
    if kind == "connection" and re.search(r"https?://|\S+@\S+", text):
        probs.append("link or email in connection note")
    if not role["client_visible"]:
        names = [role["client_name"], *role.get("sister_companies", [])]
        for n in names:
            if n and n.lower() in text.lower():
                probs.append(f"confidential client name '{n}' in message")
    allowed = " ".join([
        role["jd_text"], role["profile"].model_dump_json(), json.dumps(role.get("translations") or {}, ensure_ascii=False), json.dumps(cand, ensure_ascii=False, default=str),
        role.get("apply_value") or "",
    ])
    for num in re.findall(r"\d+(?:[.,:]\d+)?", text):
        if num not in allowed:
            probs.append(f"number '{num}' not in the JD or the profile")
    for url in re.findall(r"https?://\S+", text):
        if url.rstrip(".,)") != (role.get("apply_value") or ""):
            probs.append(f"unexpected link {url}")
    return probs


# ---------- drafting and approval ----------

def draft(role: dict, llm: LLM, cfg: dict) -> Templates:
    lang = role.get("language", "en")
    limit = cfg["linkedin"]["note_char_limit"]
    sys = (prompt("template_drafter").replace("{note_limit}", str(limit))
           .replace("{note_target}", str(int(limit * 0.45)))
           .replace("{language}", "Arabic" if lang == "ar" else "English"))
    user = json.dumps({
        "role_title": role["title"],
        "facts": role["profile"].facts.model_dump(),
        "client_name_visibility": "visible" if role["client_visible"] else "confidential",
        "application_method": role["apply_method"],
        "example_of_good_templates": DEFAULTS[lang].model_dump(),
    }, ensure_ascii=False, indent=2)
    out = llm.parse(system_prompt=sys, user=user, schema=Templates)
    if out is None or template_problems(out):
        return DEFAULTS[lang].model_copy()
    return out


def save_drafts(conn, role_id: str, t: Templates) -> None:
    for kind in KINDS:
        conn.execute("INSERT INTO templates(role_id, kind, body) VALUES(?,?,?) ON CONFLICT(role_id, kind) "
                     "DO UPDATE SET body=excluded.body, approved_at=NULL, approved_by=NULL",
                     (role_id, kind, getattr(t, kind)))
    conn.commit()


def load_templates(conn, role_id: str) -> dict[str, dict]:
    return {r["kind"]: dict(r) for r in conn.execute("SELECT * FROM templates WHERE role_id=?", (role_id,))}


def approve(conn, role_id: str, by: str, now: datetime, edits: dict[str, str] | None = None) -> list[str]:
    current = load_templates(conn, role_id)
    if set(current) != set(KINDS):
        return ["templates not drafted yet"]
    bodies = {k: (edits or {}).get(k, v["body"]) for k, v in current.items()}
    probs = template_problems(Templates(**bodies))
    if probs:
        return probs
    for kind, body in bodies.items():
        conn.execute("UPDATE templates SET body=?, approved_at=?, approved_by=? WHERE role_id=? AND kind=?",
                     (body, now.isoformat(), by, role_id, kind))
    conn.commit()
    return []


def approved(conn, role_id: str) -> bool:
    t = load_templates(conn, role_id)
    return set(t) == set(KINDS) and all(v["approved_at"] for v in t.values())


# ---------- personalisation ----------

HOOK_LINE = {"en": "I noticed {hook}, which is why I thought of you.", "ar": "لفت نظري {hook}، وعشان كده فكرت فيك."}


REGREET = {"en": "Hi {first_name}, good to be in touch again.", "ar": "أهلاً {first_name}، مبسوط إننا بنتواصل تاني."}


def with_hook_line(body: str, kind: str, role: dict, cfg: dict, already_connected: bool = False) -> str:
    """When invitations go without a note (free LinkedIn account), the personal line moves into the job
    message, right after the greeting, so every candidate still gets one true detail from their profile.

    Someone from the talent pool who is already a connection gets no invitation at all, so "Thanks for
    connecting" would be wrong: the greeting becomes a fixed "good to be in touch again" line, and the
    personal line moves in the same way."""
    if kind != "job" or "{hook}" in body:
        return body
    lang = role.get("language", "en")
    first, _, rest = body.partition("\n")
    if already_connected:
        first = REGREET[lang]
    elif cfg["linkedin"].get("invite_notes", True):
        return body
    return f"{first}\n\n{HOOK_LINE[lang]}\n{rest}"


def hook_problems(hook: str, cand: dict) -> list[str]:
    """The personal line may only use facts from the profile: every name-like word must appear in it."""
    profile = json.dumps(cand, ensure_ascii=False, default=str).lower()
    words = [m.group(1) for m in re.finditer(r"(?<![\w])([A-Z][\w&.-]+)", hook) if m.start() > 0]
    missing = [w for w in words if w.lower().strip(".") not in profile]
    probs = [f"'{w}' is not in the profile" for w in missing]
    if len(hook) > 110:
        probs.append("personal line too long")
    return probs


def personalize(kind: str, role: dict, cand: dict, hooks: list[str], conn, cfg: dict, llm: LLM) -> tuple[str | None, list[str]]:
    """Fill the approved template for one candidate. Returns (text, problems)."""
    text, probs, _ = personalize_with_receipt(kind, role, cand, hooks, conn, cfg, llm)
    return text, probs


def personalize_with_receipt(kind: str, role: dict, cand: dict, hooks: list[str], conn, cfg: dict,
                             llm: LLM, already_connected: bool = False) -> tuple[str | None, list[str], dict | None]:
    """Fill the approved template for one candidate. Returns (text, problems, receipt).

    The approved wording never changes: the AI may only write the personal line that goes into the {hook}
    slot. Code then fills every other placeholder and checks the result. If the AI's line fails a check, the
    rule-built lines are tried, longest first. The receipt records where every part came from."""
    from . import receipts
    template = load_templates(conn, role["id"])[kind]
    body = with_hook_line(template["body"], kind, role, cfg, already_connected)
    tried: list[str] = []
    candidates = [(h, "rules (built from profile fields)") for h in (hooks or [""])]
    if llm.enabled and hooks and "{hook}" in body:
        from pydantic import BaseModel

        class Slot(BaseModel):
            hook: str
        sys = prompt("personalizer")
        user = json.dumps({"sentence_with_slot": next((ln for ln in body.splitlines() if "{hook}" in ln), body),
                           "language": role.get("language", "en"), "suggested_hook": hooks[0],
                           "candidate_profile": cand}, ensure_ascii=False, default=str)
        out = llm.parse(system_prompt=sys, user=user, schema=Slot, fast=True, max_tokens=300)
        if out and out.hook.strip():
            probs = hook_problems(out.hook.strip(), cand)
            if probs:
                tried += [f"ai line: {p}" for p in probs]
            else:
                candidates.insert(0, (out.hook.strip().rstrip("."), "AI (checked against the profile)"))
    seen = set()
    for h, by in candidates:
        if h in seen:
            continue
        seen.add(h)
        vars_ = variables(role, cand, h, cfg)
        text = fill(body, vars_)
        probs = message_problems(text, kind, role, cand, cfg)
        if not probs:
            return text, [], receipts.build(kind, body, text, vars_, role, cand, cfg, by, template)
        tried += probs
    return None, tried, None
