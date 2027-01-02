import pytest

from apply_app.discovery.classify import compensation, min_years
from apply_app.discovery.places import license_states, location_matches, remote_states, states_in

WANTED = ["Sacramento", "Bay Area", "Los Angeles", "New York City", "San Diego"]


@pytest.mark.parametrize(
    "location,match",
    [
        ("South San Francisco, California", True),
        ("Foster City, CA", True),
        ("Rancho Cordova, CA", True),
        ("USA - California - Thousand Oaks", True),
        ("New York, NY", True),
        ("US - New York - New York City", True),
        ("Los Angeles, CA, New York, NY", True),
        ("US - New York - Albany", False),
        ("Albany, New York", False),
        ("Glendale, AZ", False),
        ("Richmond, VA", False),
        ("Lincoln, Nebraska", False),
        ("New Orleans, LA", False),
        ("Boston, MA; San Diego, CA", True),
        ("", False),
    ],
)
def test_areas(location, match):
    assert location_matches(WANTED, location) is match


def test_other_cities_still_match_by_name():
    assert location_matches(["Denver, CO"], "Denver, Colorado") and not location_matches(["Denver"], "Boston, MA")


@pytest.mark.parametrize(
    "location,states",
    [
        ("Remote-FL", {"FL"}),
        ("Remote-FL; Remote-MO", {"FL", "MO"}),
        ("Remote Nationwide", set()),
        ("United States Work at Home; Bloomington, MN", set()),
        ("USA - REMOTE - REMOTE; USA - Oregon - Portland", set()),
        ("Boston, MA", set()),
    ],
)
def test_remote_states(location, states):
    assert remote_states(location) == states


def test_states():
    assert states_in("West Virginia") == {"WV"}
    assert states_in("USA, TN, Nashville") == {"TN"}
    assert states_in("OR similar experience IN a clinic") == set()


@pytest.mark.parametrize(
    "text,states",
    [
        ("Active, unrestricted Pharmacist license in the state of Texas", {"TX"}),
        ("Current pharmacist license in California or New York.", {"CA", "NY"}),
        ("Pharmacist license in any state. We have offices in Texas.", set()),
        ("Unrestricted pharmacist license in your state of residence, such as Ohio", set()),
        ("Driver's license valid in Texas", set()),
    ],
)
def test_license_states(text, states):
    assert license_states(text) == states


def test_hourly_pay_becomes_full_time_pay():
    assert compensation("The hourly range is $65.00 - $85.50.") == (135200, 177840)
    assert compensation("Pay: $60/hr to $75/hr") == (124800, 156000)
    assert compensation("$60.00 - $90.00 This range represents the base hourly rate") == (124800, 187200)
    assert compensation("$101,970.00 - $203,940.00") == (101970, 203940)
    assert compensation("Save $20 - $30 on meals") == (None, None)
    assert compensation("We grew from $50 to $75M with hourly staff") == (None, None)
    assert compensation("range is $129,096- to $211,248") == (129096, 211248)
    assert compensation("Salary Range 156,998.40USD -212,409.60 USD") == (156998, 212409)
    assert compensation("$146.250,00 - $211.250,00") == (146250, 211250)


def test_only_required_years_count():
    assert min_years("Required Qualifications\n5 or more years of experience in pharmacy") == 5
    assert min_years("Required Qualifications\nPharmD\nPreferred Qualifications\n3+ years of experience") is None
    assert min_years("Preferred Skills\n9 years of experience\nMinimum Requirements\n2 years of experience") == 2
