"""Step 1: turn the JD + form inputs into a SearchProfile (AI, with an offline rule fallback)."""
from __future__ import annotations

import json
import re
from datetime import datetime

from .llm import LLM, prompt
from .models import RoleFacts, SearchProfile

TITLE_SYNONYMS = {
    "senior accountant": ["Senior Accountant", "Financial Accountant", "Senior Financial Accountant",
                          "Audit Senior", "Senior Auditor", "General Ledger Accountant", "Accountant"],
    "financial analyst": ["Financial Analyst", "FP&A Analyst", "Senior Financial Analyst",
                          "Finance Business Partner", "Business Analyst, Finance"],
}
TITLE_KEYWORDS = {
    "senior accountant": ["accountant", "accounting", "audit", "auditor", "ledger"],
    "financial analyst": ["analyst", "fp&a", "planning", "finance business partner"],
}
DISTRICTS = {
    "cairo": ["Cairo", "New Cairo", "Nasr City", "Maadi", "Heliopolis"],
    "giza": ["Giza", "6th of October", "Sheikh Zayed", "Dokki"],
}


def _years(must_haves: list[str]) -> tuple[int | None, int | None]:
    for m in must_haves:
        r = re.search(r"(\d+)\s*(?:to|-|–)\s*(\d+)\s*years", m, re.I)
        if r:
            return int(r.group(1)), int(r.group(2))
        r = re.search(r"(\d+)\+?\s*years", m, re.I)
        if r:
            return int(r.group(1)), None
    return None, None


def _locations(must_haves: list[str]) -> list[str]:
    out: list[str] = []
    for m in must_haves:
        r = re.search(r"based in (.+)", m, re.I)
        if r:
            for place in re.split(r",| or | and ", r.group(1)):
                place = place.strip().strip(".")
                if place:
                    out += DISTRICTS.get(place.lower(), [place])
    return list(dict.fromkeys(out))


def _degree(must_haves: list[str]) -> list[str]:
    for m in must_haves:
        if "degree" in m.lower():
            words = re.findall(r"[A-Za-z&]+", m.lower())
            kw = [w for w in words if w not in {"degree", "or", "and", "in", "a", "an"}]
            if "commerce" in kw:
                kw.append("bcom")
            return kw
    return []


def extract_facts(role: dict) -> RoleFacts:
    jd = role["jd"]
    first = jd.strip().splitlines()[0]
    low = jd.lower()
    loc = None
    r = re.search(r" - ([^,]+(?:\([^)]*\))?)", first)
    if r:
        loc = r.group(1).strip()
    mode = next((m for m in ("hybrid (3 days on site)", "hybrid", "on site", "remote") if m in first.lower()), None)
    emp = next((e for e in ("full time", "part time", "contract") if e in first.lower()), None)
    hours = None
    days = re.search(r"(sunday|saturday|monday) to (thursday|friday)", first, re.I)
    times = re.search(r"(\d{1,2}:\d{2})\s*to\s*(\d{1,2}:\d{2})", first)
    if days or times:
        hours = ", ".join(x for x in [days.group(0) if days else None,
                                       f"{times.group(1)} to {times.group(2)}" if times else None] if x)
    team = None
    t = re.search(r"join\s+its\s+([^.]+?)\.", jd, re.I | re.S)
    if t:
        team = " ".join(t.group(1).split())
    benefits: list[str] = []
    b = re.search(r"Benefits\s*\n(.+?)(?:\n\s*\n|$)", jd, re.S)
    if b:
        for line in b.group(1).splitlines():
            line = line.strip("-• .\t")
            benefits += [x.strip().rstrip(".") for x in line.split(",") if x.strip()]
    resp = []
    rb = re.search(r"Responsibilities\s*\n(.+?)(?:\n\s*\n|$)", jd, re.S)
    if rb:
        resp = [l.strip("-• ").strip() for l in rb.group(1).splitlines() if l.strip()][:4]
    salary = None
    s = re.search(r"(salary[^.\n]*\d[^.\n]*)", low)
    if s:
        salary = s.group(1)
    if role.get("client_visible"):
        company = role["client"]["name"]
    else:
        d = re.search(r"Our client, (a [^,]+?),", jd)
        company = d.group(1) if d else "a well-known company in Egypt"
    return RoleFacts(title=role["title"], location=loc, work_mode=mode, employment_type=emp,
                     working_hours=hours, team_and_reporting=team, benefits=benefits, salary=salary,
                     company_description=company, key_responsibilities=resp)


