"""One function per job source, each returning ``Posting`` rows.

Greenhouse, Lever, Ashby and SmartRecruiters publish documented public APIs.
Workday and Eightfold expose the JSON their own career pages load; it is public
but undocumented. iCIMS, Taleo and custom sites are read through sitemaps, RSS
and schema.org JobPosting markup, subject to robots.txt.
"""

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import parse_qs, quote, urljoin, urlsplit

from bs4 import BeautifulSoup
from defusedxml import ElementTree

from ..config import env
from ..net import Fetcher
from ..queue import PermanentError
from .classify import HOURS_PER_YEAR, SEARCH_TERMS, clean_html, parse_date

MAX_POSTINGS = 2000
# Above this, search for the wanted fields instead of reading everything.
LARGE_EMPLOYER = 1000
PER_SEARCH = 200
MAX_DETAIL_PAGES = 150


@dataclass
class Posting:
    external_id: str
    title: str
    url: str
    location: str = ""
    description: str = ""
    department: str = ""
    apply_url: str = ""
    remote: bool = False
    comp_min: int | None = None
    comp_max: int | None = None
    comp_currency: str = ""
    posted_at: datetime | None = None
    company: str = ""
    country: str = ""
    # Filled only if the title survives the filters, to avoid needless requests.
    load_description: Callable[[], str] | None = None


@dataclass
class Board:
    ats: str
    token: str
    url: str


def detect_board(url: str) -> Board:
    """Work out the ATS and board token from a careers URL."""
    p = urlsplit(url if "://" in url else f"https://{url}")
    url, host, parts = p.geturl(), (p.hostname or "").lower(), [x for x in p.path.split("/") if x]
    if not host:
        raise PermanentError("enter the address of the careers page")
    if host.endswith("greenhouse.io"):
        token = parse_qs(p.query).get("for", [""])[0] or (
            parts[2] if parts[:2] == ["v1", "boards"] else parts[0] if parts else ""
        )
        return Board("greenhouse", token, url)
    if host.endswith("lever.co"):
        return Board("lever", parts[-1] if parts[:2] == ["v0", "postings"] else parts[0] if parts else "", url)
    if host.endswith("ashbyhq.com"):
        return Board("ashby", parts[-1] if parts[:1] == ["posting-api"] else parts[0] if parts else "", url)
    if host.endswith("smartrecruiters.com"):
        return Board("smartrecruiters", parts[0] if parts else "", url)
    if re.search(r"\.myworkday(jobs|site)\.com$", host):
        return Board("workday", workday_token(url), url)
    if host.endswith("eightfold.ai"):
        domain = parse_qs(p.query).get("domain", [""])[0] or f"{host.split('.')[0]}.com"
        return Board("eightfold", domain, url)
    if host.endswith("icims.com"):
        return Board("icims", "", url)
    if host.endswith("taleo.net"):
        return Board("taleo", "", url)
    return Board("custom", "", url)


def workday_token(url: str) -> str:
    """ "tenant/site" from https://tenant.wd5.myworkdayjobs.com/en-US/Site"""
    p = urlsplit(url)
    parts = [x for x in p.path.split("/") if x and not re.fullmatch(r"[a-z]{2}(-[A-Z]{2})?", x)]
    if "myworkdaysite" in (p.hostname or "") and parts[:1] == ["recruiting"]:
        return "/".join(parts[1:3])
    return f"{(p.hostname or '').split('.')[0]}/{parts[0]}" if parts else ""


def _workday_bullets(j: dict, path: str) -> tuple[str, str]:
    """(requisition number, place). Employers choose what the bullets show, so neither has a fixed position."""
    bullets = [str(x) for x in j.get("bulletFields") or [] if x]
    ref = next((x for x in bullets if re.fullmatch(r"[\w-]*\d[\w-]*", x)), path)
    return ref, next((x for x in bullets if re.search(r"[^\W\d], [^\W\d]", x)), "")


def _greenhouse_form(token: str, j: dict) -> str:
    """Firms that embed Greenhouse link to their own page; this is the form inside it."""
    u = urlsplit(j["absolute_url"])
    if "gh_jid=" not in u.query or (u.hostname or "").endswith("greenhouse.io"):
        return ""
    return f"https://boards.greenhouse.io/embed/job_app?for={quote(token)}&token={int(j['id'])}"


