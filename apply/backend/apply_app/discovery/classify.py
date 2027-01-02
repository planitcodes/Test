"""Turn free text from postings into structured fields."""

import hashlib
import re
from datetime import UTC, datetime, timedelta
from html import unescape
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

# Order matters: the specific strategies win over the broad ones.
_CATEGORY_RULES: list[tuple[str, str]] = [
    ("Secondaries investing", r"\bsecondar(y|ies)\b(?! (school|education|market research))|\bgp[- ]led\b|continuation (fund|vehicle)"),
    ("Growth equity", r"\bgrowth[- ](stage )?(equity|invest)"),
    ("Venture capital", r"\bventure (capital|invest|partner)|\bvc\b|seed[- ]stage invest"),
    ("Private credit", r"\bprivate (credit|debt)|direct lending|leveraged credit|credit invest|mezzanine|special situations|structured credit"),
    ("Technology investing", r"\b(technology|tech|tmt|software) (invest(?!ment bank)|equity invest|private equity)"),
    ("Private equity", r"\bprivate equity|\bbuyout|\blbo\b|portfolio company invest|\bpe (associate|analyst|vice)"),
    ("Corporate development", r"\bcorp(orate|\.)? dev(elopment)?\b|\bm&a\b(?!.*(advisory|investment bank))|strategic partnerships and m&a|inorganic growth"),
    ("Investment banking", r"\binvestment bank|\bm&a advisory|mergers (and|&) acquisitions|leveraged finance|capital markets|\b(ecm|dcm)\b|coverage (analyst|associate)"),
    ("Strategic finance", r"\bstrategic finance|\bfp&a\b|financial planning (and|&) analysis|finance (and|&) strategy|strategy (and|&) finance|corporate finance"),
]  # fmt: skip

_SENIORITY_RULES: list[tuple[str, str]] = [
    ("Intern", r"\bintern(ship)?\b|summer (analyst|associate)|co-?op\b"),
    (
        "Managing Director",
        r"\bmanaging director\b|(?<!business )\bpartner\b|\bhead of\b|\bchief\b(?! of staff)|(?<!to the )\bc[fseo]o\b",
    ),
    ("Vice President", r"\bvice president\b|\bvp\b|\bprincipal\b"),
    ("Director", r"\bdirector\b"),
    ("Senior Associate", r"\b(senior|sr\.?) (associate|manager)\b|\bmanager\b"),
    ("Associate", r"\bassociate\b|\bsenior analyst\b|\bsr\.? analyst\b"),
    ("Analyst", r"\banalyst\b"),
]


def clean_html(raw: str) -> str:
    """Readable text. Greenhouse double-escapes, hence the unescape first."""
    if "&lt;" in raw:
        raw = unescape(raw)
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    for tag in soup.find_all(["p", "li", "br", "div", "h1", "h2", "h3", "h4", "ul"]):
        tag.append("\n")
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t\xa0]+", " ", soup.get_text())).strip()


# Jobs that mention deals all day without being one.
_SUPPORT = re.compile(
    r"\b(recruit(er|ing|ment)|talent|hr(bp|is)?|human (capital|resources)|receptionist|(executive|administrative|personal) assistant"
    r"|account executive|paralegal|lawyer|attorney|counsel|compliance|kyc|(software|data|platform|security|network|machine learning|ml|devops|support) engineer"
    r"|data scientist|architect|developer|information (security|technology)|help ?desk|marketing|events?|communications|facilities)\b",
    re.I,
)
# Functions inside an investment firm that are not its deal team.
_BACK_OFFICE = re.compile(
    r"\b(financ(e|ial reporting)|account(ing|ant)|tax|treasury|operations|legal|valuations?|reporting|administration|middle office"
    r"|transaction support|it|information technology|human (capital|resources)|wealth|sales|distribution|client|business analyst|product|research|trading|philanthropy|workplace)\b",
    re.I,
)
_DEAL_TITLE = re.compile(
    r"\b(analyst|associate|vice president|vp|principal|director|partner|invest(or|ment|ing|ments))\b", re.I
)


