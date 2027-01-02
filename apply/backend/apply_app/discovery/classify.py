"""Turn free text from postings into structured fields."""

import hashlib
import re
from datetime import UTC, datetime, timedelta
from html import unescape
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

# Order matters: the specific fields win over the broad ones.
_CATEGORY_RULES: list[tuple[str, str]] = [
    ("Medical science liaison", r"\bmedical (science |scientific )?liaisons?\b|\bmsls?\b|scientific (affairs )?liaison|regional (medical|scientific)( scientific| medical)? (director|advis|manager|liaison)|field (medical|scientific)|medical outcomes liaison"),
    ("Vaccines", r"\bvaccin|\bimmuni[sz]ation|\bimmuni[sz]ing pharmacist"),
    ("Utilization management", r"\bprior[- ]auth|\bpre-?auth|utili[sz]ation (management|review|manager|pharmac)|\bum pharmac|coverage determination|(clinical|medical|pharmacy|drug) (appeals|review(er)?)\b|\bappeals (and|&) grievances|\bappeals pharmac"),
    ("Reimbursement", r"\breimbursement|\bbilling and coding liaison"),
    ("Patient access", r"\bpatient (access|support|services?)\b(?!.*(registrar|front desk|scheduler))|\b(field|practice|account) access\b|\baccess (liaison|navigator|(and|&) reimbursement)|\b(nurse|patient|clinical) navigator|\bhub (services|operations)"),
    ("Managed care pharmacy", r"managed care|formulary|\bpbm\b|\bpba\b|clinical programs? (manager|specialist|pharmacist)|\bpharmacy (benefits?|programs?|strategy|clinical|quality)|clinical pharmacist|\bmtm\b|medication therapy|\bpart d\b|drug (information|utili[sz]ation)|ambulatory care pharmac|population health pharmac"),
    ("Market access", r"market access|\bpayers?\b|\bheor\b|health economics|value (and|&) access|national accounts?\b"),
    ("Medical affairs", r"medical (affairs|information|communications|education|strategy|writer|writing)|\bscientific communications|pharmacovigilance|drug safety"),
]  # fmt: skip

_SENIORITY_RULES: list[tuple[str, str]] = [
    ("Trainee", r"\bintern(ship)?\b|\bfellow(ship)?\b|\bresiden(t|cy)\b|\btrainee\b|\bstudent\b|co-?op\b"),
    # Advertised at two levels: open to the lower one.
    ("Pharmacist or liaison", r"(liaison|msl)\s*/\s*(senior|sr)|(senior|sr\.?) (msl|medical science liaison)\s*/\s*(msl|medical)"),
    ("Vice President", r"\bvice president\b|\bvp\b|\bchief\b(?! of staff)"),
    # At several companies this is the title of a field liaison.
    ("Pharmacist or liaison", r"regional (scientific|medical)( scientific| medical)? director"),
    ("Associate Director", r"\b(associate|assoc\.?|assistant) director\b"),
    ("Director", r"\bdirector\b|\bhead of\b"),
    ("Manager", r"\bmanager\b|\bsupervisor\b"),
    ("Senior", r"\bsenior\b|\bsr\b|\blead\b|\bprincipal\b"),
    ("Pharmacist or liaison", r"\bpharmacist\b|\bpharm\.?d\b|\bliaison\b|\bmsl\b"),
    ("Specialist", r"\b(specialist|coordinator|associate|analyst|reviewer|navigator|technician|representative)\b"),
]  # fmt: skip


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