def greenhouse(f: Fetcher, b: Board) -> Iterator[Posting]:
    data = f.json(f"{env().greenhouse_api}/v1/boards/{b.token}/jobs?content=true")
    for j in data.get("jobs", []):
        loc = (j.get("location") or {}).get("name") or ""
        yield Posting(
            external_id=f"{b.token}:{j['id']}",
            title=j["title"],
            url=j["absolute_url"],
            apply_url=_greenhouse_form(b.token, j),
            location=loc,
            remote="remote" in loc.lower(),
            description=clean_html(j.get("content") or ""),
            department=", ".join(d["name"] for d in j.get("departments") or [] if d.get("name")),
            posted_at=parse_date(j.get("first_published") or j.get("updated_at")),
        )


def lever(f: Fetcher, b: Board) -> Iterator[Posting]:
    base = env().lever_api
    if ".eu.lever.co" in b.url and base == "https://api.lever.co":
        base = "https://api.eu.lever.co"
    for j in f.json(f"{base}/v0/postings/{b.token}?mode=json"):
        cat, pay = j.get("categories") or {}, j.get("salaryRange") or {}
        sections = "".join(f"<h3>{x.get('text', '')}</h3><ul>{x.get('content', '')}</ul>" for x in j.get("lists") or [])
        loc = ", ".join(cat.get("allLocations") or []) or cat.get("location") or ""
        interval = pay.get("interval") or "year"
        times = 1 if "year" in interval else HOURS_PER_YEAR if "hour" in interval else 0
        yield Posting(
            external_id=f"{b.token}:{j['id']}",
            title=j["text"],
            url=j["hostedUrl"],
            apply_url=j.get("applyUrl") or "",
            location=loc,
            remote=j.get("workplaceType") == "remote" or "remote" in loc.lower(),
            description=clean_html((j.get("description") or "") + sections + (j.get("additional") or "")),
            department=" / ".join(x for x in (cat.get("department"), cat.get("team")) if x),
            comp_min=_int((pay.get("min") or 0) * times) or None,
            comp_max=_int((pay.get("max") or 0) * times) or None,
            comp_currency=pay.get("currency") or "",
            posted_at=parse_date(j.get("createdAt")),
        )


def ashby(f: Fetcher, b: Board) -> Iterator[Posting]:
    data = f.json(f"{env().ashby_api}/posting-api/job-board/{b.token}?includeCompensation=true")
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        pay = next(
            (
                c
                for c in (j.get("compensation") or {}).get("summaryComponents") or []
                if c.get("compensationType") == "Salary" and "YEAR" in (c.get("interval") or "").upper()
            ),
            {},
        )
        locs = [j.get("location") or ""] + [x.get("location", "") for x in j.get("secondaryLocations") or []]
        yield Posting(
            external_id=f"{b.token}:{j['id']}",
            title=j["title"],
            url=j["jobUrl"],
            apply_url=j.get("applyUrl") or "",
            location=", ".join(x for x in locs if x),
            remote=bool(j.get("isRemote")),
            description=j.get("descriptionPlain") or clean_html(j.get("descriptionHtml") or ""),
            department=" / ".join(x for x in (j.get("department"), j.get("team")) if x),
            comp_min=_int(pay.get("minValue")),
            comp_max=_int(pay.get("maxValue")),
            comp_currency=pay.get("currencyCode") or "",
            posted_at=parse_date(j.get("publishedAt")),
        )


def smartrecruiters(f: Fetcher, b: Board) -> Iterator[Posting]:
    base, offset = f"{env().smartrecruiters_api}/v1/companies/{b.token}/postings", 0
    while offset < MAX_POSTINGS:
        data = f.json(f"{base}?limit=100&offset={offset}")
        rows = data.get("content") or []
        for j in rows:
            loc = j.get("location") or {}

            def load(jid=j["id"]) -> str:
                sections = ((f.json(f"{base}/{jid}").get("jobAd") or {}).get("sections")) or {}
                return clean_html(
                    "".join(
                        f"<h3>{s.get('title', '')}</h3>{s.get('text', '')}"
                        for s in sections.values()
                        if isinstance(s, dict)
                    )
                )

            yield Posting(
                external_id=f"{b.token}:{j['id']}",
                title=j["name"],
                url=f"https://jobs.smartrecruiters.com/{b.token}/{j['id']}",
                location=", ".join(
                    x for x in (loc.get("city"), loc.get("region"), (loc.get("country") or "").upper()) if x
                ),
                remote=bool(loc.get("remote")),
                department=(j.get("department") or {}).get("label") or "",
                posted_at=parse_date(j.get("releasedDate")),
                load_description=load,
            )
        offset += len(rows)
        if not rows or offset >= (data.get("totalFound") or 0):
            return


