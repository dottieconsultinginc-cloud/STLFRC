from stlfrc.geocode import Geocoder


def test_census_then_nominatim_with_bbox_and_cache(db):
    seen = []

    def fetch(url, ua):
        seen.append(url)
        if "census.gov" in url:
            # First match is out of the area (wrong state) and must be ignored
            return {"result": {"addressMatches": [
                {"coordinates": {"x": -95.0, "y": 40.0}, "matchedAddress": "elsewhere"},
                {"coordinates": {"x": -90.25, "y": 38.60}, "matchedAddress": "3600 GRAVOIS AVE, ST LOUIS, MO"},
            ]}}
        return [{"lat": "38.49", "lon": "-90.31", "display_name": "Lemay Ferry Rd"}]

    g = Geocoder(db, fetch=fetch)
    r = g.geocode("3600 Gravois Ave", "City of St. Louis")
    assert (r.lat, r.lon) == (38.60, -90.25)
    # County with no city name -> goes to Nominatim
    r2 = g.geocode("4500 Lemay Ferry Rd", "St. Louis County")
    assert r2.lat == 38.49 and "nominatim" in seen[-1]
    n = len(seen)
    assert g.geocode("3600 Gravois Ave", "City of St. Louis").lat == 38.60
    assert len(seen) == n  # served from cache


def test_network_failure_returns_none_and_is_not_cached(db):
    def boom(url, ua):
        raise OSError("down")

    g = Geocoder(db, fetch=boom)
    assert g.geocode("1 Main St", "City of St. Louis") is None
    assert db.geocache_get("1 main st|st. louis|city of st. louis") is None