def rule_intake(role: dict) -> SearchProfile:
    mn, mx = _years(role["must_haves"])
    skills: list[str] = []
    for n in role["nice_to_haves"] + role["must_haves"]:
        skills += re.findall(r"\b(SAP|Oracle|IFRS|CMA|CPA|CFA|Power BI|Excel|FP&A)\b", n)
    return SearchProfile(
        titles=TITLE_SYNONYMS.get(role["title"].lower(), [role["title"]]),
        title_keywords=TITLE_KEYWORDS.get(role["title"].lower(), [role["title"].split()[-1].lower()]),
        skills=list(dict.fromkeys(skills)),
        min_years=mn, max_years=mx,
        locations=_locations(role["must_haves"]),
        degree_keywords=_degree(role["must_haves"]),
        must_haves=role["must_haves"], nice_to_haves=role["nice_to_haves"],
        target_companies_or_industries=role.get("target_companies_or_industries", []),
        facts=extract_facts(role),
    )


def intake(role: dict, llm: LLM) -> SearchProfile:
    user = json.dumps({
        "job_description": role["jd"],
        "role_title": role["title"],
        "must_haves": role["must_haves"],
        "nice_to_haves": role["nice_to_haves"],
        "target_companies_or_industries": role.get("target_companies_or_industries", []),
        "client_name": role["client"]["name"],
        "client_name_visibility": "visible" if role.get("client_visible") else "confidential",
    }, ensure_ascii=False, indent=2)
    out = llm.parse(system_prompt=prompt("intake"), user=user, schema=SearchProfile)
    if out is None:
        return rule_intake(role)
    # Code-side guards: the team's lists win, and the client name never leaks when confidential.
    out.must_haves, out.nice_to_haves = role["must_haves"], role["nice_to_haves"]
    if not role.get("client_visible") and role["client"]["name"].lower() in out.facts.company_description.lower():
        out.facts.company_description = rule_intake(role).facts.company_description
    return out


def save_role(conn, role: dict, profile: SearchProfile, now: datetime) -> None:
    c = role["client"]
    conn.execute("INSERT INTO clients(name, sister_companies) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET "
                 "sister_companies=excluded.sister_companies", (c["name"], json.dumps(c.get("sister_companies", []))))
    client_id = conn.execute("SELECT id FROM clients WHERE name=?", (c["name"],)).fetchone()["id"]
    conn.execute(
        """INSERT INTO roles(id, client_id, title, jd_text, search_profile, must_haves, nice_to_haves,
             target_companies, exclusions, target_count, apply_method, apply_value, client_visible, language,
             translations, status, created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET title=excluded.title, jd_text=excluded.jd_text,
             search_profile=excluded.search_profile, must_haves=excluded.must_haves,
             nice_to_haves=excluded.nice_to_haves, target_companies=excluded.target_companies,
             exclusions=excluded.exclusions, target_count=excluded.target_count,
             apply_method=excluded.apply_method, apply_value=excluded.apply_value,
             client_visible=excluded.client_visible, language=excluded.language,
             translations=excluded.translations, status=excluded.status""",
        (role["id"], client_id, role["title"], role["jd"], profile.model_dump_json(),
         json.dumps(role["must_haves"]), json.dumps(role["nice_to_haves"]),
         json.dumps(role.get("target_companies_or_industries", [])), json.dumps(role.get("exclusions", [])),
         role["target_count"], role["apply_method"], role.get("apply_value"), int(bool(role.get("client_visible"))),
         role.get("language", "en"), json.dumps(role.get("translations", {}), ensure_ascii=False),
         role.get("status", "open"), now.isoformat()),
    )
    conn.commit()


def load_role(conn, role_id: str) -> dict:
    r = conn.execute("SELECT r.*, c.name AS client_name, c.sister_companies FROM roles r "
                     "JOIN clients c ON c.id=r.client_id WHERE r.id=?", (role_id,)).fetchone()
    if not r:
        raise KeyError(f"unknown role {role_id}")
    d = dict(r)
    for k in ("must_haves", "nice_to_haves", "target_companies", "exclusions", "sister_companies", "translations"):
        d[k] = json.loads(d[k])
    d["profile"] = SearchProfile.model_validate_json(d["search_profile"])
    d["client_visible"] = bool(d["client_visible"])
    return d