# Jobs around these fields that are not in them.
_SUPPORT = re.compile(
    r"\b(recruit(er|ing|ment)|talent|hr(bp|is)?|human resources|receptionist|(executive|administrative) assistant|paralegal|lawyer|attorney"
    r"|counsel|(medical|dental|physician) assistant|programm(er|ing)|engineer(ing)?|developer|data scien(ce|tist)|scientist|product (manager|designer)|architect|biostatistic\w*|statistic\w*|manufacturing"
    r"|quality (assurance|control)|supply chain|accountant|accounting|(sales|account) executive|sales (representative|specialist|consultant))\b",
    re.I,
)
# A dispensary, whoever the employer is.
_DISPENSING = re.compile(
    r"\b(staff|fulfil?lment|compounding|retail|dispensing|store|overnight|floater|closed[- ]door)\b.*\bpharmac|pharmacist[- ]in[- ]charge"
    r"|\bpharmac\w* (store )?manager\b",
    re.I,
)
_FIELD_TITLE = re.compile(r"\b(pharmacist|pharm\.?d|clinical|medical|access|liaison|payer|scientific|pharmacy)\b", re.I)


def is_dispensing(title: str) -> bool:
    return bool(_DISPENSING.search(title))


def categorize(title: str, department: str = "", description: str = "", default: str = "") -> str:
    """``default`` is the category the user gave the company, for titles such as "Clinical Specialist"."""
    if _SUPPORT.search(title):
        return ""

    def named(text: str) -> str:
        return next((name for name, pattern in _CATEGORY_RULES if re.search(pattern, text.lower())), "")

    if found := named(title):
        return found
    if _DISPENSING.search(title) or not _FIELD_TITLE.search(title):
        return ""
    if found := named(department) or default:
        return found
    # A passing mention in the body is weak ("tuition reimbursement"), so only pharmacist jobs use it.
    if not re.search(r"pharmacist|pharm\.?d", title, re.I):
        return ""
    body = description.lower()
    hits = {n: len(re.findall(p, body)) for n, p in _CATEGORY_RULES}
    best = max(hits, key=lambda k: hits[k])
    return best if hits[best] >= 2 else ""


# For employers too large to list completely.
SEARCH_TERMS = [
    "prior authorization", "utilization management", "medical science liaison", "reimbursement", "patient access",
    "vaccine", "immunization", "formulary", "market access", "clinical pharmacist", "medical affairs",
]  # fmt: skip

_STATES = (
    "Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky"
    "|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey"
    "|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee"
    "|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming|Puerto Rico"
)
_CODES = (
    "AL|AK|AZ|AR|CA|CO|CT|DC|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|PR|RI|SC|SD"
    "|TN|TX|UT|VT|VA|WA|WV|WI|WY"
)
_US_PLACE = re.compile(rf"\b(USA?|United States|{_STATES})\b|U\.S\.|[,-]\s*({_CODES})\b")
_ABROAD = re.compile(
    r"^(?!USA)[A-Z]{3} - "  # "BRA - Sao Paulo"
    r"|\b(Argentina|Australia|Austria|Belgium|Brazil|Brasil|Bulgaria|Canada|Chile|China|Colombia|Costa Rica|Croatia|Czech\w*|Denmark|Egypt|Estonia"
    r"|Finland|France|Germany|Greece|Hong Kong|Hungary|India|Indonesia|Ireland|Israel|Italy|Japan|Kenya|Korea|Malaysia|Mexico|Morocco|Netherlands"
    r"|New Zealand|Nigeria|Norway|Pakistan|Peru|Philippines|Poland|Portugal|Romania|Saudi Arabia|Serbia|Singapore|Slovakia|Slovenia|South Africa"
    r"|Spain|Sweden|Switzerland|Taiwan|Thailand|T(u|\u00fc)rk(ey|iye)|Ukraine|UAE|United Arab Emirates|United Kingdom|UK|Vietnam|EMEA|APAC|LATAM"
    r"|London|Toronto|Mississauga|Bengaluru|Bangalore|Hyderabad|Chennai|Mumbai|Shanghai|Beijing|Tokyo|Paris|Madrid|Barcelona|Munich|Warsaw|Hanoi"
    r"|Zug|Basel|Dublin(?!,? (OH|CA)))\b"
)


