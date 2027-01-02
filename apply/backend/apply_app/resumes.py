"""Resume storage, text extraction and selection; cover letters."""

import io
import math
import re
import uuid
from collections import Counter
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .ai import AIError, get_ai
from .config import env
from .models import CoverLetterTemplate, Job, Resume
from .profile import CandidateProfile, get_profile
from .scoring import _words, job_for_ai
from .settings_store import get_settings

MAX_SIZE = 10_000_000


class BadFile(ValueError):
    pass


def extract_text(data: bytes, filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if len(data) > MAX_SIZE:
        raise BadFile("The file is larger than 10 MB.")
    try:
        if ext == ".pdf" and data[:5] == b"%PDF-":
            from pypdf import PdfReader

            return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
        if ext == ".docx" and data[:2] == b"PK":
            from docx import Document

            doc = Document(io.BytesIO(data))
            rows = [c.text for t in doc.tables for r in t.rows for c in r.cells]
            return "\n".join([p.text for p in doc.paragraphs] + rows)
    except Exception as e:
        raise BadFile("The file could not be read. Is it damaged or password-protected?") from e
    raise BadFile("Upload a PDF or DOCX file.")


def add_resume(db: Session, data: bytes, filename: str, name: str, categories: list[str]) -> Resume:
    text = extract_text(data, filename)
    stored = uuid.uuid4().hex + Path(filename).suffix.lower()
    (env().resumes_dir / stored).write_bytes(data)
    first = db.scalar(select(Resume.id).limit(1)) is None
    safe = re.sub(r"[^\w .()-]", "_", Path(filename).name)[:200]
    r = Resume(name=name or safe, filename=safe, stored_as=stored, categories=categories, text=text, is_default=first)
    db.add(r)
    db.flush()
    return r


def resume_path(r: Resume) -> Path:
    return env().resumes_dir / r.stored_as


def _cosine(a: Counter, b: Counter) -> float:
    dot = sum(a[k] * b[k] for k in a.keys() & b.keys())
    return dot / (math.sqrt(sum(v * v for v in a.values()) * sum(v * v for v in b.values())) or 1)


def select_resume(db: Session, job: Job) -> tuple[Resume | None, str]:
    """Category tag first, text similarity second, the default on ties."""
    resumes = list(db.scalars(select(Resume).order_by(Resume.id)))
    if not resumes:
        return None, "No resume uploaded"
    target = Counter(_words(f"{job.title} {job.description}"))

    def rank(r: Resume):
        return (
            job.category in r.categories if job.category else False,
            round(_cosine(Counter(_words(r.text)), target), 2),
            r.is_default,
        )

    best = max(resumes, key=rank)
    tagged, sim, _ = rank(best)
    why = f"Tagged for {job.category}" if tagged else "No resume is tagged for this category; closest text match"
    return best, f"{why} (text similarity {sim:.0%})"


# --- grounding checks ---------------------------------------------------------

_NUM = re.compile(r"\$?\d[\d,.]*\s?(?:%|x|bn|billion|mm|million|m|k|b)?(?!\w)", re.I)
_NAME = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-Z][\w&'-]+(?:\s+(?:of|and|&|[A-Z][\w&'-]+))*", re.M)


def unsupported_claims(text: str, sources: str) -> list[str]:
    """Figures and proper names in ``text`` that appear nowhere in ``sources``."""
    norm = lambda s: re.sub(r"[\s,]", "", s.lower()).rstrip(".")  # noqa: E731
    have, have_words = norm(sources), set(re.findall(r"[a-z0-9&'-]+", sources.lower()))
    bad = [m.group().strip() for m in _NUM.finditer(text) if norm(m.group()) not in have]
    common = {"i", "dear", "hiring", "team", "my", "and", "of", "the", "sincerely", "&"}
    for m in _NAME.finditer(text):
        words = [w.lower().removesuffix("'s") for w in m.group().split()]
        if any(w not in have_words and w not in common for w in words):
            bad.append(m.group())
    return list(dict.fromkeys(bad))


def sources_text(p: CandidateProfile, resume: Resume | None, job: Job | None) -> str:
    return "\n".join(
        [
            p.model_dump_json(),
            resume.text if resume else "",
            f"{job.company} {job.title} {job.location} {job.description} {job.department}" if job else "",
        ]
    )


_SLOT = re.compile(r"\{(\w+)\}")


def render_template(body: str, p: CandidateProfile, job: Job) -> tuple[str, list[str]]:
    values = {
        "company": job.company, "title": job.title, "location": job.location, "category": job.category,
        "full_name": p.full_name, "first_name": p.first_name, "last_name": p.last_name,
        "current_title": p.fact("current_title") or "", "current_employer": p.fact("current_employer") or "",
    }  # fmt: skip
    missing = [k for k in _SLOT.findall(body) if not values.get(k)]
    return _SLOT.sub(lambda m: values.get(m[1]) or m[0], body), [f"{{{k}}} could not be filled in" for k in missing]


def make_cover_letter(db: Session, job: Job, resume: Resume | None) -> tuple[str, list[str], bool]:
    """(text, warnings, may be used without review)."""
    p = get_profile(db)
    templates = list(db.scalars(select(CoverLetterTemplate).order_by(CoverLetterTemplate.id)))
    ai = get_ai(db) if get_settings(db).ai.cover_letters else None
    if ai:
        db.commit()
        try:
            body = ai.cover_letter(job_for_ai(job), p, resume.text if resume else "")
            flags = [
                f"Not found in your profile or resume: {c}"
                for c in unsupported_claims(body, sources_text(p, resume, job))
            ]
            return f"{body.strip()}\n\nSincerely,\n{p.full_name}", flags, False
        except AIError:
            pass
    template = next((t for t in templates if job.category in t.categories), None) or next(
        (t for t in templates if not t.categories), None
    )
    if template is None:
        return "", [], True
    text, flags = render_template(template.body, p, job)
    return text, flags, not flags


def cover_letter_docx(text: str) -> bytes:
    from docx import Document

    doc = Document()
    for para in text.split("\n\n"):
        doc.add_paragraph(para)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
