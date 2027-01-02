"""Decide how each application question is answered, and whether a person must look.

Order of trust: profile fact, then an answer the user approved before, then an AI
draft (always reviewed), then nothing. Sensitive questions are always reviewed.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from .ai import AIError, get_ai
from .models import AnswerMemory, Job, Resume
from .profile import CandidateProfile
from .resumes import sources_text, unsupported_claims
from .scoring import job_for_ai
from .settings_store import get_settings

# --- sensitivity ---------------------------------------------------------------

_SENSITIVE: list[tuple[str, str]] = [
    ("demographic", r"\b(gender|sex|pronouns?|race|racial|ethnic|ethnicity|hispanic|latin[oax]|veteran|military (status|service)|disabilit|disabled|sexual orientation|lgbt|transgender|date of birth|birth ?date|your age\b|how old|marital|religio|national origin|citizenship status|nationality)"),
    ("legal_declaration", r"\b(certif(y|ication that)|attest|affirm|declare|acknowledg|under penalty|true,? (and )?(complete|accurate|correct)|i (have read|understand|agree|consent|authorize)|agree to|consent to|terms (and|&|of)|privacy (policy|notice|statement)|e-?signature|sign(ature| here| below)|arbitration|background check|drug (test|screen))"),
    ("background", r"\b(convict|criminal|felony|misdemeanou?r|arrest|bankrupt|disciplin|investigat|licen[sc]e.{0,40}(revoked|suspended|surrendered|restricted|probation|denied)|\boig\b|(excluded|exclusion|ineligible).{0,60}(federal|medicare|medicaid|program|healthcare)|malpractice|regulatory (action|sanction|proceeding)|terminated|discharged|asked to resign|dismissed|fired|debarred|sanction|litigation|lawsuit)"),
    ("health", r"(covid|flu|influenza|hepatitis|\byou\b).{0,40}\bvaccinated|vaccination (status|record|requirement|polic)|proof of (vaccin|immuni)|\btb test|tuberculosis|medical (exemption|condition)"),
    ("employment_restriction", r"(non-?compet|non-?solicit|restrictive covenant|garden(ing)? leave|confidentiality (agreement|obligation)|contractual (obligation|restriction)|prevent you from|restrict(s|ed|ion)? (you|your)|bound by|subject to any agreement)"),
    ("conflict", r"(related to|relatives?|family member|government official|politically exposed|conflicts? of interest|outside (business|activit)|(previously|ever|formerly|currently) (worked|been employed|employed|work) (for|at|by|with)|referred by an? (client|employee)|board (member|seat)|personal (securities|trading|investment))"),
    ("unverified_qualification", r"(do you (have|hold|possess)|have you (ever )?(passed|completed|obtained|led|closed|managed|worked on)|are you (a )?(certified|licensed|proficient|fluent|able)|licen[sc]ure|board[- ]certified|\bbcps\b|\bbcacp\b|immunization certif|security clearance|at least \d+ years|minimum of \d+|\d+\+ years|how many years .*(with|in|of (?!(total|professional|work|relevant work|full))))"),
]  # fmt: skip
ALWAYS_REVIEW = {"demographic", "health", "legal_declaration", "background", "employment_restriction", "conflict"}


def sensitivity_of(text: str, kind: str = "") -> str:
    t = text.lower()
    return next((name for name, pattern in _SENSITIVE if re.search(pattern, t)), "")


# --- mapping a field to a profile fact ------------------------------------------

_US = r"(united states|\bu\.?s\.?a?\.?(?!\w)|\bamerica\b)"
_OTHER_PLACE = r"\b(canada|united kingdom|\buk\b|ireland|germany|france|switzerland|singapore|hong kong|australia|india|japan|china|dubai|uae|netherlands|europe|\beu\b|mexico|brazil)\b"

# Whole-label matches for plain fields. Long questions never reach these.
_LABEL_RULES: list[tuple[str, str]] = [
    ("first_name", r"(legal |given )?first name|given name(\(s\))?|fname|first"),
    ("middle_name", r"middle (name|initial)( \(optional\))?"),
    ("last_name", r"(legal )?last name|family name|surname|lname|last"),
    ("preferred_name", r"preferred (first )?name|nickname|name you go by"),
    ("full_name", r"(your |full |legal |full legal |candidate )?name|first (and|&) last name|name \(first and last\)"),
    ("email", r"(your |primary |personal |confirm |contact )?e-?mail( address)?|confirm your e-?mail"),
    ("phone", r"(your |primary |mobile |cell |home |contact )?(tele)?phone( number)?|mobile( number)?|cell"),
    ("address_line1", r"(street |home |mailing |current )?address( line)?( ?1)?|street"),
    ("address_line2", r"address( line)? ?2|apt\.?|apartment.*|suite|unit"),
    ("city_state", r"(current |your )?location( \(city\))?|city,? (and )?state|where are you (currently )?(located|based)"),
    ("city", r"city|town|city or town|current city"),
    ("state", r"state|province|state ?/ ?province|region|state or province"),
    ("postal_code", r"(postal|zip)( ?code)?|zip ?/ ?postal( code)?|postal ?/ ?zip( code)?"),
    ("country", r"country( of residence)?|country ?/ ?region|current country"),
    ("linkedin_url", r"linked ?in( profile| url| profile url| profile link)?( \(.*\))?"),
    ("website_url", r"(personal )?(website|portfolio)( url| link)?( \(.*\))?|other website"),
    ("current_employer", r"(current |most recent |present )(company|employer|organi[sz]ation|firm)( name)?|current or (most recent|previous) (company|employer)|org|company"),
    ("current_title", r"(current |most recent |present )(job )?(title|position|role)|current or (most recent|previous) (job )?title"),
    ("years_experience", r"(total )?years of (professional |work |relevant work |full-time )?experience"),
    ("school", r"school( name)?|university|college|school or university|institution"),
    ("degree", r"degree( type)?|highest degree( obtained| earned)?"),
    ("field_of_study", r"field of study|major|discipline|area of study|concentration"),
    ("gpa", r"(overall |cumulative |undergraduate )?(gpa|grade point average|overall result)( \(.*\))?"),
    ("graduation_year", r"graduation year|year of graduation"),
    ("compensation", r"(desired|expected|target) (salary|compensation|base salary|pay)( \(.*\))?|(salary|compensation) (expectations?|requirements?)"),
    ("notice_period", r"notice period|(earliest |available )?start date|availability"),
    ("how_heard", r"source|referral source"),
]  # fmt: skip

_QUESTION_RULES: list[tuple[str, str]] = [
    ("authorized_no_sponsorship", r"(authori[sz]ed|eligible|legally able|right to work|permitted).*\bwithout\b.*sponsor"),
    ("requires_sponsorship", r"(require|need|request).*(sponsor|visa)|sponsorship (now|required|needed)|visa sponsorship"),
    ("authorized_us", r"(authori[sz]ed|eligible|legally able|legal right|right to work|permitted|permission|authori[sz]ation).*\bwork|work authori[sz]ation"),
    ("willing_to_relocate", r"(willing|open|able|prepared) to relocat|would you relocate|relocation"),
    ("compensation", r"(what|please).*(salary|compensation|pay) (expectation|requirement|range)|(expected|desired) (salary|compensation)|compensation expectations"),
    ("years_experience", r"how many (total )?years of (professional|work|full-time|relevant work|total) ?(work )?experience( do you have)?\??$"),
    ("how_heard", r"how did you (hear|learn|find out) about"),
    ("current_employer", r"(who is|what is) your current (employer|company)"),
    ("current_title", r"what is your current (job )?(title|role)"),
    ("notice_period", r"notice period|when (can|could|are) you (start|available)|earliest (possible )?start"),
    ("linkedin_url", r"link(ed)? ?in (profile|url)"),
    ("city_state", r"where (are you|do you).*(located|based|live|reside)"),
]  # fmt: skip

_HINTS: list[tuple[str, str]] = [
    ("first_name", r"(^|[_\W-])(given-name|first_?name|firstname)([_\W]|$)"),
    ("last_name", r"(^|[_\W-])(family-name|last_?name|lastname)([_\W]|$)"),
    ("email", r"(^|[_\W-])email([_\W]|$)"),
    ("phone", r"(^|[_\W-])(tel|phone|phonenumber)([_\W]|$)"),
    ("linkedin_url", r"linkedin"),
    ("postal_code", r"postal-?_?code"),
]


def display_label(label: str) -> str:
    """The question as the user should read it: no required-field markers."""
    text = re.sub(r"\((required|optional)\)|[*✱]|\brequired\b$", " ", label, flags=re.I)
    return re.sub(r"\s+([?:])", r"\1", re.sub(r"\s+", " ", text)).strip().rstrip(": ")


def clean_label(label: str) -> str:
    """The same text for matching, without end punctuation."""
    return display_label(label).strip(" :?")


def map_to_fact(label: str, hint: str = "") -> str:
    """Deterministic mapping. '' when nothing matches with confidence."""
    text = clean_label(label).lower()
    if len(text.split()) <= 7:
        for key, pattern in _LABEL_RULES:
            if re.fullmatch(pattern, text):
                return key
    for key, pattern in _QUESTION_RULES:
        if re.search(pattern, text):
            return key
    if len(text.split()) <= 3:
        for key, pattern in _HINTS:
            if re.search(pattern, hint, re.I):
                return key
    return ""


# --- choosing among options ------------------------------------------------------

_STATES = dict(
    x.split(":") for x in
    "al:alabama,ak:alaska,az:arizona,ar:arkansas,ca:california,co:colorado,ct:connecticut,de:delaware,dc:district of columbia,fl:florida,ga:georgia,hi:hawaii,id:idaho,il:illinois,in:indiana,ia:iowa,ks:kansas,ky:kentucky,la:louisiana,me:maine,md:maryland,ma:massachusetts,mi:michigan,mn:minnesota,ms:mississippi,mo:missouri,mt:montana,ne:nebraska,nv:nevada,nh:new hampshire,nj:new jersey,nm:new mexico,ny:new york,nc:north carolina,nd:north dakota,oh:ohio,ok:oklahoma,or:oregon,pa:pennsylvania,ri:rhode island,sc:south carolina,sd:south dakota,tn:tennessee,tx:texas,ut:utah,vt:vermont,va:virginia,wa:washington,wv:west virginia,wi:wisconsin,wy:wyoming".split(",")
)  # fmt: skip
_ALIASES = [
    {"united states", "united states of america", "usa", "us", "u s", "u s a", "us 1", "united states 1"},
    {"united kingdom", "uk", "great britain"},
    {
        "bachelor of science",
        "bs",
        "b s",
        "bsc",
        "bachelors",
        "bachelor s",
        "bachelor s degree",
        "bachelors degree",
        "bachelor of arts",
        "ba",
        "b a",
        "bachelor of business administration",
        "bba",
    },
    {"master of business administration", "mba", "m b a", "master of business administration m b a"},
    {
        "master of science",
        "ms",
        "m s",
        "msc",
        "masters",
        "master s",
        "master s degree",
        "masters degree",
        "master of arts",
        "ma",
    },
    {"company website", "corporate website", "careers website", "career site", "careers page", "company career page"},
]
_MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]


def _n(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s.lower())).strip()


def match_option(value: str, options: list[str]) -> str | None:
    """The option that means ``value``, or None. Ambiguity is None, never a guess."""
    v = _n(value)
    norm = [(o, _n(o)) for o in options]
    if exact := [o for o, n in norm if n == v]:
        return exact[0]
    if v in ("yes", "no"):
        # "Yes, I am authorized..." is fine only if exactly one option starts that way.
        hits = [o for o, n in norm if n.split(" ")[:1] == [v]]
        return hits[0] if len(hits) == 1 else None
    names = {v}
    if v in _STATES:
        names.add(_STATES[v])
    names |= {k for k, full in _STATES.items() if full == v}
    for group in _ALIASES:
        if v in group:
            names |= group
    if v.isdigit() and len(v) <= 2 and 1 <= int(v) <= 12 and any(n[:3] in {m[:3] for m in _MONTHS} for _, n in norm):
        m = _MONTHS[int(v) - 1]
        names |= {m, m[:3]}
    elif v.isdigit():
        names.add(str(int(v)))
    hits = [o for o, n in norm if n in names or (n.isdigit() and str(int(n)) in names)]
    if len(hits) == 1:
        return hits[0]
    if not hits and v.replace(" ", "").isdigit() and (r := _in_range(v, options)):
        return r
    return None


def _in_range(v: str, options: list[str]) -> str | None:
    """Bands such as "3-5 years" or "10+". Overlapping bands are ambiguous."""
    x, hits = int(v.replace(" ", "")), []
    for o in options:
        nums = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", o)]
        if (
            len(nums) == 2
            and nums[0] <= x <= nums[1]
            or len(nums) == 1
            and re.search(r"\+|or more|over|more than", o, re.I)
            and x >= nums[0]
        ):
            hits.append(o)
    return hits[0] if len(hits) == 1 else None


# --- remembered answers ------------------------------------------------------------

_SYN = {
    "salary": "compensation", "pay": "compensation", "remuneration": "compensation", "wage": "compensation",
    "expected": "expectation", "expectations": "expectation", "desired": "expectation", "requirements": "expectation", "requirement": "expectation",
    "firm": "company", "organization": "company", "organisation": "company", "employer": "company", "us": "company",
    "position": "role", "job": "role", "opportunity": "role", "opening": "role",
    "interested": "interest", "interests": "interest", "attracted": "interest", "attracts": "interest", "excited": "interest", "excites": "interest", "drawn": "interest", "want": "interest", "motivates": "interest",
    "pa": "authorization", "authorizations": "authorization", "um": "utilization", "reviews": "review", "reviewing": "review",
    "vaccines": "vaccine", "vaccination": "vaccine", "vaccinations": "vaccine", "immunization": "vaccine", "immunizations": "vaccine",
    "msl": "liaison", "liaisons": "liaison", "therapeutic": "therapy", "therapies": "therapy",
    "describe": "", "tell": "", "explain": "", "outline": "", "detail": "", "please": "", "provide": "", "share": "", "briefly": "", "summarize": "", "give": "", "overview": "",
    "background": "experience", "relocating": "relocate", "moving": "relocate", "relocation": "relocate", "move": "relocate",
    "open": "willing", "able": "willing", "prepared": "willing",
}  # fmt: skip
_QSTOP = set(
    "a an the is are do does did you your to of in for with at on and or be have has what which this that we our me i my any will would can could about there it as by from".split()
)
_NEG = re.compile(r"\b(not|without|never|no|unable|cannot|can't|don't|non)\b", re.I)
MATCH_AUTO, MATCH_MAYBE = 0.72, 0.25


def tokens(q: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9&]+", q.lower()):
        w = _SYN.get(w, w)
        if w and w not in _QSTOP:
            out.append(w)
    return out


_INTENTS = [
    ("why_company", r"\bwhy\b.*(company|firm|us\b|here|organi[sz]ation|join)|(interest|attract|excite|draw|motivat)\w*.*\b(company|firm|organi[sz]ation|join|us)\b"),
    ("why_role", r"\bwhy\b.*(role|position|job|opportunity)|(interest|attract|excite|draw|motivat)\w*.*\b(role|position|job|opportunity)\b"),
    ("authorization_experience", r"(prior[- ]?auth\w*|utili[sz]ation (management|review)).*(experience|background|worked)|(experience|background|worked).*(prior[- ]?auth|utili[sz]ation (management|review))"),
    ("vaccine_experience", r"(vaccin|immuni[sz])\w*.*(experience|background|worked)|(experience|background|worked).*(vaccin|immuni[sz])"),
]  # fmt: skip
COMPANY_SPECIFIC = {"why_company", "why_role"}


def intent_of(q: str) -> str:
    fact = map_to_fact(q)
    return fact or next((n for n, p in _INTENTS if re.search(p, q.lower())), "")


def similarity(a: str, b: str) -> float:
    """0..1. Zero whenever a difference would change the answer."""
    if bool(_NEG.search(a)) != bool(_NEG.search(b)) or set(re.findall(r"\d+", a)) != set(re.findall(r"\d+", b)):
        return 0.0
    place = lambda s: set(re.findall(_OTHER_PLACE, s.lower()))  # noqa: E731
    if place(a) != place(b):
        return 0.0
    ia, ib = intent_of(a), intent_of(b)
    if ia and ib:
        return 1.0 if ia == ib else 0.0
    ta, tb = Counter(tokens(a)), Counter(tokens(b))
    if not ta or not tb:
        return 0.0
    dot = sum(ta[k] * tb[k] for k in ta)
    return dot / math.sqrt(sum(v * v for v in ta.values()) * sum(v * v for v in tb.values()))


def recall(db: Session, question: str, company: str) -> tuple[AnswerMemory | None, float]:
    best, best_s = None, 0.0
    for m in db.scalars(select(AnswerMemory)):
        if m.company and m.company.lower() != company.lower():
            continue
        s = 1.0 if m.normalized == _n(question) else similarity(question, m.question)
        # Prefer the employer-specific answer on a tie.
        if s > best_s or (s == best_s and s and m.company and best and not best.company):
            best, best_s = m, s
    return best, best_s


def remember(db: Session, question: str, answer: str, company: str = "") -> AnswerMemory:
    intent = intent_of(question)
    scoped = company if intent in COMPANY_SPECIFIC or (company and _n(company) in _n(question)) else ""
    key = _n(question) + (f" @{_n(scoped)}" if scoped else "")
    m = db.scalar(select(AnswerMemory).where(AnswerMemory.normalized == key)) or AnswerMemory(
        question=question, normalized=key
    )
    m.answer, m.intent, m.company, m.sensitivity = answer, intent, scoped, sensitivity_of(question)
    db.add(m)
    db.flush()
    return m


# --- resolution ----------------------------------------------------------------------


@dataclass
class Question:
    label: str
    type: str = "text"  # text|textarea|select|radio|checkbox|checkboxes|combobox|file|date|number
    required: bool = False
    options: list[str] = field(default_factory=list)
    hint: str = ""
    fact: str = ""  # preset when the adapter already knows
    max_length: int | None = None


@dataclass
class Resolution:
    value: str = ""
    source: str = "none"
    status: str = "needs_review"  # auto | needs_review | skipped
    sensitivity: str = ""
    reason: str = ""


def resolve(db: Session, q: Question, p: CandidateProfile, job: Job | None, resume: Resume | None = None) -> Resolution:
    label = clean_label(q.label)
    company = job.company if job else ""
    fact = q.fact or map_to_fact(label, q.hint)
    # Plain identity fields cannot be sensitive; anything else is screened first.
    sens = "" if q.fact or (fact and len(label.split()) <= 4) else sensitivity_of(label)
    if fact in ("authorized_us", "requires_sponsorship", "authorized_no_sponsorship") and sens not in ALWAYS_REVIEW:
        sens = ""

    if sens == "demographic" and not q.required:
        return Resolution(status="skipped", sensitivity=sens, reason="Optional demographic question left blank")
    if q.type == "checkbox" and not fact:
        sens = sens or "legal_declaration"
        if not q.required:
            return Resolution(status="skipped", sensitivity=sens, reason="Optional checkbox left unticked")

    if sens in ALWAYS_REVIEW:
        m, s = recall(db, label, company)
        value = fit(m.answer, q) if m and s >= MATCH_AUTO else None
        return Resolution(
            value or "", "memory" if value else "none", "needs_review", sens,
            f"{sens.replace('_', ' ').capitalize()}: needs your confirmation every time",
        )  # fmt: skip

    if fact:
        r = from_fact(q, label, fact, p)
        if r:
            return r

    m, s = recall(db, label, company)
    if m and s >= MATCH_AUTO and (value := fit(m.answer, q)):
        m.times_used += 1
        ok = sens != "unverified_qualification" or m.normalized == _n(label)
        return Resolution(
            value, "memory", "auto" if ok else "needs_review", sens, f"You approved this answer for: {m.question}"
        )

    if not q.required and q.type not in ("textarea",):
        return Resolution(status="skipped", sensitivity=sens, reason="Optional and not covered by your profile")

    cfg = get_settings(db).ai
    ai = get_ai(db) if cfg.draft_answers else None
    if ai:
        near = [
            (x.id, x.question)
            for x in db.scalars(select(AnswerMemory))
            if (not x.company or x.company.lower() == company.lower()) and similarity(label, x.question) >= MATCH_MAYBE
        ]
        db.commit()
        try:
            if near and (mid := ai.match_question(label, near)):
                m = db.get(AnswerMemory, mid)
                if m and (value := fit(m.answer, q)):
                    return Resolution(
                        value,
                        "memory",
                        "needs_review",
                        sens,
                        f"Looks like a question you answered before: {m.question}",
                    )
            if q.type in ("text", "textarea") and sens != "unverified_qualification":
                d = ai.draft_answer(
                    label, job_for_ai(job) if job else {}, p, resume.text if resume else "", q.max_length
                )
                if d.answerable and d.answer.strip():
                    text = d.answer.strip()
                    bad = unsupported_claims(text, sources_text(p, resume, job))
                    why = "AI draft from your profile and resume"
                    if bad:
                        why += f". Check these, they are not in your profile: {', '.join(bad[:6])}"
                    return Resolution(text, "ai", "needs_review", sens, why)
        except AIError as e:
            return _unanswered(q, sens, f"No saved answer, and AI drafting failed: {e}")
    return _unanswered(q, sens, "Your profile and saved answers do not cover this")


def _unanswered(q: Question, sens: str, reason: str) -> Resolution:
    return Resolution(status="needs_review" if q.required else "skipped", sensitivity=sens, reason=reason)


def from_fact(q: Question, label: str, fact: str, p: CandidateProfile) -> Resolution | None:
    value = p.fact(fact)
    name = fact.split(".")[-1].replace("_", " ")
    if value is None:
        # Salary or start date may still be in memory as a saved answer.
        if fact in ("compensation", "notice_period", "website_url", "middle_name"):
            return None
        return Resolution(
            status="needs_review" if q.required else "skipped", reason=f"Your profile does not say: {name}"
        )
    fitted = fit(value, q)
    if fitted is None:
        return Resolution(
            status="needs_review" if q.required else "skipped",
            reason=f"No option clearly matches your {name} ({value})",
        )
    if fact in ("authorized_us", "authorized_no_sponsorship", "requires_sponsorship"):
        low = label.lower()
        if re.search(_OTHER_PLACE, low):
            return Resolution(status="needs_review", reason="Asks about work authorization outside the US")
        if fact != "requires_sponsorship" and not re.search(_US, low):
            return Resolution(
                fitted,
                "profile",
                "needs_review",
                reason="Does not name the country; your answer is for the United States",
            )
        if re.search(r"\bnot (require|need)", low):
            return Resolution(status="needs_review", reason="Negatively worded; please answer it yourself")
    return Resolution(fitted, "profile", "auto", reason=f"From your profile: {name}")


def fit(value: str, q: Question) -> str | None:
    if q.options and q.type in ("select", "radio", "combobox", "checkboxes"):
        return match_option(value, q.options)
    if q.type == "checkbox":
        return value if _n(value) in ("yes", "no") else None
    if q.type == "number":
        digits = re.sub(r"[^\d.]", "", value)
        return digits or None
    if q.max_length and len(value) > q.max_length:
        return None
    return value
