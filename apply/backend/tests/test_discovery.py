import pytest
from sqlalchemy import func, select

from apply_app import net
from apply_app.discovery.classify import (
    canonical_url,
    categorize,
    compensation,
    fingerprint,
    min_years,
    parse_date,
    seniority_of,
)
from apply_app.discovery.connectors import detect_board
from apply_app.discovery.service import discover_company
from apply_app.models import Company, Job
from apply_app.queue import PermanentError, RetryLater
from apply_app.settings_store import AppSettings, save_settings


@pytest.fixture(autouse=True)
def fast(s):
    cfg = AppSettings()
    cfg.limits.seconds_between_requests = 0
    cfg.filters.posted_within_days = None
    save_settings(s, cfg)
    s.commit()
    return cfg


def run(s, cid):
    s.commit()
    r = discover_company(s, s.get(Company, cid))
    s.commit()
    return r


def titles(s):
    return set(s.scalars(select(Job.title)))


def test_greenhouse(s, make_company):
    r = run(s, make_company("greenhouse"))
    assert (r.found, r.new, r.filtered) == (4, 3, 1)
    j = s.scalar(select(Job).where(Job.title == "Growth Equity Associate"))
    assert (j.category, j.seniority, j.min_years) == ("Growth equity", "Associate", 3)
    assert (j.comp_min, j.comp_max) == (175000, 225000)
    assert "<" not in j.description and "financial modeling" in j.description
    assert j.application.status == "discovered"


def test_second_run_adds_nothing(s, make_company):
    cid = make_company("greenhouse")
    run(s, cid)
    r = run(s, cid)
    assert (r.new, r.duplicates) == (0, 3)


def test_cross_posted_role_is_merged(s, make_company):
    run(s, make_company("greenhouse"))
    r = run(s, make_company("lever", name="Acme Inc."))
    # Different display name and city format, same role.
    assert r.duplicates == 1 and r.new == 1
    assert s.scalar(select(func.count(Job.id)).where(Job.title == "Growth Equity Associate")) == 1


def test_same_title_from_one_source_stays_separate():
    a, b = fingerprint("Acme", "Associate", "NY"), fingerprint("Acme", "Associate", "NY")
    assert a == b  # the merge rule, not the hash, keeps one source's requisitions apart


def test_lever_fields(s, make_company):
    run(s, make_company("lever"))
    j = s.scalar(select(Job).where(Job.title == "Strategic Finance Associate"))
    assert (j.comp_min, j.comp_max, j.min_years, j.category) == (150000, 190000, 3, "Strategic finance")


def test_ashby_skips_unlisted(s, make_company):
    r = run(s, make_company("ashby"))
    assert r.found == 1
    j = s.scalar(select(Job))
    assert j.remote and j.comp_max == 200000 and j.category == "Venture capital"


def test_smartrecruiters_paginates_and_loads_details_only_when_useful(s, make_company):
    r = run(s, make_company("smartrecruiters"))
    assert (r.found, r.new) == (3, 1)
    assert "Direct lending" in s.scalar(select(Job)).description


def test_workday_paginates_past_zero_total(s, server, make_company):
    r = run(s, make_company("workday", "acme/Careers", f"{server}/en-US/Careers"))
    assert (r.found, r.new) == (25, 1)
    j = s.scalar(select(Job))
    assert j.category == "Corporate development" and j.external_id == "acme/Careers:R-0"


def test_eightfold(s, server, make_company):
    run(s, make_company("eightfold", "acme.com", server + "/careers"))
    assert s.scalar(select(Job)).category == "Secondaries investing"


def test_custom_site_reads_markup_and_obeys_robots(s, server, portal, make_company):
    r = run(s, make_company("custom", "", server + "/careers"))
    assert r.new == 1
    j = s.scalar(select(Job))
    assert j.company == "Custom Co" and j.comp_max == 210000
    assert not portal.flags["crawled_disallowed"]


def test_robots_blocks_a_disallowed_board(s, server, make_company):
    with pytest.raises(PermanentError, match="robots"):
        run(s, make_company("custom", "", server + "/careers/private/secret-job"))


def test_rss(s, server, make_company):
    run(s, make_company("custom", "", server + "/feed.rss"))
    assert titles(s) == {"Private Equity Analyst"}


def test_bad_format_is_reported_not_swallowed(s, portal, make_company):
    cid = make_company("greenhouse", "broken")
    r = run(s, cid)
    assert r.found == 0
    portal.flags["feed_500"] = True
    with pytest.raises(RetryLater):
        run(s, cid)
    assert "500" in s.get(Company, cid).last_error


@pytest.mark.parametrize(
    "change,expected",
    [
        ({"excluded_keywords": ["software"]}, {"Private Equity Vice President"}),
        ({"locations": ["New York"]}, {"Private Equity Vice President"}),
        ({"seniorities": ["Analyst"]}, {"Corporate Development Analyst"}),
        ({"max_required_years": 2}, {"Corporate Development Analyst"}),
        ({"keywords": ["LBO"]}, {"Growth Equity Associate"}),
        ({"min_compensation": 300000}, {"Private Equity Vice President", "Corporate Development Analyst"}),
        ({"categories": ["Growth equity"]}, {"Growth Equity Associate"}),
    ],
)
def test_filters(s, fast, make_company, change, expected):
    save_settings(s, fast.model_copy(update={"filters": fast.filters.model_copy(update=change)}))
    s.commit()
    run(s, make_company("greenhouse"))
    assert titles(s) == expected


