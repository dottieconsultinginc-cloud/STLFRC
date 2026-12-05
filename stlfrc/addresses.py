"""Pull an address, units and incident type out of a dispatch transcript.

Two extractors share one interface:
- RegexExtractor: free, runs locally, handles "1234 Gravois" style addresses.
- ClaudeExtractor: optional, more accurate (fixes Whisper's spelling of street
  names, handles intersections). Used when ANTHROPIC_API_KEY is set; falls
  back to the regex extractor on any error.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field

log = logging.getLogger("stlfrc")

SUFFIXES = (
    "street|st|avenue|ave|road|rd|drive|dr|lane|ln|boulevard|blvd|court|ct|place|pl|way|"
    "parkway|pkwy|terrace|ter|circle|cir|trail|trl|highway|hwy|pike|plaza|square|sq"
)
# Words that end a street name when there is no suffix ("1234 Gravois for a house fire")
STOP_WORDS = {
    "for", "on", "with", "in", "at", "and", "the", "a", "an", "reference", "ref", "report",
    "reports", "of", "house", "structure", "fire", "smoke", "alarm", "car", "vehicle", "unit",
    "apartment", "apt", "building", "residence", "caller", "engine", "ladder", "medic", "squad",
    "respond", "responding", "box", "cross", "between", "near", "off", "is", "are", "go", "going",
    "time", "out", "showing", "side", "your", "you", "we", "they", "one", "two", "three",
    "commercial", "residential", "possible", "working", "odor", "gas", "leak", "assist",
}
DIRS = r"(?:north|south|east|west|n|s|e|w)\.?"

_ADDR_SUFFIX = re.compile(
    rf"\b(\d{{1,5}})\s+((?:{DIRS}\s+)?(?:\d{{1,3}}(?:st|nd|rd|th)|[a-z]+)(?:\s+[a-z]+){{0,3}}?)\s+({SUFFIXES})\b",
    re.IGNORECASE,
)
_ADDR_CUE = re.compile(
    rf"\b(?:to|at|address(?:\s+is)?|of)\s+(\d{{1,5}})\s+((?:{DIRS}\s+)?[a-z]+(?:\s+[a-z]+){{0,2}})",
    re.IGNORECASE,
)

UNIT_TYPES = (
    "engine|ladder|truck|squad|rescue|medic|battalion|chief|tanker|tender|brush|quint|"
    "pumper|tower|snorkel|canteen|rehab|hazmat|air"
)
_UNIT = re.compile(rf"\b({UNIT_TYPES})\s*(\d{{1,4}})\b", re.IGNORECASE)

# Ordered: first match wins
INCIDENT_TYPES = [
    ("Structure fire", r"\b(structure|house|building|apartment|commercial|residential|dwelling|garage|attic|basement|kitchen) fire\b|\bfire in the (house|building|basement|attic)\b"),
    ("Vehicle fire", r"\b(vehicle|car|truck|auto|bus) fire\b"),
    ("Brush/grass fire", r"\b(brush|grass|field|woods|mulch|wildland) fire\b"),
    ("Gas leak", r"\bgas (leak|odor|smell|line)\b|\bodor of gas\b"),
    ("Smoke investigation", r"\b(smoke|odor) (investigation|in the)\b|\bsmell of smoke\b"),
    ("Fire alarm", r"\b(fire|smoke|commercial|residential|automatic) alarm\b|\balarm (activation|sounding)\b"),
    ("Hazmat", r"\bhaz ?mat\b|\bhazardous materials?\b|\bspill\b"),
    ("Rescue", r"\b(water|high angle|confined space|trench|elevator) rescue\b|\bentrapment\b|\btrapped\b"),
    ("Crash", r"\b(crash|accident|collision|mva|mvc|rollover)\b"),
    ("Fire", r"\bfire\b"),
]
_TYPES = [(name, re.compile(p, re.IGNORECASE)) for name, p in INCIDENT_TYPES]

# Municipalities and places across the three areas, used to help the geocoder.
MUNICIPALITIES = [
    # St. Louis County
    "Affton", "Ballwin", "Bel-Nor", "Bel-Ridge", "Bellefontaine Neighbors", "Berkeley",
    "Black Jack", "Brentwood", "Bridgeton", "Chesterfield", "Clayton", "Concord",
    "Crestwood", "Creve Coeur", "Des Peres", "Ellisville", "Eureka", "Fenton", "Ferguson",
    "Florissant", "Frontenac", "Glendale", "Hazelwood", "Jennings", "Kirkwood", "Ladue",
    "Lemay", "Manchester", "Maplewood", "Maryland Heights", "Mehlville", "Normandy",
    "Oakville", "Olivette", "Overland", "Pacific", "Richmond Heights", "Rock Hill",
    "Shrewsbury", "Spanish Lake", "St. Ann", "St. John", "Sunset Hills", "Town and Country",
    "University City", "Valley Park", "Webster Groves", "Wildwood", "Woodson Terrace",
    # Jefferson County
    "Arnold", "Barnhart", "Byrnes Mill", "Cedar Hill", "Crystal City", "De Soto",
    "Festus", "Herculaneum", "High Ridge", "Hillsboro", "House Springs", "Imperial",
    "Pevely", "Murphy", "Antonia", "Dittmer", "Hematite", "Kimmswick",
]
_MUNI = re.compile(r"\b(" + "|".join(re.escape(m) for m in MUNICIPALITIES) + r")\b", re.IGNORECASE)


@dataclass
class Extracted:
    address: str | None = None
    municipality: str | None = None
    units: set[str] = field(default_factory=set)
    incident_type: str | None = None


def _clean_street(words: str) -> str | None:
    out = []
    for w in words.split():
        if w.lower() in STOP_WORDS:
            break
        out.append(w)
    return " ".join(out) if out else None


def _title(s: str) -> str:
    return " ".join(w if w[:1].isdigit() else w.capitalize() for w in s.split())


def find_units(text: str) -> set[str]:
    return {f"{t.upper()} {n}" for t, n in _UNIT.findall(text)}


def find_type(text: str) -> str | None:
    for name, pat in _TYPES:
        if pat.search(text):
            return name
    return None


class RegexExtractor:
    def extract(self, text: str, area: str = "") -> Extracted:
        ex = Extracted(units=find_units(text), incident_type=find_type(text))
        m = _MUNI.search(text)
        if m:
            ex.municipality = next(x for x in MUNICIPALITIES if x.lower() == m.group(1).lower())
        unit_numbers = {u.split()[-1] for u in ex.units}

        for m in _ADDR_SUFFIX.finditer(text):
            num, street, suffix = m.groups()
            street = _clean_street(street)
            if street and num not in unit_numbers:
                ex.address = _title(f"{num} {street} {suffix}")
                return ex
        for m in _ADDR_CUE.finditer(text):
            num, street = m.groups()
            street = _clean_street(street)
            if street and num not in unit_numbers and not street.isdigit():
                ex.address = _title(f"{num} {street}")
                return ex
        return ex


CLAUDE_SCHEMA = {
    "type": "object",
    "properties": {
        "address": {
            "type": ["string", "null"],
            "description": "Street address or intersection, e.g. '1234 Gravois Rd' or 'Gravois Rd & Lindbergh Blvd'. Null if none.",
        },
        "municipality": {"type": ["string", "null"]},
        "units": {"type": "array", "items": {"type": "string"}},
        "incident_type": {"type": ["string", "null"]},
    },
    "required": ["address", "municipality", "units", "incident_type"],
    "additionalProperties": False,
}

CLAUDE_SYSTEM = (
    "You read machine transcripts of fire dispatch radio in the St. Louis, Missouri area "
    "(St. Louis County, City of St. Louis, Jefferson County). Extract the incident location "
    "being dispatched or discussed. The transcript comes from speech recognition, so street "
    "names may be misspelled; correct them to the real local street name when you are "
    "confident (e.g. 'gravy oh' -> 'Gravois', 'lindberg' -> 'Lindbergh'). Only return an "
    "address that is actually stated; never guess a house number. Units look like 'ENGINE 1712'. "
    "incident_type is a short label such as 'Structure fire', 'Vehicle fire', 'Fire alarm', "
    "'Gas leak', 'Brush/grass fire', 'Crash', 'Rescue', or null."
)


class ClaudeExtractor:
    """Address extraction with Claude. Needs `pip install anthropic` and ANTHROPIC_API_KEY."""

    def __init__(self, model: str = "claude-opus-5-5"):
        import anthropic

        self.anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.model = model
        self.fallback = RegexExtractor()

    def extract(self, text: str, area: str = "") -> Extracted:
        base = self.fallback.extract(text, area)
        if len(text.split()) < 3:
            return base
        try:
            resp = self.client.beta.messages.create(
                model=self.model,
                max_tokens=1024,
                system=CLAUDE_SYSTEM,
                messages=[{"role": "user", "content": f"Area: {area}\nTranscript: {text}"}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": CLAUDE_SCHEMA}},
                # If the request is declined, retry on the model Anthropic recommends.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except self.anthropic.APIError:
            log.exception("Claude address extraction failed; using regex result")
            return base
        if resp.stop_reason != "end_turn":
            return base
        try:
            data = json.loads(next(b.text for b in resp.content if b.type == "text"))
        except (StopIteration, json.JSONDecodeError):
            return base
        return Extracted(
            address=data.get("address") or base.address,
            municipality=data.get("municipality") or base.municipality,
            units={u.upper() for u in data.get("units") or []} | base.units,
            incident_type=data.get("incident_type") or base.incident_type,
        )
