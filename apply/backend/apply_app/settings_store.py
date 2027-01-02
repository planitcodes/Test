"""User-editable settings, validated on every read and write."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from .models import Setting

CATEGORIES = [
    "Utilization management",
    "Medical science liaison",
    "Reimbursement",
    "Patient access",
    "Vaccines",
    "Managed care pharmacy",
    "Market access",
    "Medical affairs",
]
# Lowest to highest; scoring compares positions in this list.
SENIORITIES = [
    "Trainee",
    "Specialist",
    "Pharmacist or liaison",
    "Senior",
    "Manager",
    "Associate Director",
    "Director",
    "Vice President",
]
# The same work is advertised separately for other professions.
OTHER_PROFESSIONS = [
    "Nurse", "Nursing", "Behavioral Health", "RN", "LPN", "LVN", "NP", "Physician", "Medical Director", "MD", "Technician", "Dietitian",
    "Social Worker", "Therapist", "Dentist", "Dental",
]  # fmt: skip
Category = Literal[tuple(CATEGORIES)]  # type: ignore[valid-type]
Seniority = Literal[tuple(SENIORITIES)]  # type: ignore[valid-type]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Filters(_Strict):
    """Applied at discovery. Empty lists mean no restriction."""

    categories: list[Category] = Field(default_factory=lambda: list(CATEGORIES))
    locations: list[str] = []
    include_remote: bool = True
    us_only: bool = True
    seniorities: list[Seniority] = []
    industries: list[str] = []
    min_compensation: int | None = Field(None, ge=0)
    max_required_years: float | None = Field(None, ge=0)
    # Employers' own boards list what is open; some stay up for months.
    posted_within_days: int | None = Field(365, ge=1)
    keywords: list[str] = []
    excluded_keywords: list[str] = []
    # Checked against the title only, and ignored when it also says pharmacist or PharmD.
    excluded_titles: list[str] = Field(default_factory=lambda: list(OTHER_PROFESSIONS))


class Thresholds(_Strict):
    eligible: int = Field(85, ge=0, le=100)
    review: int = Field(70, ge=0, le=100)

    @model_validator(mode="after")
    def _ordered(self):
        if self.review > self.eligible:
            raise ValueError("the review threshold cannot be above the eligible threshold")
        return self


class Limits(_Strict):
    daily_applications: int = Field(15, ge=0, le=200)
    daily_submissions: int = Field(10, ge=0, le=200)
    browser_concurrency: int = Field(1, ge=1, le=4)
    seconds_between_applications: int = Field(60, ge=0, le=3600)
    seconds_between_requests: float = Field(1.0, ge=0, le=60)


class AISettings(_Strict):
    enabled: bool = True
    model: str = Field("claude-opus-5-6", min_length=3, max_length=100)
    effort: Literal["low", "medium", "high"] = "medium"
    screen_jobs: bool = True
    # Jobs the local scorer puts below this never cost an API call.
    screen_min_local_score: int = Field(40, ge=0, le=100)
    draft_answers: bool = True
    interpret_forms: bool = True
    cover_letters: bool = False


class Approval(_Strict):
    auto_submit_categories: list[Category] = []
    # Portals that need a login park as "Account required" until this is on
    # or the user authorizes that one employer.
    allow_account_creation: bool = False
    account_username: str = ""  # empty = profile email


class BrowserSettings(_Strict):
    manual_hold_minutes: int = Field(20, ge=0, le=240)
    screenshot_retention_days: int = Field(90, ge=1)


class Notifications(_Strict):
    webhook_kind: Literal["none", "ntfy", "synology_chat", "json"] = "none"
    notify_info: bool = True
    notify_action: bool = True
    notify_error: bool = True


class Security(_Strict):
    backup_retention: int = Field(14, ge=1, le=365)


class AppSettings(_Strict):
    mode: Literal["discovery", "assisted", "automatic"] = "assisted"
    filters: Filters = Field(default_factory=Filters)
    thresholds: Thresholds = Field(default_factory=Thresholds)
    limits: Limits = Field(default_factory=Limits)
    ai: AISettings = Field(default_factory=AISettings)
    approval: Approval = Field(default_factory=Approval)
    browser: BrowserSettings = Field(default_factory=BrowserSettings)
    notifications: Notifications = Field(default_factory=Notifications)
    security: Security = Field(default_factory=Security)


def get_settings(db: Session) -> AppSettings:
    row = db.get(Setting, "app")
    return AppSettings.model_validate(row.value) if row else AppSettings()


def save_settings(db: Session, value: AppSettings) -> None:
    put_value(db, "app", value.model_dump(mode="json"))


def get_value(db: Session, key: str) -> dict | None:
    row = db.get(Setting, key)
    return row.value if row else None


def put_value(db: Session, key: str, value: dict) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value
    db.flush()
