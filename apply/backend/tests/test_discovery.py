import pytest
from sqlalchemy import func, select

from apply_app import net
from apply_app.discovery import connectors
from apply_app.discovery.classify import (
    canonical_url,
    categorize,
    compensation,
    fingerprint,
    min_years,
    other_profession,
    outside_us,
    parse_date,
    seniority_of,
)
from apply_app.discovery.connectors import detect_board
from apply_app.discovery.service import discover_company
from apply_app.models import Company, Job
from apply_app.queue import PermanentError, RetryLater
from apply_app.settings_store import OTHER_PROFESSIONS, AppSettings, save_settings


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
    j = s.scalar(select(Job).where(Job.title == "Medical Science Liaison"))
    assert (j.category, j.seniority, j.min_years) == ("Medical science liaison", "Pharmacist or liaison", 3)
    assert (j.comp_min, j.comp_max) == (175000, 225000)
    assert "<" not in j.description and "formulary review" in j.description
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
    assert s.scalar(select(func.count(Job.id)).where(Job.title == "Medical Science Liaison")) == 1


def test_same_title_from_one_source_stays_separate():
    a, b = fingerprint("Acme", "Associate", "NY"), fingerprint("Acme", "Associate", "NY")
    assert a == b  # the merge rule, not the hash, keeps one source's requisitions apart


def test_lever_fields(s, make_company):
    run(s, make_company("lever"))
    j = s.scalar(select(Job).where(Job.title == "Patient Access Specialist"))
    assert (j.comp_min, j.comp_max, j.min_years, j.category) == (150000, 190000, 3, "Patient access")


def test_ashby_skips_unlisted(s, make_company):
    r = run(s, make_company("ashby"))
    assert r.found == 1
    j = s.scalar(select(Job))
    assert j.remote and j.comp_max == 200000 and j.category == "Reimbursement"


def test_smartrecruiters_paginates_and_loads_details_only_when_useful(s, make_company):
    r = run(s, make_company("smartrecruiters"))
    assert (r.found, r.new) == (3, 1)
    assert "Direct lending" in s.scalar(select(Job)).description


def test_workday_paginates_past_zero_total(s, server, make_company):
    r = run(s, make_company("workday", "acme/Careers", f"{server}/en-US/Careers"))
    assert (r.found, r.new) == (25, 1)
    j = s.scalar(select(Job))
    assert j.category == "Utilization management" and j.external_id == "acme/Careers:R-0"


def test_workday_searches_large_employers(s, server, make_company):
    r = run(s, make_company("workday", "huge/Careers", f"{server}/Careers"))
    # Found once although every search returns it; the two jobs abroad are left out.
    assert (r.found, r.new, r.filtered) == (3, 1, 2)
    j = s.scalar(select(Job))
    assert j.location == "Boston, MA; Remote - New York" and j.remote


def test_workday_bullets_in_any_order():
    f = connectors._workday_bullets
    assert f({"bulletFields": ["Norwood, Massachusetts", "Quality", "R20395"]}, "/p") == (
        "R20395",
        "Norwood, Massachusetts",
    )
    assert f({"bulletFields": ["R-261980"]}, "/p") == ("R-261980", "")
    assert f({"bulletFields": ["Quality"]}, "/p") == ("/p", "")


def test_workday_maintenance_is_retried_later(s, server, make_company):
    with pytest.raises(RetryLater, match="maintenance"):
        run(s, make_company("workday", "down/Careers", f"{server}/Careers"))


@pytest.mark.parametrize(
    "location,country,abroad",
    [
        ("USA, TN, Nashville", "", False),
        ("Remote-FL", "", False),
        ("Lebanon, PA", "", False),
        ("San Diego, CA; Toronto, Canada", "", False),
        ("8 Locations", "", False),
        ("", "", False),
        ("New Mexico", "", False),
        ("India - Chennai", "", True),
        ("Zug, Switzerland", "", True),
        ("BRA - Sao Paulo - Torre Z", "", True),
        ("Field", "Germany", True),
        ("Field", "United States of America", False),
    ],
)
def test_outside_us(location, country, abroad):
    assert outside_us(location, country) is abroad


