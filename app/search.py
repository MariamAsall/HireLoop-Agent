"""Step 3: build LinkedIn search queries (AI, with an offline rule fallback)."""
from __future__ import annotations

from .llm import LLM, prompt
from .models import QueryPlan, SearchProfile, SearchQuery

BIG4 = ["EY", "PwC", "Deloitte", "KPMG"]


def rule_queries(p: SearchProfile) -> QueryPlan:
    titles = p.titles[:4]
    t_or = " OR ".join(f'"{t.lower()}"' for t in titles)
    sk = " OR ".join(p.skills[:4]) or "accounting"
    loc = p.locations[0] if p.locations else "Egypt"
    qs = [
        SearchQuery(keywords=f"{titles[0]} {p.skills[0] if p.skills else ''}".strip(),
                    boolean=f"({t_or}) AND ({sk}) NOT (intern OR student OR trainee)",
                    location=loc, rationale="Core titles with the key tools"),
    ]
    targets = " ".join(p.target_companies_or_industries).lower()
    if "big 4" in targets:
        qs.append(SearchQuery(keywords=f"{titles[0]} audit", location=loc, company_filter=BIG4,
                              boolean=f'("audit senior" OR "senior auditor" OR "{titles[0].lower()}") AND (IFRS) NOT (intern OR student)',
                              rationale="Big 4 audit seniors moving into industry"))
    if "fmcg" in targets:
        qs.append(SearchQuery(keywords=f"{titles[0]} FMCG", location=loc,
                              boolean=f"({t_or}) AND (FMCG OR \"consumer goods\" OR food OR beverages)",
                              rationale="Same role in FMCG companies"))
    if "banks" in targets or "bank" in targets:
        qs.append(SearchQuery(keywords=f"{titles[0]} bank", location=loc,
                              boolean=f"({t_or}) AND (bank OR banking)", rationale="Same role in banks"))
    if len(p.locations) > 1:
        g = next((l for l in p.locations if l.lower() == "giza"), p.locations[-1])
        qs.append(SearchQuery(keywords=titles[0], location=g, boolean=f"({t_or})", rationale=f"Wider net in {g}"))
    return QueryPlan(queries=qs[:5])


def build_queries(p: SearchProfile, llm: LLM, exclusions: list[str]) -> QueryPlan:
    user = p.model_dump_json(indent=2) + "\n\nExcluded companies (never target): " + ", ".join(exclusions)
    out = llm.parse(system_prompt=prompt("query_builder"), user=user, schema=QueryPlan)
    if out is None or not out.queries:
        return rule_queries(p)
    out.queries = out.queries[:5]
    return out
