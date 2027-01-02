"""Score a job 0-100 against the profile and explain it.

A local scorer always runs. When AI screening is on, the model rescores each
dimension, but the weighting, caps and thresholds stay in code.
"""

import logging
import re

from sqlalchemy.orm import Session

from .ai import AIError, get_ai
from .discovery.service import location_matches
from .logs import log
from .models import AppStatus, Job, utcnow
from .profile import CandidateProfile, get_profile
from .settings_store import SENIORITIES, AppSettings, get_settings

WEIGHTS = {
    "experience": 25,
    "seniority": 20,
    "industry": 10,
    "location": 10,
    "qualifications": 10,
    "objectives": 15,
    "skills": 10,
}
NEUTRAL = 60

_NO_SPONSOR = re.compile(
    r"(not|unable to|cannot|can't|won't|no)\s[^.]{0,40}\bsponsor|without (the need for )?(visa |employer )?sponsorship",
    re.I,
)
# Words in the candidate's history that count as experience for a category.
_RELATED = {
    "Utilization management": {"prior auth", "utilization", "formulary", "appeal", "managed care", "coverage determination", "pbm", "pharmacy benefit"},
    "Medical science liaison": {"medical science liaison", "msl", "medical affairs", "key opinion", "clinical trial", "residency", "fellowship", "medical information", "clinical pharmac"},
    "Reimbursement": {"reimbursement", "prior auth", "billing", "benefit verification", "benefits investigation", "payer", "buy-and-bill", "appeal"},
    "Patient access": {"patient access", "patient assistance", "patient support", "prior auth", "reimbursement", "hub", "specialty pharmac", "copay"},
    "Vaccines": {"vaccin", "immuniz", "immunis"},
    "Managed care pharmacy": {"managed care", "formulary", "pbm", "pharmacy benefit", "clinical pharmac", "medication therapy", "part d", "utilization"},
    "Market access": {"market access", "payer", "formulary", "managed care", "heor", "health economics", "account manage"},
    "Medical affairs": {"medical affairs", "medical information", "drug information", "publication", "fellowship", "residency", "clinical research", "pharmacovigilance"},
}  # fmt: skip

_PHARMACIST = re.compile(r"pharmacist|pharm\.?\s?d\b|doctor of pharmacy|doctorate in pharmacy", re.I)
_TERMINAL = re.compile(r"(advanced|terminal|doctoral|doctorate)[\w ,/()-]{0,30}degree|\bdoctorate\b|\bph\.?d\b", re.I)
_OTHER_LICENSE = re.compile(
    r"(active|current|valid|unrestricted|licensed)[^.\n]{0,40}\b(rn|registered nurse|nurse practitioner|physician|medical) ?(license)?"
    r"|\b(rn|nursing|medical) license|\bb\.?s\.?n\b|licensed (physician|registered nurse)",
    re.I,
)


def _qualifications(p: CandidateProfile, text: str) -> tuple[int, str]:
    mine = " ".join([*p.licenses, *(f"{e.degree} {e.field}" for e in p.education)])
    pharmacist = bool(_PHARMACIST.search(mine))
    if _PHARMACIST.search(text):
        return (
            (100, "Asks for a pharmacist, and you are one") if pharmacist else (25, "Asks for a pharmacist or PharmD")
        )
    if _OTHER_LICENSE.search(text):
        return 10, "Asks for another profession's license and does not mention pharmacists"
    if _TERMINAL.search(text):
        return (
            (90, "Asks for an advanced degree; a PharmD normally counts")
            if pharmacist
            else (40, "Asks for an advanced degree")
        )
    if re.search(r"bachelor|undergraduate degree|\bb\.?[as]\.?\b|master|\bmba\b", text):
        return (
            (90, "A degree is required and your profile lists one")
            if p.education
            else (40, "A degree is required; your profile lists none")
        )
    return NEUTRAL, "No formal requirement found"


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z&+#-]{2,}", s.lower()) if w not in _STOP}


_STOP = set(
    "the and for with our you your are will this that have from who has not but all can any was been their they its into per via such other than more about able work working role team".split()
)