def categorize(title: str, department: str = "", description: str = "", default: str = "") -> str:
    """``default`` is the category the user gave the company, for titles such as "Associate, Healthcare"."""
    if _SUPPORT.search(title):
        return ""
    for text in (title.lower(), department.lower()):
        for name, pattern in _CATEGORY_RULES:
            if re.search(pattern, text):
                # M&A at an advisory bank is banking, not a company buying others.
                if (
                    name == "Corporate development"
                    and "m&a" in text
                    and (default == "Investment banking" or "investment bank" in department.lower())
                ):
                    return "Investment banking"
                return name
    if default and _DEAL_TITLE.search(title) and not _BACK_OFFICE.search(f"{title} {department}"):
        return default
    # A passing mention in the body is weak; only count it for finance-type titles.
    if re.search(r"invest|analyst|associate|vice president|principal|deal|finance|acquisition", title, re.I) and not (
        _BACK_OFFICE.search(f"{title} {department}")
    ):
        body = description.lower()
        hits = {n: len(re.findall(p, body)) for n, p in _CATEGORY_RULES}
        best = max(hits, key=lambda k: hits[k])
        if hits[best] >= 2:
            return best
    return ""


def seniority_of(title: str) -> str:
    t = title.lower()
    return next((name for name, pattern in _SENIORITY_RULES if re.search(pattern, t)), "")


_YEARS = re.compile(
    r"(\d{1,2})\s*(?:\+|plus)?\s*(?:(?:-|–|—|to)\s*(\d{1,2})\s*\+?)?\s*(?:years?|yrs?)\b(?![- ]old)([^.\n]{0,60})", re.I
)


def min_years(description: str) -> float | None:
    found = [
        int(m[1])
        for m in _YEARS.finditer(description)
        if int(m[1]) <= 25 and re.search(r"experience|in |of |working|relevant|investment|banking", m[3], re.I)
    ]
    return float(found[0]) if found else None


_MONEY = re.compile(
    r"(?:US)?\$\s?(\d{1,3}(?:,\d{3})+|\d{2,3}(?:\.\d+)?\s?[kK]|\d{5,7})\s*(?:-|–|—|to|and)+\s*(?:US)?\$?\s?(\d{1,3}(?:,\d{3})+|\d{2,3}(?:\.\d+)?\s?[kK]|\d{5,7})"
)


def compensation(description: str) -> tuple[int | None, int | None]:
    """The first annual-looking range. Deal sizes ("$50M to $500M") never match."""
    for m in _MONEY.finditer(description):
        lo, hi = (_amount(g) for g in m.groups())
        if 20_000 <= lo <= hi <= 3_000_000 and not re.match(
            r"\s?(m\b|mm|million|b\b|bn|billion)", description[m.end() :], re.I
        ):
            return lo, hi
    return None, None


def _amount(s: str) -> int:
    s = s.replace(",", "").strip().lower()
    return int(float(s[:-1]) * 1000) if s.endswith("k") else int(float(s))


def parse_date(v) -> datetime | None:
    if v in (None, ""):
        return None
    if isinstance(v, int | float):
        return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, UTC)
    s = str(v).strip()
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=UTC)
    except ValueError:
        pass
    # Workday: "Posted Today", "Posted 3 Days Ago", "Posted 30+ Days Ago"
    now, low = datetime.now(UTC), s.lower()
    if "today" in low:
        return now
    if "yesterday" in low:
        return now - timedelta(days=1)
    if m := re.search(r"(\d+)\+?\s*(day|week|month)", low):
        return now - timedelta(days=int(m[1]) * {"day": 1, "week": 7, "month": 30}[m[2]])
    try:
        from email.utils import parsedate_to_datetime

        d = parsedate_to_datetime(s)
        return d if d.tzinfo else d.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None


_TRACKING = re.compile(r"^(utm_|gh_src|gh_jid$|src$|source$|ref$|lever-|trk|mode$|iis|iisn)", re.I)


def canonical_url(url: str) -> str:
    p = urlsplit(url)
    # gh_jid identifies the job on company-hosted Greenhouse pages, so it stays.
    query = [(k, v) for k, v in parse_qsl(p.query) if k == "gh_jid" or not _TRACKING.match(k)]
    path = re.sub(r"/(apply|application)/?$", "", p.path).rstrip("/")
    return urlunsplit(("https", p.netloc.lower().removeprefix("www."), path, urlencode(sorted(query)), ""))


_SUFFIX = re.compile(r"\b(inc|llc|ltd|lp|llp|corp|corporation|company|co|plc|group|holdings|the)\b")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s.lower())).strip()


def fingerprint(company: str, title: str, location: str) -> str:
    """Same role seen through two sources. City only: sources format the rest differently."""
    city = _norm(re.split(r"[,;|/(]", location)[0])
    t = re.sub(r"\b(sr)\b", "senior", re.sub(r"\b(vp)\b", "vice president", _norm(title)))
    return hashlib.sha256(f"{_norm(_SUFFIX.sub('', _norm(company)))}|{t}|{city}".encode()).hexdigest()
