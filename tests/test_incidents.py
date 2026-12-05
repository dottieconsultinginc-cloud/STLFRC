import time

from conftest import FakeGeocoder

from stlfrc.addresses import RegexExtractor
from stlfrc.incidents import CallInfo, IncidentEngine, format_alert
from stlfrc.matcher import find_matches

T0 = time.time()


def run(engine, db, cfg, text, tg=54755, minutes=0, system="slater"):
    cid = db.add_call(system=system, area="St. Louis County", talkgroup=tg, tg_name="South Fire", start_time=T0 + minutes * 60,
                      length=5, transcript=text)
    call = CallInfo(cid, system, "St. Louis County", tg, "South Fire", T0 + minutes * 60, text)
    return engine.handle(call, find_matches(text, tg, cfg.rules)), call


def make(db, places=None):
    geo = FakeGeocoder(places or {"4500 Lemay Ferry Road": (38.49, -90.31), "4510 Lemay Ferry Road": (38.4905, -90.3101),
                                  "1 Other Street": (38.60, -90.40)})
    return IncidentEngine(db, geo, RegexExtractor(), alert_min_level=2)


def test_dispatch_creates_incident_without_alert(db, cfg):
    eng = make(db)
    out, _ = run(eng, db, cfg, "Engine 1712 respond to 4500 Lemay Ferry Road for a house fire")
    assert out.created and not out.alert
    inc = out.incident
    assert inc["level"] == 1 and inc["type"] == "Structure fire" and inc["lat"] == 38.49
    assert "ENGINE 1712" in inc["units"]


def test_escalation_links_and_alerts_once_per_step(db, cfg):
    eng = make(db)
    first, _ = run(eng, db, cfg, "Engine 1712 respond to 4500 Lemay Ferry Road for a house fire")
    # Same unit, no address -> same incident; working fire -> alert
    o2, _ = run(eng, db, cfg, "Engine 1712 on scene, working fire", tg=54756, minutes=5)
    assert o2.incident["id"] == first.incident["id"] and o2.alert and not o2.update
    # Same talkgroup, repeat of working fire -> no new alert
    o3, _ = run(eng, db, cfg, "still a working fire on side charlie", tg=54756, minutes=7)
    assert o3.incident["id"] == first.incident["id"] and not o3.alert
    # Canteen request -> alert again, marked as an update
    o4, call = run(eng, db, cfg, "command requesting the can teen", tg=54756, minutes=20)
    assert o4.alert and o4.update and "canteen" in o4.incident["flags"]
    text = format_alert(o4.incident, call, "https://map.example", update=True)
    assert text.startswith("UPDATE: ☕ CANTEEN REQUESTED") and "https://map.example/?i=" in text


def test_nearby_address_merges_far_address_does_not(db, cfg):
    eng = make(db)
    a, _ = run(eng, db, cfg, "respond to 4500 Lemay Ferry Road house fire")
    b, _ = run(eng, db, cfg, "respond to 4510 Lemay Ferry Road for the fire", minutes=3)
    c, _ = run(eng, db, cfg, "respond to 1 Other Street for a car fire", minutes=4)
    assert b.incident["id"] == a.incident["id"]
    assert c.incident["id"] != a.incident["id"]


def test_unlinked_canteen_request_still_alerts(db, cfg):
    eng = make(db)
    out, _ = run(eng, db, cfg, "dispatch, send the canteen please", tg=54757)
    assert out.created and out.alert and out.incident["address"] is None


def test_routine_traffic_makes_no_incident(db, cfg):
    eng = make(db)
    out, _ = run(eng, db, cfg, "Engine 1712 returning to quarters")
    assert out.incident is None and not db.incidents_since(0)


def test_old_incident_not_reused(db, cfg):
    eng = make(db)
    a, _ = run(eng, db, cfg, "respond to 4500 Lemay Ferry Road house fire")
    b, _ = run(eng, db, cfg, "respond to 4500 Lemay Ferry Road house fire", minutes=4 * 60)
    assert a.incident["id"] != b.incident["id"]
