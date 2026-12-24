"""Step 8: a no stops for good, simple questions are answered only from the JD, the rest goes to a human."""
from app.config import ROOT, load_role_file
from app.intake import rule_intake
from app.replies import decide

FACTS = rule_intake(load_role_file(ROOT / "roles/senior_accountant.yaml")).facts
HINT = "you can apply here: https://hireloop.example/jobs/senior-accountant-cairo"


class NoAI:
    enabled = False


class YesManAI:
    """An AI that would wrongly call everything 'interested'."""
    enabled = True

    def parse(self, *, schema, **kw):
        return schema(classification="interested")


def d(text, attachments=(), llm=NoAI(), visible=False):
    return decide(text, list(attachments), [], FACTS, HINT, visible, llm)


def test_no_is_caught_in_code_before_the_ai():
    assert d("Thanks but I'm not interested", llm=YesManAI()).classification == "not_interested"
    assert d("شكرا بس مش مهتم").classification == "not_interested"


def test_cv_in_chat_counts_as_applied():
    assert d("Here is my CV", ["cv.pdf"]).classification == "cv_sent"


def test_simple_question_is_answered_from_the_jd_only():
    r = d("Is it remote or on site?")
    assert r.classification == "question" and not r.escalate
    assert "on site" in r.answer and "New Cairo" in r.answer


def test_salary_not_in_jd_goes_to_a_human():
    r = d("What is the salary?")
    assert r.escalate and "salary" in r.escalation_reason and not r.answer


def test_confidential_client_name_question_goes_to_a_human():
    assert d("Which company is it?").escalate