def outside_us(location: str, country: str = "") -> bool:
    """True only when that is clear: "8 Locations" stays in."""
    if country:
        return not re.fullmatch(r"(?i)usa?|united states( of america)?|puerto rico", country.strip())
    return bool(_ABROAD.search(location)) and not _US_PLACE.search(location)


def other_profession(title: str, words: list[str]) -> bool:
    """A role for another license, unless a pharmacist is also welcome."""
    if re.search(r"pharmacist|pharm\.?\s?d\b", title, re.I):
        return False
    return any(re.search(rf"(?<!\w){re.escape(w.strip())}s?(?!\w)", title, re.I) for w in words if w.strip())


def seniority_of(title: str) -> str:
    t = title.lower()
    return next((name for name, pattern in _SENIORITY_RULES if re.search(pattern, t)), "")


_YEARS = re.compile(
    r"(\d{1,2})\s*(?:\+|plus|or more)?\s*(?:(?:-|–|—|to)\s*(\d{1,2})\s*\+?)?\s*(?:years?|yrs?)\b(?![- ]old)([^.\n]{0,60})",
    re.I,
)


_PREFERRED = re.compile(r"^\W*(preferred|desired|nice to have|bonus)\b[^.\n]{0,40}$", re.I | re.M)
_REQUIRED = re.compile(r"^\W*(required|minimum|basic|must have)\b[^.\n]{0,40}$", re.I | re.M)


def required_part(description: str) -> str:
    """Without the sections headed "Preferred"."""
    out, rest = "", description
    while m := _PREFERRED.search(rest):
        out += rest[: m.start()] + "\n"
        again = _REQUIRED.search(rest, m.end())
        if not again:
            return out
        rest = rest[again.start() :]
    return out + rest


def min_years(description: str) -> float | None:
    description = required_part(description)
    found = [
        int(m[1])
        for m in _YEARS.finditer(description)
        if int(m[1]) <= 25 and re.search(r"experience|in |of |working|relevant|pharmac|clinical|industry", m[3], re.I)
    ]
    return float(found[0]) if found else None


_SUM = r"(\d{1,3}(?:,\d{3})+(?:\.\d{2})?|\d{2,3}(?:\.\d+)?\s?[kK]|\d{5,7}(?:\.\d{2})?)"
_DASH = r"(?:\s*(?:-|–|—|to|and))+\s*(?:US)?\$?\s?"
_MONEY = re.compile(rf"(?:US)?\$\s?{_SUM}{_DASH}{_SUM}")
_USD = re.compile(rf"(?<![\d,.]){_SUM}\s?USD{_DASH}{_SUM}\s?USD")
_RATE = re.compile(
    rf"\$\s?(\d{{2,3}}(?:\.\d{{1,4}})?)(?:\s?/\s?(?:hr|hour))?{_DASH}(\d{{2,3}}(?:\.\d{{1,4}})?)(?![\d,.]*\d|\s?[kKmMbB]\b)"
)
_HOUR = re.compile(r"hourly|per hour|an hour|/\s?(hr|hour)\b", re.I)
HOURS_PER_YEAR = 2080


def compensation(description: str) -> tuple[int | None, int | None]:
    """The first annual-looking range, or an hourly one as full-time pay. "$50M to $500M" never matches."""
    description = re.sub(r"(\d)\.(\d{3}),00\b", r"\1,\2", description)  # "$146.250,00"
    for m in [*_MONEY.finditer(description), *_USD.finditer(description)]:
        lo, hi = (_amount(g) for g in m.groups())
        if 20_000 <= lo <= hi <= 3_000_000 and not re.match(
            r"\s?(m\b|mm|million|b\b|bn|billion)", description[m.end() :], re.I
        ):
            return lo, hi
    for m in _RATE.finditer(description):
        lo, hi = (float(g) for g in m.groups())
        if 15 <= lo <= hi <= 300 and _HOUR.search(description[max(0, m.start() - 80) : m.end() + 120]):
            return round(lo * HOURS_PER_YEAR), round(hi * HOURS_PER_YEAR)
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
