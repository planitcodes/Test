"""Fetch a company's postings, filter, deduplicate and store."""

import logging
import re
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..logs import log
from ..models import Application, Company, DiscoveryRun, Job, utcnow
from ..net import Fetcher
from ..queue import PermanentError, RetryLater
from ..settings_store import Filters, get_settings
from .classify import (
    canonical_url,
    categorize,
    compensation,
    fingerprint,
    is_dispensing,
    min_years,
    other_profession,
    outside_us,
    seniority_of,
)
from .connectors import CONNECTORS, Board, Posting

CLOSE_AFTER = timedelta(days=3)


def _has(words: list[str], text: str) -> bool:
    return any(re.search(rf"(?<!\w){re.escape(w.strip())}(?!\w)", text, re.I) for w in words if w.strip())


def location_matches(wanted: list[str], location: str) -> bool:
    return not wanted or _has([w.split(",")[0] for w in wanted], location)


def reject_early(p: Posting, f: Filters, industry: str) -> str:
    """Checks that need no description."""
    if f.posted_within_days and p.posted_at and p.posted_at < utcnow() - timedelta(days=f.posted_within_days):
        return "too old"
    if _has(f.excluded_keywords, p.title):
        return "excluded keyword"
    if other_profession(p.title, f.excluded_titles):
        return "other profession"
    if f.us_only and outside_us(p.location, p.country):
        return "outside the US"
    unknown = re.fullmatch(r"\d+ Locations", p.location)  # the detail page lists them
    if not (unknown or location_matches(f.locations, p.location) or (f.include_remote and p.remote)):
        return "location"
    sen = seniority_of(p.title)
    if f.seniorities and sen and sen not in f.seniorities:
        return "seniority"
    if f.industries and industry and not _has(f.industries, industry):
        return "industry"
    return ""


def reject_late(p: Posting, f: Filters, category: str, years: float | None) -> str:
    text = f"{p.title}\n{p.department}\n{p.description}"
    if f.keywords and not _has(f.keywords, text):
        return "keywords"
    if _has(f.excluded_keywords, text):
        return "excluded keyword"
    if category not in f.categories:
        return "category"
    if f.min_compensation and p.comp_max and p.comp_max < f.min_compensation:
        return "compensation"
    if f.max_required_years is not None and years is not None and years > f.max_required_years:
        return "experience"
    return ""


def worth_describing(p: Posting, category: str = "") -> bool:
    """Skip a detail request for titles that could never land in a target category."""
    if categorize(p.title, p.department, default=category):
        return True
    return bool(re.search(r"pharmacist|pharm\.?d\b", p.title, re.I)) and not is_dispensing(p.title)


def find_duplicate(db: Session, source: str, p: Posting, fp: str) -> Job | None:
    return db.scalar(
        select(Job)
        .where(
            or_(
                (Job.source == source) & (Job.external_id == p.external_id),
                Job.canonical_url == canonical_url(p.url),
                # Two requisitions can share a title at one employer, so a fingerprint
                # only merges postings that came from different sources.
                (Job.fingerprint == fp) & (Job.source != source),
            )
        )
        .limit(1)
    )


def discover_company(db: Session, company: Company) -> DiscoveryRun:
    settings = get_settings(db)
    run = DiscoveryRun(company_id=company.id, found=0, new=0, duplicates=0, filtered=0)
    db.add(run)
    db.commit()
    started = utcnow()
    board = Board(company.ats, company.board_token, company.board_url)
    try:
        with Fetcher(settings.limits.seconds_between_requests) as f:
            for p in CONNECTORS[company.ats](f, board):
                run.found += 1
                store(db, company, p, settings.filters, run)
                # Never hold SQLite's write lock across a network request.
                db.commit()
    except (PermanentError, RetryLater) as e:
        run.error = company.last_error = str(e)
        db.commit()
        raise
    except (KeyError, TypeError, AttributeError) as e:
        run.error = company.last_error = f"unexpected response format ({type(e).__name__}: {e})"
        db.commit()
        raise PermanentError(run.error) from e
    company.last_checked_at, company.last_error = utcnow(), ""
    if run.found:
        for job in db.scalars(
            select(Job).where(
                Job.company_id == company.id, Job.closed.is_(False), Job.last_seen_at < started - CLOSE_AFTER
            )
        ):
            job.closed = True
    log(
        __name__,
        logging.INFO,
        "discovery finished",
        company=company.name,
        found=run.found,
        new=run.new,
        duplicates=run.duplicates,
        filtered=run.filtered,
    )
    return run


def store(db: Session, company: Company, p: Posting, filters: Filters, run: DiscoveryRun) -> Job | None:
    name = p.company or company.name
    fp = fingerprint(name, p.title, p.location)
    if existing := find_duplicate(db, company.ats, p, fp):
        existing.last_seen_at, existing.closed = utcnow(), False
        run.duplicates += 1
        return None
    if reject_early(p, filters, company.industry) or (not p.description and not worth_describing(p, company.category)):
        run.filtered += 1
        return None
    if not p.description and p.load_description:
        db.commit()
        p.description = p.load_description()
        # The detail page can name the country and every location.
        if reject_early(p, filters, company.industry):
            run.filtered += 1
            return None
    category = categorize(p.title, p.department, p.description, company.category)
    years = min_years(p.description)
    if p.comp_max is None:
        p.comp_min, p.comp_max = compensation(p.description)
        p.comp_currency = p.comp_currency or ("USD" if p.comp_max else "")
    if reject_late(p, filters, category, years):
        run.filtered += 1
        return None
    job = Job(
        source=company.ats,
        external_id=p.external_id[:300],
        fingerprint=fp,
        canonical_url=canonical_url(p.url),
        company_id=company.id,
        company=name,
        title=p.title[:400],
        location=p.location[:400],
        remote=p.remote,
        url=p.url,
        apply_url=p.apply_url,
        description=p.description,
        department=p.department[:200],
        industry=company.industry,
        category=category,
        seniority=seniority_of(p.title),
        min_years=years,
        comp_min=p.comp_min,
        comp_max=p.comp_max,
        comp_currency=p.comp_currency,
        posted_at=p.posted_at,
    )
    job.application = Application()
    db.add(job)
    db.flush()
    run.new += 1
    return job
