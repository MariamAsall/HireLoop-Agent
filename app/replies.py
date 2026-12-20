"""Step 8: classify a reply, answer simple questions from the facts, escalate the rest."""
from __future__ import annotations

import json
import re

from .llm import LLM, prompt
from .models import ReplyDecision, RoleFacts

NO = re.compile(r"\b(not interested|not looking|no thanks|no, thanks|happy where i am|not for me|"
                r"don'?t contact|stop messaging|unsubscribe|not at the moment|not right now|pass on this)\b|"
                r"(مش مهتم|لا شكرا|لا شكراً|مش بدور)", re.I)
YES = re.compile(r"\b(interested|i'?d like to apply|i will apply|i'?ll apply|sounds (good|interesting)|"
                 r"yes|sure|count me in|applied)\b|(مهتم|هقدم|تمام)", re.I)
TOPICS = [
    ("salary", re.compile(r"salary|pay|package|compensation|راتب|مرتب", re.I)),
    ("client", re.compile(r"which company|company name|who is the (client|company)|اسم الشركة", re.I)),
    ("location", re.compile(r"where|location|remote|on.?site|hybrid|office|wfh|work from home|مكان|فين", re.I)),
    ("hours", re.compile(r"hours|time|shift|schedule|days|مواعيد|ساعات", re.I)),
    ("type", re.compile(r"full.?time|part.?time|contract|permanent|freelance", re.I)),
    ("benefits", re.compile(r"benefit|insurance|medical|allowance|مزايا|تأمين", re.I)),
    ("apply", re.compile(r"how (do|can) i apply|where (do|can) i apply|apply|link|تقديم", re.I)),
]


def rule_decide(text: str, attachments: list, facts: RoleFacts, apply_hint: str, client_visible: bool) -> ReplyDecision:
    if NO.search(text):
        return ReplyDecision(classification="not_interested")
    if attachments or re.search(r"\b(cv|resume)\b.*\b(attached|here)\b|here is my (cv|resume)", text, re.I):
        return ReplyDecision(classification="cv_sent")
    if "?" in text or re.match(r"\s*(what|where|when|how|is|are|can|do|does)\b", text, re.I):
        topics = [name for name, rx in TOPICS if rx.search(text)]
        if not topics:
            return ReplyDecision(classification="question", escalate=True, escalation_reason="question not covered by rules")
        parts = []
        for t in topics:
            if t == "salary":
                if not facts.salary:
                    return ReplyDecision(classification="question", escalate=True,
                                         escalation_reason="salary is not in the JD")
                parts.append(f"The JD states: {facts.salary}.")
            elif t == "client":
                if not client_visible:
                    return ReplyDecision(classification="question", escalate=True,
                                         escalation_reason="asks for the confidential client name")
            elif t == "location":
                if not (facts.location or facts.work_mode):
                    return ReplyDecision(classification="question", escalate=True, escalation_reason="location not in JD")
                parts.append("The role is " + ", ".join(x for x in (facts.work_mode, f"based in {facts.location}" if facts.location else None) if x) + ".")
            elif t == "hours":
                if not facts.working_hours:
                    return ReplyDecision(classification="question", escalate=True, escalation_reason="hours not in JD")
                parts.append(f"Working hours are {facts.working_hours}.")
            elif t == "type":
                if not facts.employment_type:
                    return ReplyDecision(classification="question", escalate=True, escalation_reason="type not in JD")
                parts.append(f"It's a {facts.employment_type} position.")
            elif t == "benefits":
                if not facts.benefits:
                    return ReplyDecision(classification="question", escalate=True, escalation_reason="benefits not in JD")
                parts.append("Benefits listed in the JD: " + ", ".join(facts.benefits) + ".")
            elif t == "apply":
                pass
        if not parts and "apply" not in topics:
            return ReplyDecision(classification="question", escalate=True, escalation_reason="no answer in the facts")
        end = "" if re.search(r"(https?://|@)\S+$", apply_hint) else "."
        answer = "Good question. " + " ".join(parts) + f" If it works for you, {apply_hint}{end}"
        return ReplyDecision(classification="question", answer=answer.replace("Good question.  ", "Good question. "))
    if YES.search(text):
        return ReplyDecision(classification="interested")
    return ReplyDecision(classification="other", escalate=True, escalation_reason="unclear reply")


def decide(text: str, attachments: list, thread: list[dict], facts: RoleFacts, apply_hint: str,
           client_visible: bool, llm: LLM) -> ReplyDecision:
    # Hard stop first, in code: a clear "no" never depends on the model.
    if NO.search(text):
        return ReplyDecision(classification="not_interested")
    if llm.enabled:
        user = json.dumps({"facts": facts.model_dump(), "application_step": apply_hint,
                           "client_name_visibility": "visible" if client_visible else "confidential",
                           "thread": thread[-6:], "latest_reply": text, "attachments": attachments},
                          ensure_ascii=False, default=str, indent=1)
        out = llm.parse(system_prompt=prompt("reply_handler"), user=user, schema=ReplyDecision, fast=True,
                        max_tokens=1200)
        if out is not None:
            if out.classification == "question" and not out.answer:
                out.escalate = True
            return out
    return rule_decide(text, attachments, facts, apply_hint, client_visible)