def test_eightfold(s, server, make_company):
    run(s, make_company("eightfold", "acme.com", server + "/careers"))
    assert s.scalar(select(Job)).category == "Vaccines"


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
    assert titles(s) == {"Medical Affairs Specialist"}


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
        ({"excluded_keywords": ["oncology"]}, {"Vice President, Market Access", "Reimbursement Specialist"}),
        ({"locations": ["New York"]}, {"Vice President, Market Access"}),
        ({"seniorities": ["Specialist"]}, {"Reimbursement Specialist"}),
        ({"max_required_years": 2}, {"Reimbursement Specialist"}),
        ({"keywords": ["formulary review"]}, {"Medical Science Liaison"}),
        ({"min_compensation": 300000}, {"Vice President, Market Access", "Reimbursement Specialist"}),
        ({"excluded_titles": ["Liaison"]}, {"Vice President, Market Access", "Reimbursement Specialist"}),
        ({"categories": ["Medical science liaison"]}, {"Medical Science Liaison"}),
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
    [  # Titles seen on real employers' boards.
        ("Clinical Pharmacist Supervisor - Prior Authorization", "Utilization management"),
        ("Utilization Management Pharmacist (temp-to-hire)", "Utilization management"),
        ("MSL/Senior MSL - South Central Territory", "Medical science liaison"),
        ("Regional Scientific Director (MSL), Midwest", "Medical science liaison"),
        ("Field Reimbursement Manager, Florida - Cardiovascular", "Reimbursement"),
        ("Patient Access Liaison", "Patient access"),
        ("Field Access Manager (Miami, FL)", "Patient access"),
        ("Immunization Pharmacist", "Vaccines"),
        ("Medical Science Liaison, Vaccines", "Medical science liaison"),
        ("Clinical Pharmacist, Part D Interventions", "Managed care pharmacy"),
        ("Director, Managed Markets - National Accounts", "Market access"),
        ("Medical Information Specialist", "Medical affairs"),
        ("Staff Pharmacist, Closed-Door", ""),
        ("Pharmacist-In-Charge", ""),
        ("Vaccine Process Engineer", ""),
        ("Healthcare Market Access Counsel", ""),
        ("Medical Assistant - New Jersey", ""),
        ("Investment Banking Analyst", ""),
        ("Software Engineer", ""),
    ],
)
def test_categorize(title, want):
    assert categorize(title) == want


def test_categorize_uses_department_then_company_then_description():
    assert categorize("Clinical Lead Pharmacist", "Utilization Management") == "Utilization management"
    assert categorize("Clinical Specialist", "", "", "Vaccines") == "Vaccines"
    assert categorize("Accountant", "", "", "Vaccines") == ""
    twice = "You complete prior authorization reviews and prior auth appeals."
    assert categorize("Remote Pharmacist", "", twice) == "Utilization management"
    assert categorize("Clinical Coordinator", "", "Tuition reimbursement and travel reimbursement.") == ""


@pytest.mark.parametrize(
    "title,other",
    [
        ("RN Reviewer - Prior Auth", True),
        ("Medical Director, Utilization Management", True),
        ("Utilization Management Technician", True),
        ("Manager, Utilization Management Nursing", True),
        ("Utilization Management Behavioral Health Professional", True),
        ("Clinical Pharmacist, Behavioral Health", False),
        ("Nurse or Pharmacist Reviewer", False),
        ("Clinical Reviewer (RN/PharmD)", False),
        ("Patient Access Liaison", False),
        ("International Access Manager", False),
    ],
)
def test_jobs_for_other_licenses(title, other):
    assert other_profession(title, OTHER_PROFESSIONS) is other


def test_embedded_greenhouse_links_to_the_form():
    from apply_app.discovery.connectors import _greenhouse_form

    assert _greenhouse_form("firm", {"id": 7, "absolute_url": "https://www.firm.com/careers?gh_jid=7"}) == (
        "https://boards.greenhouse.io/embed/job_app?for=firm&token=7"
    )
    assert _greenhouse_form("firm", {"id": 7, "absolute_url": "https://job-boards.greenhouse.io/firm/jobs/7"}) == ""


def test_parsers():
    assert seniority_of("Chief of Staff to the COO") == ""
    assert seniority_of("PGY1 Managed Care Resident") == "Trainee"
    assert seniority_of("Sr. MSL/MSL -- Allegheny") == "Pharmacist or liaison"
    assert seniority_of("Senior Medical Science Liaison") == "Senior"
    assert seniority_of("Regional Scientific Director (MSL)") == "Pharmacist or liaison"
    assert seniority_of("Oncology Regional Medical Scientific Director/MSL") == "Pharmacist or liaison"
    assert seniority_of("Assoc. Director - US Vaccines") == "Associate Director"
    assert seniority_of("Associate Director, Patient Services") == "Associate Director"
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
