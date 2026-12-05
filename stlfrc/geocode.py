"""Turn a transcribed address into map coordinates.

Providers (both free, no API key):
- U.S. Census geocoder: good for "number + street + city".
- OpenStreetMap Nominatim: handles missing city names, limited to the area's
  bounding box. Its usage policy allows ~1 request/second; results are cached.
Every result must fall inside the area's bounding box, so "Main St" can't land
in another state.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

log = logging.getLogger("stlfrc")

# (south, west, north, east), padded a little
AREAS = {
    "City of St. Louis": {"bbox": (38.53, -90.33, 38.78, -90.16), "city": "St. Louis"},
    "St. Louis County": {"bbox": (38.38, -90.75, 38.91, -90.11), "city": ""},
    "Jefferson County": {"bbox": (38.04, -90.80, 38.53, -90.24), "city": ""},
}
DEFAULT_BBOX = (38.04, -90.80, 38.91, -90.11)  # whole metro covered by this project


@dataclass
class GeoResult:
    lat: float
    lon: float
    matched: str


def _inside(bbox, lat, lon) -> bool:
    s, w, n, e = bbox
    return s <= lat <= n and w <= lon <= e


def _get_json(url: str, user_agent: str, timeout: float = 10.0):
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


class Geocoder:
    def __init__(self, db=None, user_agent: str = "STLFRC fire canteen alerts", fetch=_get_json):
        self.db = db
        self.user_agent = user_agent
        self.fetch = fetch
        self._last_nominatim = 0.0

    def geocode(self, address: str, area: str, municipality: str | None = None) -> GeoResult | None:
        if not address:
            return None
        info = AREAS.get(area, {"bbox": DEFAULT_BBOX, "city": ""})
        bbox = info["bbox"]
        city = municipality or info["city"]
        key = f"{address}|{city}|{area}".lower()
        if self.db:
            hit = self.db.geocache_get(key)
            if hit:
                return GeoResult(hit["lat"], hit["lon"], hit["matched"]) if hit["lat"] is not None else None

        result = None
        try:
            if city and "&" not in address and " and " not in address.lower():
                result = self._census(f"{address}, {city}, MO", bbox)
            if result is None:
                q = f"{address}, {city + ', ' if city else ''}MO"
                result = self._nominatim(q, bbox)
        except Exception:  # network errors shouldn't stop alerts
            log.exception("Geocoding failed for %r", address)
            return None  # don't cache failures caused by outages

        if self.db:
            self.db.geocache_put(key, result.lat if result else None, result.lon if result else None,
                                 result.matched if result else None)
        return result

    def _census(self, oneline: str, bbox) -> GeoResult | None:
        url = "https://geocoding.census.gov/geocoder/locations/onelineaddress?" + urllib.parse.urlencode(
            {"address": oneline, "benchmark": "Public_AR_Current", "format": "json"}
        )
        data = self.fetch(url, self.user_agent)
        for m in data.get("result", {}).get("addressMatches", []):
            lat, lon = m["coordinates"]["y"], m["coordinates"]["x"]
            if _inside(bbox, lat, lon):
                return GeoResult(lat, lon, m.get("matchedAddress", oneline))
        return None

    def _nominatim(self, q: str, bbox) -> GeoResult | None:
        wait = 1.1 - (time.monotonic() - self._last_nominatim)
        if wait > 0:
            time.sleep(wait)
        self._last_nominatim = time.monotonic()
        s, w, n, e = bbox
        url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
            {"q": q, "format": "jsonv2", "limit": 3, "countrycodes": "us",
             "viewbox": f"{w},{n},{e},{s}", "bounded": 1}
        )
        for m in self.fetch(url, self.user_agent):
            lat, lon = float(m["lat"]), float(m["lon"])
            if _inside(bbox, lat, lon):
                return GeoResult(lat, lon, m.get("display_name", q))
        return None


def distance_m(lat1, lon1, lat2, lon2) -> float:
    from math import asin, cos, radians, sin, sqrt

    dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * 6371000 * asin(sqrt(a))