def workday(f: Fetcher, b: Board) -> Iterator[Posting]:
    p = urlsplit(b.url)
    token = b.token or workday_token(b.url)
    if "/" not in token:
        raise PermanentError("use the full Workday careers address, including the site name")
    tenant, site = token.split("/", 1)
    origin = f"{p.scheme}://{p.netloc}"
    api, offset, total = f"{origin}/wday/cxs/{tenant}/{site}", 0, 1
    seen: set[str] = set()
    made: dict[str, Posting] = {}
    searches, limit = [""], MAX_POSTINGS
    while searches:
        data = f.json(
            f"{api}/jobs",
            method="POST",
            json={"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": searches[0]},
        )
        rows = data.get("jobPostings") or []
        # Later pages report total=0 on some tenants.
        total = data.get("total") or total
        if searches == [""] and total > LARGE_EMPLOYER:
            searches, limit, offset, total = list(SEARCH_TERMS), PER_SEARCH, 0, 1
            continue
        for j in rows:
            path = j.get("externalPath")
            if not path or not j.get("title") or path in seen:
                continue
            seen.add(path)

            def load(path=path) -> str:
                info = f.json(f"{api}{path}").get("jobPostingInfo") or {}
                posting = made[path]
                posting.country = (info.get("country") or {}).get("descriptor") or ""
                if not posting.location or re.fullmatch(r"\d+ Locations", posting.location):
                    posting.location = "; ".join([info.get("location") or "", *(info.get("additionalLocations") or [])])
                posting.remote = (
                    posting.remote or "remote" in f"{info.get('remoteType') or ''} {posting.location}".lower()
                )
                return clean_html(info.get("jobDescription") or "")

            ref, place = _workday_bullets(j, path)
            loc = j.get("locationsText") or place
            made[path] = Posting(
                external_id=f"{tenant}/{site}:{ref}",
                title=j["title"],
                url=f"{origin}/{site}{path}"
                if "myworkdaysite" not in p.netloc
                else f"{origin}/recruiting/{tenant}/{site}{path}",
                location=loc,
                remote="remote" in loc.lower(),
                posted_at=parse_date(j.get("postedOn")),
                load_description=load,
            )
            yield made[path]
            made.pop(path, None)
        offset += len(rows)
        if not rows or offset >= min(total, limit):
            searches, offset, total = searches[1:], 0, 1


def eightfold(f: Fetcher, b: Board) -> Iterator[Posting]:
    p = urlsplit(b.url)
    base, start, count = f"{p.scheme}://{p.netloc}/api/apply/v2/jobs", 0, 1
    while start < min(count, MAX_POSTINGS):
        data = f.json(f"{base}?domain={b.token}&start={start}&num=10")
        rows, count = data.get("positions") or [], data.get("count") or 0
        for j in rows:

            def load(jid=j["id"]) -> str:
                return clean_html(f.json(f"{base}/{jid}?domain={b.token}").get("job_description") or "")

            locs = j.get("locations") or [j.get("location") or ""]
            yield Posting(
                external_id=f"{b.token}:{j['id']}",
                title=j["name"],
                url=j.get("canonicalPositionUrl") or f"{p.scheme}://{p.netloc}/careers/job/{j['id']}",
                location="; ".join(locs),
                remote=(j.get("work_location_option") or "").lower() == "remote",
                department=j.get("department") or "",
                description=clean_html(j.get("job_description") or ""),
                posted_at=parse_date(j.get("t_create")),
                load_description=load,
            )
        if not rows:
            return
        start += len(rows)


def structured_site(f: Fetcher, b: Board) -> Iterator[Posting]:
    """RSS if the address is a feed; otherwise JobPosting markup on the page and on linked job pages."""
    if not f.allowed(b.url):
        raise PermanentError("this site's robots.txt asks automated tools not to read that page")
    r = f.request("GET", b.url)
    if "xml" in r.headers.get("content-type", "") or r.text.lstrip()[:5] == "<?xml":
        root = ElementTree.fromstring(r.content)
        if root.tag.endswith("rss") or root.find("channel") is not None:
            yield from _rss(root)
            return
    yield from (found := list(_jsonld(r.text, b.url)))
    seen = {p.external_id for p in found}
    for url in _job_links(f, r.text, b.url)[:MAX_DETAIL_PAGES]:
        if not f.allowed(url):
            continue
        try:
            html = f.request("GET", url).text
        except PermanentError:
            continue
        for posting in _jsonld(html, url):
            if posting.external_id not in seen:
                seen.add(posting.external_id)
                yield posting


