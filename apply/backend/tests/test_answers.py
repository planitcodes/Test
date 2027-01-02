import pytest

from apply_app import ai
from apply_app.models import Job
from apply_app.profile import CandidateProfile, computed_years
from apply_app.qa import Question, map_to_fact, match_option, recall, remember, resolve, sensitivity_of, similarity

YN = ["Yes", "No"]


def ask(s, p, label, type="radio", options=None, required=True, company="Acme", **kw):
    return resolve(
        s,
        Question(label, type, required, YN if options is None and type == "radio" else options or [], **kw),
        p,
        Job(company=company, title="Associate", location="", description="", department=""),
    )


@pytest.mark.parametrize(
    "label,value",
    [
        ("Are you legally authorized to work in the United States?", "Yes"),
        ("Will you now or in the future require visa sponsorship?", "No"),
        ("Do you need sponsorship to work in the US?", "No"),
        ("Are you authorized to work in the U.S. without sponsorship?", "Yes"),
        ("Are you willing to relocate?", "Yes"),
    ],
)
def test_profile_answers(s, profile, label, value):
    r = ask(s, profile, label)
    assert (r.value, r.source, r.status) == (value, "profile", "auto")


def test_sponsorship_flips_the_combined_question(s, profile):
    p = profile.model_copy(update={"requires_sponsorship": True})
    assert ask(s, p, "Are you authorized to work in the US without sponsorship?").value == "No"
    assert ask(s, p, "Are you authorized to work in the US?").value == "Yes"


@pytest.mark.parametrize(
    "label",
    [
        "Are you authorized to work in Canada?",
        "Are you authorized to work in the country where this job is located?",
        "Is it true that you do not require visa sponsorship?",
    ],
)
def test_ambiguous_authorization_goes_to_the_user(s, profile, label):
    assert ask(s, profile, label).status == "needs_review"


def test_unknown_facts_are_never_guessed(s):
    r = ask(s, CandidateProfile(), "Are you legally authorized to work in the United States?")
    assert r.value == "" and r.status == "needs_review"


@pytest.mark.parametrize(
    "label,kind",
    [
        ("Have you ever been convicted of a felony?", "background"),
        ("Are you subject to a non-compete agreement?", "employment_restriction"),
        ("I certify that the information is true and complete", "legal_declaration"),
        ("What is your gender?", "demographic"),
        ("Are you a protected veteran?", "demographic"),
        ("Do you have any relatives employed here?", "conflict"),
        ("Have you previously worked for Acme?", "conflict"),
    ],
)
def test_sensitive_questions_need_review_even_when_remembered(s, profile, label, kind):
    remember(s, label, "No")
    r = ask(s, profile, label)
    assert r.sensitivity == kind and r.status == "needs_review" and r.value == "No"


def test_optional_demographics_are_left_blank(s, profile):
    r = ask(s, profile, "Race / Ethnicity", required=False)
    assert r.status == "skipped" and not r.value


def test_single_checkbox_is_treated_as_an_attestation(s, profile):
    assert ask(s, profile, "Yes, count me in", type="checkbox").status == "needs_review"


@pytest.mark.parametrize(
    "label",
    [
        "Have you passed the Series 79?",
        "How many years of experience with formulary review do you have?",
        "Do you have at least 5 years of private equity experience?",
    ],
)
def test_specific_qualifications_are_not_inferred(s, profile, label):
    r = ask(s, profile, label, type="text")
    assert r.status == "needs_review" and not r.value and r.sensitivity == "unverified_qualification"


def test_total_years_picks_the_right_band(s, profile):
    r = ask(
        s,
        profile,
        "How many years of professional experience do you have?",
        type="select",
        options=["0-2 years", "3-5 years", "6+ years"],
    )
    assert r.value == "3-5 years"


@pytest.mark.parametrize(
    "a,b",
    [
        ("What are your salary expectations?", "Please share your desired compensation"),
        ("Why are you interested in this company?", "What attracts you to our firm?"),
        ("Describe your prior authorization experience", "Tell us about your background in prior authorizations"),
        ("Describe your vaccine experience", "What is your background with immunizations?"),
        ("Are you open to moving for this role?", "Are you willing to relocate for this position?"),
    ],
)
def test_rewordings_match(a, b):
    assert similarity(a, b) >= 0.72