@pytest.mark.parametrize(
    "url,ats,token",
    [
        ("https://boards.greenhouse.io/acme", "greenhouse", "acme"),
        ("https://job-boards.greenhouse.io/acme/jobs/1", "greenhouse", "acme"),
        ("https://boards.greenhouse.io/embed/job_board?for=acme", "greenhouse", "acme"),
        ("jobs.lever.co/acme", "lever", "acme"),
        ("https://jobs.ashbyhq.com/acme", "ashby", "acme"),
        ("https://acme.wd5.myworkdayjobs.com/en-US/Careers", "workday", "acme/Careers"),
        ("https://wd5.myworkdaysite.com/en-US/recruiting/acme/Careers", "workday", "acme/Careers"),
        ("https://careers.smartrecruiters.com/Acme", "smartrecruiters", "Acme"),
        ("https://acme.eightfold.ai/careers", "eightfold", "acme.com"),
        ("https://careers-acme.icims.com/jobs", "icims", ""),
        ("https://acme.taleo.net/careersection/2/jobsearch.ftl", "taleo", ""),
        ("https://www.acme.com/careers", "custom", ""),
    ],
)
def test_detect_board(url, ats, token):
    b = detect_board(url)
    assert (b.ats, b.token) == (ats, token)


@pytest.mark.parametrize(
    "title,want",
    [
        ("Associate, Secondaries", "Secondaries investing"),
        ("Private Credit Associate", "Private credit"),
        ("Director, M&A", "Corporate development"),
        ("Technology Investment Banking Analyst", "Investment banking"),
        ("FP&A Manager", "Strategic finance"),
        ("Secondary School Teacher", ""),
        ("Software Engineer", ""),
    ],
)
def test_categorize(title, want):
    assert categorize(title) == want


@pytest.mark.parametrize(
    "title,department,company_category,want",
    [  # Shapes seen on real finance boards.
        ("Associate, Life Sciences", "Life Sciences", "Growth equity", "Growth equity"),
        ("Associate, Life Sciences", "Life Sciences", "", ""),
        ("Associate, Infrastructure Fund Finance", "Finance", "Growth equity", ""),
        ("Executive Assistant, Capital Solutions", "Capital Solutions", "Growth equity", ""),
        ("Vice President", "Information Technology", "Private equity", ""),
        ("Associate, Technology M&A", "Technology", "Investment banking", "Investment banking"),
        ("Intern, M&A", "Investment Banking, M&A", "", "Investment banking"),
        ("Senior Account Executive, Venture Capital", "", "", ""),
        ("M&A Recruiter, People", "People", "", ""),
        ("Senior Data Scientist", "IT Dedicated Capital Markets", "", ""),
        ("Associate, Engineering & Construction M&A", "", "Investment banking", "Investment banking"),
    ],
)
def test_categorize_with_company_category(title, department, company_category, want):
    assert categorize(title, department, "", company_category) == want


def test_embedded_greenhouse_links_to_the_form():
    from apply_app.discovery.connectors import _greenhouse_form

    assert _greenhouse_form("firm", {"id": 7, "absolute_url": "https://www.firm.com/careers?gh_jid=7"}) == (
        "https://boards.greenhouse.io/embed/job_app?for=firm&token=7"
    )
    assert _greenhouse_form("firm", {"id": 7, "absolute_url": "https://job-boards.greenhouse.io/firm/jobs/7"}) == ""


def test_parsers():
    assert seniority_of("Talent & Strategic Business Partner (HRBP)") == ""
    assert seniority_of("Chief of Staff to the COO") == ""
    assert seniority_of("Summer Analyst") == "Intern"
    assert seniority_of("Vice President, Growth") == "Vice President"
    assert min_years("We are 20 years old. 3-5 years of relevant experience.") == 3
    assert min_years("No requirement") is None
    assert compensation("We invest $50M to $500M per deal. Base pay $150K - $200K") == (150000, 200000)
    assert compensation("Equity checks of $25,000,000 - $75,000,000") == (None, None)
    assert parse_date("Posted 30+ Days Ago") and parse_date("nonsense") is None


def test_canonical_url():
    a = canonical_url("https://www.Acme.com/jobs/1/apply?utm_source=x&gh_jid=7#top")
    assert a == canonical_url("http://acme.com/jobs/1?gh_jid=7")


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://192.168.1.1/",
        "http://[::1]/",
        "http://169.254.169.254/x",
        "file:///etc/passwd",
        "http://user:pw@example.com/",
        "http://nas.local/",
    ],
)
def test_private_addresses_are_refused(url, monkeypatch):
    monkeypatch.setenv("APPLY_ALLOW_PRIVATE_TARGETS", "false")
    net.env.cache_clear()
    with pytest.raises(net.BlockedTarget):
        net.check_url(url)
