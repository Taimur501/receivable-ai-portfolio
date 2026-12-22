"""Version 1 business geography from https://unstats.un.org/unsd/methodology/m49/overview/."""

import json
import unicodedata
from pathlib import Path

MAPPING_VERSION = "1"
UNCLASSIFIED = "Unclassified"
REGIONS = ("EMEA", "APAC", "Americas")
SUBREGIONS = (
    "Europe",
    "DACH",
    "Other EMEA",
    "Middle East",
    "Africa",
    "North America",
    "US",
    "Central America",
    "Caribbean",
    "South America",
    "Central Asia",
    "Eastern Asia",
    "South-eastern Asia",
    "Southern Asia",
    "Australia and New Zealand",
    "Melanesia",
    "Micronesia",
    "Polynesia",
)
GEO_CHOICES = (*REGIONS, *SUBREGIONS, UNCLASSIFIED)
ALIASES = {
    "united states": "US",
    "u.s.": "US",
    "uk": "GB",
    "united kingdom": "GB",
    "netherlands": "NL",
    "czech republic": "CZ",
    "south korea": "KR",
    "north korea": "KP",
    "united arab emirates": "AE",
    "uae": "AE",
    "vietnam": "VN",
    "turkey": "TR",
    "nauru": "NR",
}


def _normalize(country):
    return " ".join(unicodedata.normalize("NFKC", country or "").casefold().split())


_ROWS = json.loads(
    (
        Path(__file__).with_name("assets") / f"country_regions_v{MAPPING_VERSION}.json"
    ).read_text(encoding="utf-8")
)
_BY_COUNTRY = {
    _normalize(key): (iso, region, subdivision)
    for iso, alpha3, name, region, subdivision in _ROWS
    for key in (iso, alpha3, name)
}


def geography(country):
    """Return inclusive filters from the recorded country or its ISO code."""
    name = _normalize(country)
    iso, region, subdivision = _BY_COUNTRY.get(
        _normalize(ALIASES.get(name, name)), ("", "", "")
    )
    if region == "Europe":
        return ("EMEA", "Europe", "DACH" if iso in {"DE", "AT", "CH"} else "Other EMEA")
    if region == "Africa" or (region == "Asia" and subdivision == "Western Asia"):
        return ("EMEA", "Other EMEA", "Africa" if region == "Africa" else "Middle East")
    if region == "Americas":
        if iso == "US":
            return ("Americas", "North America", "US")
        if subdivision in {"Caribbean", "Central America"}:
            return ("Americas", "North America", subdivision)
        return (
            "Americas",
            "South America" if subdivision == "South America" else "North America",
        )
    if region in {"Asia", "Oceania"}:
        return ("APAC", subdivision) if subdivision else ("APAC",)
    return (UNCLASSIFIED,)


def exclusive_group(country, level):
    path = geography(country)
    if level == "region":
        return path[0]
    if path == ("Americas", "North America"):
        return "Other North America"
    return path[-1]