@pytest.mark.parametrize(
    "a,b",
    [
        ("Will you require sponsorship?", "Are you authorized to work without sponsorship?"),
        ("Are you authorized to work in the United States?", "Are you authorized to work in Canada?"),
        ("Do you have 3 years of experience in managed care?", "Do you have 5 years of experience in managed care?"),
        ("Why are you interested in this company?", "Describe your prior authorization experience"),
        ("Do you have a car?", "Do you not have a car?"),
    ],
)
def test_lookalikes_do_not_match(a, b):
    assert similarity(a, b) < 0.72


def test_company_answers_stay_with_the_company(s):
    remember(s, "Why are you interested in this company?", "Because Acme", "Acme")
    assert recall(s, "What attracts you to our firm?", "Acme")[0].answer == "Because Acme"
    assert recall(s, "What attracts you to our firm?", "Other Co")[0] is None


def test_memory_answer_must_fit_the_options(s, profile):
    remember(s, "Which office do you prefer?", "Boston")
    assert (
        ask(s, profile, "Which office do you prefer?", type="select", options=["Boston", "New York"]).value == "Boston"
    )
    assert not ask(s, profile, "Which office do you prefer?", type="select", options=["Austin", "New York"]).value


class FakeAI:
    model = "fake"

    def __init__(self, answer="", answerable=True, match=None):
        self.a, self.ok, self.m, self.asked = answer, answerable, match, []

    def draft_answer(self, question, job, profile, resume, limit):
        self.asked.append(question)
        return ai.DraftAnswer(answerable=self.ok, answer=self.a, evidence=[])

    def match_question(self, question, stored):
        return self.m


def test_ai_drafts_always_need_review(s, profile):
    ai.set_override(FakeAI("I worked on Prior authorization and formulary review at Example Health."))
    r = ask(s, profile, "What makes you a good fit?", type="textarea")
    assert (r.source, r.status) == ("ai", "needs_review")


def test_ai_inventions_are_pointed_out(s, profile):
    ai.set_override(FakeAI("I led 14 programs at Pfizer."))
    r = ask(s, profile, "What makes you a good fit?", type="textarea")
    assert "14" in r.reason and "Pfizer" in r.reason


def test_ai_declining_leaves_it_to_the_user(s, profile):
    ai.set_override(FakeAI(answerable=False))
    r = ask(s, profile, "What is your favorite project?", type="textarea")
    assert not r.value and r.status == "needs_review"


def test_ai_never_sees_sensitive_questions(s, profile):
    ai.set_override(f := FakeAI("No"))
    for q in (
        "Have you ever been convicted of a crime?",
        "Are you bound by a non-solicit?",
        "What is your date of birth?",
    ):
        ask(s, profile, q, type="text")
    assert f.asked == []


@pytest.mark.parametrize(
    "value,options,want",
    [
        ("CA", ["California", "Colorado"], "California"),
        ("United States", ["Canada", "United States of America"], "United States of America"),
        ("Yes", ["Yes, I am authorized", "No, I am not"], "Yes, I am authorized"),
        ("Yes", ["Yes, as a citizen", "Yes, with a visa", "No"], None),
        ("Bachelor of Science", ["High School", "Bachelor's Degree", "Master's Degree"], "Bachelor's Degree"),
        ("07", ["January", "July"], "July"),
        ("Purple", ["Red", "Blue"], None),
        ("5", ["1-5", "5-10"], None),
    ],
)
def test_match_option(value, options, want):
    assert match_option(value, options) == want


@pytest.mark.parametrize(
    "label,key",
    [
        ("First Name *", "first_name"),
        ("Legal Last Name", "last_name"),
        ("E-mail", "email"),
        ("LinkedIn Profile URL", "linkedin_url"),
        ("State/Province", "state"),
        ("Reference's phone number and email", ""),
        ("Company you most admire", ""),
        ("Name of your manager", ""),
    ],
)
def test_map_to_fact(label, key):
    assert map_to_fact(label) == key


def test_plain_labels_are_not_sensitive():
    assert sensitivity_of("Has your pharmacist license ever been suspended or revoked?") == "background"
    assert sensitivity_of("Are you excluded from participation in any federal healthcare program?") == "background"
    assert sensitivity_of("Are you fully vaccinated against COVID-19?") == "health"
    assert sensitivity_of("Describe your vaccine experience") == ""
    assert sensitivity_of("Describe your prior authorization experience") == ""


def test_computed_years_ignores_overlap(profile):
    from datetime import date

    assert computed_years(profile, date(2024, 7, 1)) == pytest.approx(4.9, abs=0.1)
