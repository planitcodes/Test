"""The candidate profile: the only source of facts about the candidate.

``None`` means "the user has not said". Nothing downstream may turn that into an
answer; it becomes a question for the user.
"""

from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from .settings_store import get_value, put_value


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Address(_M):
    line1: str = ""
    line2: str = ""
    city: str = ""
    state: str = ""
    postal_code: str = ""
    country: str = "United States"


YM = Field("", pattern=r"^(\d{4}-(0[1-9]|1[0-2]))?$", description="YYYY-MM")


class Education(_M):
    school: str = Field(min_length=1)
    degree: str = ""
    field: str = ""
    gpa: str = ""
    start: str = YM
    end: str = YM
    honors: str = ""


class Employment(_M):
    employer: str = Field(min_length=1)
    title: str = Field(min_length=1)
    location: str = ""
    start: str = YM
    end: str = YM
    current: bool = False
    description: str = ""


class Compensation(_M):
    minimum: int | None = Field(None, ge=0)
    target: int | None = Field(None, ge=0)
    less_if_remote: bool = False
    currency: str = "USD"
    statement: str = ""


class CandidateProfile(_M):
    first_name: str = ""
    middle_name: str = ""
    last_name: str = ""
    preferred_name: str = ""
    email: str = ""
    phone: str = ""
    address: Address = Field(default_factory=Address)
    linkedin_url: str = ""
    website_url: str = ""
    education: list[Education] = []
    employment: list[Employment] = []
    years_experience: float | None = Field(None, ge=0, le=70)
    authorized_us: bool | None = None
    requires_sponsorship: bool | None = None
    willing_to_relocate: bool | None = None
    preferred_locations: list[str] = []
    compensation: Compensation = Field(default_factory=Compensation)
    career_objectives: str = ""
    target_seniorities: list[str] = []
    target_industries: list[str] = []
    skills: list[str] = []
    licenses: list[str] = []
    # Statements the user vouches for, e.g. programs led or results achieved. AI drafting may use
    # these and the resume text, and nothing else.
    verified_facts: list[str] = []
    notice_period: str = ""
    how_heard: str = "Company website"

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.first_name, self.middle_name, self.last_name) if p)

    @property
    def current_job(self) -> Employment | None:
        return next((e for e in self.employment if e.current), None)

    def missing(self) -> list[str]:
        checks = {
            "First name": self.first_name,
            "Last name": self.last_name,
            "Email": self.email,
            "Phone": self.phone,
            "City": self.address.city,
            "Employment history": self.employment,
            "Education": self.education,
            "Years of experience": self.years_experience is not None,
            "US work authorization": self.authorized_us is not None,
            "Sponsorship requirement": self.requires_sponsorship is not None,
        }
        return [k for k, v in checks.items() if not v]

    def fact(self, key: str) -> str | None:
        """Resolve a form key such as ``employment.0.start_year``. None = unknown."""
        parts = key.split(".")
        if parts[0] in ("employment", "education") and len(parts) == 3:
            items: list[Any] = getattr(self, parts[0])
            i = int(parts[1])
            if i >= len(items):
                return None
            return _item_fact(items[i], parts[2])
        a, c, job, edu = (
            self.address,
            self.compensation,
            self.current_job,
            self.education[0] if self.education else None,
        )
        table: dict[str, Any] = {
            "first_name": self.first_name,
            "middle_name": self.middle_name,
            "last_name": self.last_name,
            "full_name": self.full_name,
            "preferred_name": self.preferred_name or self.first_name,
            "email": self.email,
            "phone": self.phone,
            "address_line1": a.line1,
            "address_line2": a.line2,
            "city": a.city,
            "state": a.state,
            "postal_code": a.postal_code,
            "country": a.country,
            "city_state": ", ".join(p for p in (a.city, a.state) if p),
            "linkedin_url": self.linkedin_url,
            "website_url": self.website_url,
            "current_employer": job.employer if job else "",
            "current_title": job.title if job else "",
            "years_experience": self.years_experience,
            "authorized_us": self.authorized_us,
            "requires_sponsorship": self.requires_sponsorship,
            "authorized_no_sponsorship": self._authorized_without_sponsorship(),
            "willing_to_relocate": self.willing_to_relocate,
            "preferred_locations": ", ".join(self.preferred_locations),
            "compensation": c.statement or (str(c.target) if c.target else ""),
            "notice_period": self.notice_period,
            "how_heard": self.how_heard,
            "school": edu.school if edu else "",
            "degree": edu.degree if edu else "",
            "field_of_study": edu.field if edu else "",
            "gpa": edu.gpa if edu else "",
            "graduation_year": edu.end[:4] if edu else "",
        }
        return _text(table.get(key))

    def _authorized_without_sponsorship(self) -> bool | None:
        if self.authorized_us is False or self.requires_sponsorship is True:
            return False
        if self.authorized_us and self.requires_sponsorship is False:
            return True
        return None


def _text(v: Any) -> str | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return "Yes" if v else "No"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _item_fact(item: Education | Employment, key: str) -> str | None:
    for side in ("start", "end"):
        raw = getattr(item, side)
        if key == f"{side}_year":
            return raw[:4] or None
        if key == f"{side}_month":
            return raw[5:7] or None
        if key == f"{side}_date":
            return f"{raw[5:7]}/{raw[:4]}" if raw else None
    return _text(getattr(item, key, None))


FACT_KEYS = [
    "first_name", "middle_name", "last_name", "full_name", "preferred_name", "email", "phone",
    "address_line1", "address_line2", "city", "state", "postal_code", "country", "city_state",
    "linkedin_url", "website_url", "current_employer", "current_title", "years_experience",
    "authorized_us", "requires_sponsorship", "authorized_no_sponsorship", "willing_to_relocate",
    "preferred_locations", "compensation", "notice_period", "how_heard", "school", "degree",
    "field_of_study", "gpa", "graduation_year",
]  # fmt: skip


def get_profile(db: Session) -> CandidateProfile:
    raw = get_value(db, "profile")
    return CandidateProfile.model_validate(raw) if raw else CandidateProfile()


def save_profile(db: Session, p: CandidateProfile) -> None:
    put_value(db, "profile", p.model_dump(mode="json"))


def computed_years(p: CandidateProfile, today: date | None = None) -> float | None:
    """Non-overlapping years from dated roles; shown as a hint, never used as an answer."""
    today = today or date.today()
    spans = []
    for e in p.employment:
        if not e.start or not (e.end or e.current):
            continue
        start = int(e.start[:4]) * 12 + int(e.start[5:])
        end = today.year * 12 + today.month if e.current else int(e.end[:4]) * 12 + int(e.end[5:])
        if end > start:
            spans.append((start, end))
    total, cursor = 0, 0
    for s, t in sorted(spans):
        total += max(0, t - max(s, cursor))
        cursor = max(cursor, t)
    return round(total / 12, 1) if spans else None
