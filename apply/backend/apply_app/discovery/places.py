"""US states and metropolitan areas named in postings."""

import re

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado", "CT": "Connecticut",
    "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska",
    "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "PR": "Puerto Rico", "RI": "Rhode Island",
    "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}  # fmt: skip
_BY_NAME = {v.lower(): k for k, v in STATES.items()}
# Longest first, so that "West Virginia" is not read as Virginia.
_NAME = re.compile(rf"\b({'|'.join(sorted(STATES.values(), key=len, reverse=True))})\b", re.I)
_CODES = "|".join(STATES)
# At the start of a line a code needs punctuation after it: "OR - Portland", not "OR similar experience".
_CODE = re.compile(rf"(?:[;,(-]|\bin )\s*({_CODES})\b(?!')|^\s*({_CODES})(?=\s*(?:[-,;]|$))", re.M)


def states_in(text: str) -> set[str]:
    return {_BY_NAME[m.lower()] for m in _NAME.findall(text)} | {a or b for a, b in _CODE.findall(text)}


# state, then places that count as the area. The state must be named too: there is a Glendale in Arizona.
_AREAS = {
    "bay area": ("CA", "San Francisco|Bay Area|Northern California|Oakland|San Jose|San Mateo|Redwood City|Foster City|Palo Alto|Menlo Park|Mountain View|Sunnyvale|Santa Clara|Cupertino|Fremont|Hayward|Newark|Berkeley|Emeryville|Alameda|Burlingame|San Bruno|San Carlos|Brisbane|Pleasanton|Dublin|San Ramon|Walnut Creek|Concord|Richmond|San Rafael|Novato|Vallejo"),
    "sacramento": ("CA", "Sacramento|Northern California|Rancho Cordova|Roseville|Rocklin|Folsom|Elk Grove|Davis|Woodland|Citrus Heights|El Dorado Hills|Lincoln"),
    "los angeles": ("CA", "Los Angeles|Southern California|Burbank|Glendale|Pasadena|Long Beach|Santa Monica|Culver City|El Segundo|Torrance|Woodland Hills|Van Nuys|Thousand Oaks|Cerritos|Inglewood|Monterey Park|Downey"),
    "san diego": ("CA", "San Diego|Southern California|La Jolla|Carlsbad|Oceanside|Chula Vista|Escondido|Poway|Encinitas"),
    "new york": ("NY", r"New York,? (?:NY|New York)|(?<!, )(?<!upstate )New York(?! state)(?! - (?!New York|Remote|Manhattan|Brooklyn|Queens|Bronx)\w)|NYC|Flushing|Manhattan|Brooklyn|Queens|Bronx|Staten Island|Long Island"),
}  # fmt: skip
_ALIASES = {
    "san francisco": "bay area", "sf": "bay area", "san francisco bay area": "bay area", "sf bay area": "bay area",
    "la": "los angeles", "nyc": "new york", "new york city": "new york", "greater sacramento": "sacramento",
}  # fmt: skip


def location_matches(wanted: list[str], location: str) -> bool:
    """True when the location is one of the wanted cities, or a suburb of one. No wanted cities: everything matches."""
    if not wanted:
        return True
    states = states_in(location) | ({"NY"} if "NYC" in location else set())
    for w in wanted:
        name = w.split(",")[0].strip()
        key = _ALIASES.get(name.lower(), name.lower())
        if key in _AREAS:
            state, places = _AREAS[key]
            if re.search(rf"\b({places})\b", location, re.I) and (state in states or not states):
                return True
        elif name and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", location, re.I):
            return True
    return False


_ANYWHERE = re.compile(r"remote|work (at|from) home|nationwide|virtual|anywhere", re.I)


def remote_states(location: str) -> set[str]:
    """States a remote job is tied to: "Remote-FL" gives FL. Empty when it is open to the whole country."""
    tied: set[str] = set()
    for part in re.split(r"[;|]", location):
        if _ANYWHERE.search(part):
            here = states_in(part)
            if not here:
                return set()
            tied |= here
    return tied


_LICENSE = re.compile(r"[^.;\n]*\blicen[sc](?:e|ed|ure)\b[^.;\n]*", re.I)
_ANY_STATE = re.compile(
    r"\b(any|one|at least one|multiple|other|your|home|resident|respective) (us |u\.s\. )?states?\b|state (of (residence|practice|employment)|in which|where)|multi-?state|obtain|reciproc",
    re.I,
)


def license_states(description: str) -> set[str]:
    """States whose pharmacist license a posting asks for by name."""
    found: set[str] = set()
    for sentence in _LICENSE.findall(description):
        if re.search(r"pharmac|\brph\b", sentence, re.I) and not _ANY_STATE.search(sentence):
            found |= states_in(sentence)
    return found