_JOB_PATH = re.compile(
    r"/(jobs?|careers?|positions?|openings?|vacanc(y|ies)|opportunit(y|ies)|requisitions?)/[^/?#]*[\w-]{3,}|jobdetail",
    re.I,
)


def _job_links(f: Fetcher, html: str, base: str) -> list[str]:
    host = urlsplit(base).netloc
    links = [urljoin(base, a["href"]) for a in BeautifulSoup(html, "html.parser").find_all("a", href=True)]
    for sitemap in (urljoin(base, "/sitemap.xml"),):
        try:
            if f.allowed(sitemap):
                root = ElementTree.fromstring(f.request("GET", sitemap).content)
                links += [e.text.strip() for e in root.iter() if e.tag.endswith("loc") and e.text]
        except (PermanentError, ElementTree.ParseError):
            pass
    ok = (x.split("#")[0] for x in links if urlsplit(x).netloc == host and _JOB_PATH.search(x))
    return [x for x in dict.fromkeys(ok) if x.rstrip("/") != base.rstrip("/")]


def _jsonld(html: str, url: str) -> Iterator[Posting]:
    for tag in BeautifulSoup(html, "html.parser").find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except ValueError:
            continue
        for j in _walk(data):
            title, locs = j.get("title") or j.get("name"), []
            if not isinstance(title, str) or not title:
                continue
            for place in _list(j.get("jobLocation")):
                addr = place.get("address") if isinstance(place, dict) else None
                if isinstance(addr, str):
                    locs.append(addr)
                elif isinstance(addr, dict):
                    locs.append(
                        ", ".join(
                            str(addr[k])
                            for k in ("addressLocality", "addressRegion", "addressCountry")
                            if isinstance(addr.get(k), str) and addr[k]
                        )
                    )
            org, ident = j.get("hiringOrganization"), j.get("identifier")
            pay = j.get("baseSalary") if isinstance(j.get("baseSalary"), dict) else {}
            val = pay.get("value") if isinstance(pay.get("value"), dict) else {}
            yearly = (val.get("unitText") or "YEAR").upper() == "YEAR"
            link = urljoin(url, j["url"]) if isinstance(j.get("url"), str) else url
            jid = ident.get("value") if isinstance(ident, dict) else ident
            yield Posting(
                external_id=f"{urlsplit(url).netloc}:{jid or link}",
                title=title,
                url=link,
                location="; ".join(x for x in locs if x),
                remote=j.get("jobLocationType") == "TELECOMMUTE",
                description=clean_html(str(j.get("description") or "")),
                comp_min=_int(val.get("minValue")) if yearly else None,
                comp_max=_int(val.get("maxValue")) if yearly else None,
                comp_currency=pay.get("currency") or "",
                posted_at=parse_date(j.get("datePosted")),
                company=org.get("name", "") if isinstance(org, dict) else "",
            )


def _walk(data) -> Iterator[dict]:
    if isinstance(data, list):
        for x in data:
            yield from _walk(x)
    elif isinstance(data, dict):
        if "JobPosting" in _list(data.get("@type")):
            yield data
        for k in ("@graph", "itemListElement", "item"):
            yield from _walk(data.get(k))


def _rss(root) -> Iterator[Posting]:
    for item in root.iter("item"):
        get = lambda tag, item=item: (item.findtext(tag) or "").strip()  # noqa: E731
        if get("title") and get("link"):
            yield Posting(
                external_id=get("guid") or get("link"),
                title=get("title"),
                url=get("link"),
                location=next((e.text.strip() for e in item if "location" in e.tag.lower() and e.text), ""),
                description=clean_html(get("description")),
                posted_at=parse_date(get("pubDate")),
            )


def _list(v) -> list:
    return v if isinstance(v, list) else [] if v is None else [v]


def _int(v) -> int | None:
    try:
        return int(float(v)) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


CONNECTORS: dict[str, Callable[[Fetcher, Board], Iterator[Posting]]] = {
    "greenhouse": greenhouse,
    "lever": lever,
    "ashby": ashby,
    "smartrecruiters": smartrecruiters,
    "workday": workday,
    "eightfold": eightfold,
    "icims": structured_site,
    "taleo": structured_site,
    "custom": structured_site,
}