def local_screen(p: CandidateProfile, job: Job) -> dict:
    """Returns {dimension: {score, reason}} plus concerns."""
    text = f"{job.title}\n{job.department}\n{job.description}".lower()
    history = (
        " ".join(f"{e.title} {e.employer} {e.description}" for e in p.employment).lower()
        + " "
        + " ".join(p.verified_facts).lower()
    )
    d: dict[str, tuple[int, str]] = {}
    concerns: list[str] = []

    found = (re.search(rf"\b{re.escape(k)}\w*", history) for k in _RELATED.get(job.category, ()))
    related = [m.group(0) for m in found if m]
    years_ok = None
    if job.min_years is None or p.years_experience is None:
        base, why = NEUTRAL, "The posting or profile gives no years of experience"
    else:
        gap = p.years_experience - job.min_years
        years_ok = gap >= 0
        base = 90 if 0 <= gap <= 4 else 70 if gap > 4 else max(20, 75 + int(gap * 20))
        why = f"Asks for {job.min_years:g}+ years; you have {p.years_experience:g}"
        if not years_ok:
            concerns.append(why)
    if p.employment:
        base = min(100, base + 10) if related else max(0, base - 20)
        why += (
            f"; your history mentions {', '.join(sorted(related)[:3])}"
            if related
            else "; your history does not mention this field"
        )
    d["experience"] = (base, why)

    if not job.seniority or not p.target_seniorities:
        d["seniority"] = (
            NEUTRAL,
            "No target seniority set" if job.seniority else "Seniority is not clear from the title",
        )
    else:
        here = SENIORITIES.index(job.seniority)
        gap = (
            min(abs(here - SENIORITIES.index(s)) for s in p.target_seniorities if s in SENIORITIES)
            if any(s in SENIORITIES for s in p.target_seniorities)
            else 1
        )
        d["seniority"] = (
            {0: 100, 1: 65, 2: 30}.get(gap, 5),
            f"{job.seniority} role; you target {', '.join(p.target_seniorities)}",
        )

    targets = [t for t in p.target_industries if t.lower() in text or t.lower() in job.industry.lower()]
    d["industry"] = (
        (NEUTRAL, "No target industries set") if not p.target_industries
        else (95, f"Mentions {', '.join(targets)}") if targets
        else (45, "None of your target industries are mentioned")
    )  # fmt: skip

    if not p.preferred_locations:
        d["location"] = (NEUTRAL, "No preferred locations set")
    elif job.remote or location_matches(p.preferred_locations, job.location):
        d["location"] = (100, "Remote" if job.remote else f"{job.location} is a preferred location")
    else:
        ok = p.willing_to_relocate is True
        d["location"] = (
            55 if ok else 15,
            f"{job.location or 'Location unknown'} is not a preferred location"
            + (", but you would relocate" if ok else ""),
        )
        if not ok:
            concerns.append(f"Located in {job.location or 'an unknown place'}")

    d["qualifications"] = _qualifications(p, text)
    if d["qualifications"][0] < 40:
        concerns.append(d["qualifications"][1])

    goal = p.career_objectives.lower()
    if not goal:
        d["objectives"] = (NEUTRAL, "No career objectives set")
    else:
        direct = bool(job.category) and job.category.lower() in goal
        overlap = len(_words(goal) & _words(f"{job.title} {job.category} {job.department}"))
        d["objectives"] = (
            (100, f"{job.category} is in your objectives")
            if direct
            else (
                min(85, 40 + overlap * 15),
                "Partial overlap with your objectives" if overlap else "Not mentioned in your objectives",
            )
        )

    if not p.skills:
        d["skills"] = (NEUTRAL, "No skills set")
    else:
        hit = [s for s in p.skills if re.search(rf"(?<!\w){re.escape(s.lower())}(?!\w)", text)]
        d["skills"] = (
            min(100, 45 + 18 * len(hit)),
            f"Matches {', '.join(hit[:5])}" if hit else "None of your listed skills appear in the posting",
        )

    return {
        "dimensions": {k: {"score": v[0], "reason": v[1]} for k, v in d.items()},
        "concerns": concerns,
        "summary": "",
    }


def total(detail: dict) -> int:
    dims = detail["dimensions"]
    return round(sum(WEIGHTS[k] * max(0, min(100, dims[k]["score"])) for k in WEIGHTS) / sum(WEIGHTS.values()))


def decide(score: int, s: AppSettings) -> str:
    return "eligible" if score >= s.thresholds.eligible else "review" if score >= s.thresholds.review else "skip"


def job_for_ai(job: Job) -> dict:
    return {
        "company": job.company,
        "title": job.title,
        "location": job.location,
        "department": job.department,
        "description": job.description,
    }


def score_job(db: Session, job: Job) -> None:
    settings, profile = get_settings(db), get_profile(db)
    detail, engine = local_screen(profile, job), "local"
    ai = get_ai(db) if settings.ai.screen_jobs else None
    if ai and total(detail) >= settings.ai.screen_min_local_score:
        db.commit()  # release the write lock before a slow call
        try:
            out = ai.screen(profile, job_for_ai(job))
            detail = {
                "dimensions": {k: getattr(out, k).model_dump() for k in WEIGHTS},
                "concerns": out.concerns,
                "summary": out.summary,
            }
            engine = ai.model
        except AIError as e:
            log(__name__, logging.WARNING, "AI screening failed; kept the local score", job=job.id, error=str(e))
            detail["concerns"].append(f"AI screening unavailable: {e}")
    score = total(detail)
    if profile.requires_sponsorship and _NO_SPONSOR.search(job.description):
        detail["concerns"].insert(0, "The posting says it does not sponsor work visas, and you require sponsorship")
        score = min(score, 50)
    job.score, job.score_detail, job.score_engine, job.scored_at = score, detail, engine, utcnow()
    apply_decision(job, settings)


def apply_decision(job: Job, settings: AppSettings) -> None:
    job.decision = decide(job.score or 0, settings)
    a = job.application
    if a and a.status in (AppStatus.DISCOVERED, AppStatus.SHORTLISTED):
        a.status = AppStatus.SHORTLISTED if job.decision == "eligible" else AppStatus.DISCOVERED
