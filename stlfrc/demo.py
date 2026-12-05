"""Sample incidents for trying the map without a radio. All data is made up;
locations are block-level points on major public roads."""

from __future__ import annotations

import time

# (minutes ago, area, system, address, municipality, lat, lon, type, level, flags, units, calls)
# calls: list of (minutes ago, talkgroup name, transcript)
SAMPLES = [
    (4, "St. Louis County", "demo-slater", "4500 block Lemay Ferry Rd", "Mehlville", 38.4905, -90.3176,
     "Structure fire", 2, ["canteen"], ["ENGINE 1712", "LADDER 1714", "BATTALION 17"], [
         (38, "South Fire Disp", "Engine 1712, Ladder 1714, Battalion 17 respond to 4500 Lemay Ferry Road for a house fire."),
         (31, "South Fire Main", "Battalion 17 on scene, two story residential, fire showing from the second floor, we have a working fire."),
         (4, "South Fire Main", "Battalion 17 to dispatch, go ahead and request the canteen to the scene."),
     ]),
    (12, "St. Louis County", "demo-slater", "1200 block N Lindbergh Blvd", "Florissant", 38.7905, -90.3191,
     "Structure fire", 3, [], ["ENGINE 2311", "TRUCK 2316", "BATTALION 23"], [
         (55, "North Fire Disp", "Engine 2311, Truck 2316 respond to 1200 North Lindbergh Boulevard, commercial fire alarm with smoke reported."),
         (47, "North Fire Main", "Engine 2311 on scene, heavy smoke from a one story commercial, working fire."),
         (12, "North Fire Main", "Battalion 23, give me a second alarm."),
     ]),
    (20, "St. Louis County", "demo-slater", "Dorsett Rd & Fee Fee Rd", "Maryland Heights", 38.7101, -90.4430,
     "Vehicle fire", 1, [], ["ENGINE 3412"], [
         (20, "North Fire Disp", "Engine 3412 respond to Dorsett and Fee Fee for a vehicle fire, no exposures."),
     ]),
    (65, "St. Louis County", "demo-slater", "100 block S Kirkwood Rd", "Kirkwood", 38.5806, -90.4067,
     "Fire alarm", 1, [], ["ENGINE 2"], [
         (65, "Kirkwd Fire Main", "Kirkwood Engine 2 respond to 100 South Kirkwood Road, commercial fire alarm."),
     ]),
    (9, "City of St. Louis", "demo-moswin", "3600 block Gravois Ave", None, 38.5962, -90.2449,
     "Structure fire", 2, [], ["ENGINE 7", "LADDER 5", "BATTALION 2"], [
         (26, "City Fire Disp", "Engine 7, Ladder 5, Battalion 2, 3600 Gravois Avenue, report of smoke in a building."),
         (9, "City Fire Ops", "Battalion 2 on scene, working fire, fire through the roof on a two and a half story brick."),
     ]),
    (33, "City of St. Louis", "demo-moswin", "1200 block Washington Ave", None, 38.6313, -90.1965,
     "Fire alarm", 1, [], ["ENGINE 28"], [
         (33, "City Fire Disp", "Engine 28 respond to 1200 Washington Avenue for an automatic fire alarm."),
     ]),
    (15, "Jefferson County", "demo-jeffco", "Hwy 30 near Gravois Rd", "House Springs", 38.4096, -90.5650,
     "Brush/grass fire", 1, [], ["BRUSH 6131"], [
         (15, "JeffCo Fire Disp", "Brush 6131 respond to Highway 30 near Gravois Road in House Springs for a grass fire."),
     ]),
    (300, "Jefferson County", "demo-jeffco", "500 block N Main St", "Festus", 38.2245, -90.3957,
     "Structure fire", 2, ["rehab"], ["ENGINE 3611", "TRUCK 3615"], [
         (340, "JeffCo Fire Disp", "Engine 3611, Truck 3615 respond to 500 North Main Street in Festus for a structure fire."),
         (328, "JeffCo Fire Ops", "Engine 3611 on scene, working fire in a single family dwelling."),
         (300, "JeffCo Fire Ops", "Command, we're going to need rehab on side alpha."),
     ]),
    (2, "St. Louis County", "demo-slater", None, None, None, None,
     "Fire dispatch", 2, ["canteen"], [], [
         (2, "SLC Muni Fire 1", "Command to dispatch, start the can teen this way."),
     ]),
]


def load_demo(db, clear: bool = True) -> int:
    if clear:
        db.delete_system_prefix("demo-")
    now = time.time()
    for (mins, area, system, addr, muni, lat, lon, typ, level, flags, units, calls) in SAMPLES:
        first = now - max(c[0] for c in calls) * 60
        inc = db.create_incident(
            system=system, area=area, address=addr, municipality=muni, lat=lat, lon=lon, type=typ,
            level=level, flags=set(flags), units=set(units), first_time=first, last_time=now - mins * 60,
            alerted_level=level if level >= 2 else 0, alerted_flags=set(flags),
        )
        for cm, tg, text in calls:
            cid = db.add_call(system=system, area=area, talkgroup=0, tg_name=tg, start_time=now - cm * 60,
                              length=6.0, audio=None, transcript=text, rules=[])
            db.set_call_incident(cid, inc)
    first = db.incidents_since(now - 10 * 60)
    canteen = next((i for i in first if i["system"] == "demo-slater" and "canteen" in i["flags"] and i["address"]), None)
    if canteen:
        db.update_incident(canteen["id"], responses=[
            {"name": "Demo Member A", "user_id": "demo1", "text": "Responding, ETA 20", "eta": 20, "time": now - 180},
            {"name": "Demo Member B", "user_id": "demo2", "text": "en route", "time": now - 120},
        ])
    db.set_meta("last_call", now - 60)
    return len(SAMPLES)
