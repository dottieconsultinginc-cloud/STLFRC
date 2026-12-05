"""Group radio calls into incidents and decide when GroupMe should hear about them.

A dispatch with an address starts an incident. Later calls join it when they:
1. geocode to within 250 m of it, or
2. give the same address, or
3. (no address) mention a unit assigned to it, or
4. (no address) come on the same talkgroup within 15 minutes.
A canteen request or other alert-worthy call that can't be linked still
creates an incident ("location unknown") so it is never dropped.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from .addresses import Extracted
from .geocode import distance_m
from .matcher import Match

log = logging.getLogger("stlfrc")

LEVEL_NAMES = {0: "Activity", 1: "Dispatch", 2: "Working incident", 3: "Multiple alarm"}
GENERIC_TYPES = {None, "", "Fire", "Fire dispatch", "Unknown"}
SAME_PLACE_M = 250
SAME_TALKGROUP_S = 15 * 60


@dataclass
class CallInfo:
    call_id: int
    system: str
    area: str
    talkgroup: int
    tg_name: str
    start_time: float
    text: str


@dataclass
class Outcome:
    incident: dict | None
    created: bool = False
    alert: bool = False
    update: bool = False  # True if GroupMe already heard about this incident
    reasons: list[str] = field(default_factory=list)


class IncidentEngine:
    def __init__(self, db, geocoder, extractor, alert_min_level: int = 2, active_hours: float = 3.0):
        self.db = db
        self.geocoder = geocoder
        self.extractor = extractor
        self.alert_min_level = alert_min_level
        self.active_seconds = active_hours * 3600
        self.recent_tg: dict[tuple[str, int], tuple[int, float]] = {}  # (system, tg) -> (incident, time)

    def handle(self, call: CallInfo, matches: list[Match]) -> Outcome:
        ex: Extracted = self.extractor.extract(call.text, call.area)
        level = max([m.level for m in matches], default=0)
        flags = {m.flag for m in matches if m.flag}
        if ex.address:
            level = max(level, 1)

        geo = self.geocoder.geocode(ex.address, call.area, ex.municipality) if ex.address else None
        active = [i for i in self.db.incidents_since(call.start_time - self.active_seconds)
                  if i["system"] == call.system]

        inc = self._find(call, ex, geo, active)
        if inc is None and not (ex.address or level >= self.alert_min_level or flags):
            return Outcome(None)  # routine traffic with no location: keep the call, no incident

        created = inc is None
        if created:
            inc_id = self.db.create_incident(
                system=call.system, area=call.area, address=ex.address, municipality=ex.municipality,
                lat=geo.lat if geo else None, lon=geo.lon if geo else None,
                type=ex.incident_type or "Fire dispatch", level=max(level, 1), flags=flags,
                units=ex.units, first_time=call.start_time, last_time=call.start_time,
            )
        else:
            inc_id = inc["id"]
            upd = {
                "last_time": max(inc["last_time"], call.start_time),
                "level": max(inc["level"], level),
                "flags": set(inc["flags"]) | flags,
                "units": set(inc["units"]) | ex.units,
            }
            if inc["type"] in GENERIC_TYPES and ex.incident_type:
                upd["type"] = ex.incident_type
            if not inc["address"] and ex.address:
                upd.update(address=ex.address, municipality=ex.municipality)
            if inc["lat"] is None and geo:
                upd.update(lat=geo.lat, lon=geo.lon)
            self.db.update_incident(inc_id, **upd)

        self.db.set_call_incident(call.call_id, inc_id)
        self.recent_tg[(call.system, call.talkgroup)] = (inc_id, call.start_time)
        inc = self.db.get_incident(inc_id)

        already_alerted = bool(inc["alerted_level"] or inc["alerted_flags"])
        reasons = []
        new_flags = set(inc["flags"]) - set(inc["alerted_flags"])
        if new_flags:
            reasons += sorted(new_flags)
        if inc["level"] >= self.alert_min_level and inc["level"] > inc["alerted_level"]:
            reasons.append(LEVEL_NAMES.get(inc["level"], "Incident"))
        if reasons:
            self.db.update_incident(inc_id, alerted_level=max(inc["level"], inc["alerted_level"]),
                                    alerted_flags=set(inc["flags"]))
        return Outcome(inc, created=created, alert=bool(reasons), update=already_alerted, reasons=reasons)

    def _find(self, call: CallInfo, ex: Extracted, geo, active: list[dict]) -> dict | None:
        if geo:
            near = [(distance_m(geo.lat, geo.lon, i["lat"], i["lon"]), i) for i in active if i["lat"] is not None]
            near = [x for x in near if x[0] <= SAME_PLACE_M]
            if near:
                return min(near, key=lambda x: x[0])[1]
        if ex.address:
            key = ex.address.lower()
            for i in active:
                if (i["address"] or "").lower() == key:
                    return i
            return None  # a new address is a new incident
        if ex.units:
            for i in active:  # newest first
                if ex.units & set(i["units"]):
                    return i
        recent = self.recent_tg.get((call.system, call.talkgroup))
        if recent and call.start_time - recent[1] <= SAME_TALKGROUP_S:
            for i in active:
                if i["id"] == recent[0]:
                    return i
        return None


def headline(inc: dict) -> str:
    flags = set(inc["flags"])
    if "canteen" in flags:
        return "☕ CANTEEN REQUESTED"
    if "rehab" in flags:
        return "☕ REHAB REQUESTED"
    if inc["level"] >= 3:
        return "🚨 MULTIPLE ALARM"
    if inc["level"] >= 2:
        return "🔥 WORKING INCIDENT"
    return "🚒 DISPATCH"


def format_alert(inc: dict, call: CallInfo, base_url: str = "", update: bool = False) -> str:
    when = datetime.fromtimestamp(call.start_time).strftime("%H:%M")
    where = inc["address"] or "Location unknown"
    if inc.get("municipality"):
        where += f", {inc['municipality']}"
    lines = [
        f"{'UPDATE: ' if update else ''}{headline(inc)} – {inc['type']}",
        f"📍 {where} ({inc['area']})",
        f"{call.tg_name} {when}: \"{call.text}\"",
    ]
    if base_url:
        lines.append(f"Map: {base_url}/?i={inc['id']}")
    lines.append("(Auto-transcribed – listen before responding)")
    return "\n".join(lines)
