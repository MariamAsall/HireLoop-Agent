"""Typed shapes passed between the steps. AI outputs are parsed into these and validated."""
from __future__ import annotations
from typing import Literal, Optional
from pydantic import BaseModel, Field

class RoleFacts(BaseModel):
    """The only facts the agent may state about a role. Anything else 'does not exist'."""
    title: str
    location: Optional[str] = None
    work_mode: Optional[str] = None
    employment_type: Optional[str] = None
    working_hours: Optional[str] = None
    team_and_reporting: Optional[str] = None
    benefits: list[str] = Field(default_factory=list)
    salary: Optional[str] = None             # only if stated in the JD
    company_description: str                 # client name, or the confidential description
    key_responsibilities: list[str] = Field(default_factory=list)

class SearchProfile(BaseModel):
    titles: list[str]
    title_keywords: list[str] = Field(default_factory=list)
    skills: list[str]
    min_years: Optional[int] = None
    max_years: Optional[int] = None
    locations: list[str]
    degree_keywords: list[str]
    must_haves: list[str]
    nice_to_haves: list[str]
    target_companies_or_industries: list[str] = Field(default_factory=list)
    facts: RoleFacts

class SearchQuery(BaseModel):
    keywords: str
    boolean: str
    location: str
    company_filter: list[str] = Field(default_factory=list)
    rationale: str = ""

class QueryPlan(BaseModel):
    queries: list[SearchQuery]

Verdict = Literal["yes", "no", "unknown"]

class CriterionCheck(BaseModel):
    criterion: str
    verdict: Verdict
    evidence: str = ""

class ScoreResult(BaseModel):
    must_haves: list[CriterionCheck]
    nice_to_haves: list[CriterionCheck]
    target_match: bool
    reason: str = Field(description="One line: strongest match and biggest gap")
    hook: str = Field(description="One specific, true detail from the profile")

class ScoredProfile(ScoreResult):
    public_id: str

class BatchScores(BaseModel):
    results: list[ScoredProfile]

class Templates(BaseModel):
    connection: str
    job: str
    follow_up: str

ReplyClass = Literal["interested", "not_interested", "question", "cv_sent", "other"]

class ReplyDecision(BaseModel):
    classification: ReplyClass
    answer: Optional[str] = None
    escalate: bool = False
    escalation_reason: Optional[str] = None