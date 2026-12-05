import time

import pytest
from fastapi.testclient import TestClient

from stlfrc.demo import load_demo
from stlfrc.web import create_app


def client(cfg, db, auth="none", groupme_get=None, sent=None):
    cfg.web.auth = auth
    cfg.web.groupme_client_id = "client"
    cfg.web.groupme_group_id = "555"
    cfg.web.admins = {"42"}
    cfg.web.bot_callback_secret = "s3cret"
    sender = (lambda b, t: sent.append(t)) if sent is not None else (lambda b, t: None)
    app = create_app(cfg, db, groupme_get=groupme_get or (lambda p, t: None), sender=sender)
    return TestClient(app)


def test_public_mode_lists_demo_incidents(cfg, db):
    load_demo(db)
    c = client(cfg, db)
    r = c.get("/api/incidents?hours=12")
    assert r.status_code == 200
    incs = r.json()["incidents"]
    assert len(incs) >= 7
    assert {"City of St. Louis", "St. Louis County", "Jefferson County"} <= set(r.json()["areas"])
    i = incs[0]
    d = c.get(f"/api/incidents/{i['id']}").json()
    assert d["calls"] and d["incident"]["id"] == i["id"]
    assert c.get("/").status_code == 200
    # Admin tools are off in public mode
    assert c.post("/api/test-alert").status_code == 403
    assert c.get("/api/status").json()["ok"] is True


def test_area_and_level_filters(cfg, db):
    load_demo(db)
    c = client(cfg, db)
    city = c.get("/api/incidents?area=City of St. Louis").json()["incidents"]
    assert city and all(i["area"] == "City of St. Louis" for i in city)
    big = c.get("/api/incidents?min_level=3").json()["incidents"]
    assert all(i["level"] >= 3 or i["flags"] for i in big)


def test_groupme_signin_requires_group_membership(cfg, db):
    def gm(path, token):
        if path == "/users/me":
            return {"id": "42" if token == "member" else "7", "name": "Pat"}
        if path == "/groups/555":
            return {"id": "555"} if token == "member" else None

    sent = []
    c = client(cfg, db, auth="groupme", groupme_get=gm, sent=sent)
    assert c.get("/api/incidents").status_code == 401
    assert c.get("/", follow_redirects=False).headers["location"].startswith("/login")
    assert c.get("/auth/start", follow_redirects=False).headers["location"].startswith("https://oauth.groupme.com/")

    r = c.get("/auth/callback?access_token=outsider", follow_redirects=False)
    assert r.status_code == 403
    assert c.get("/api/incidents").status_code == 401

    r = c.get("/auth/callback?access_token=member", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert c.get("/api/incidents").status_code == 200
    assert c.get("/api/me").json()["admin"] is True
    assert c.post("/api/test-alert").status_code == 200 and sent


def test_audio_is_private_and_path_safe(cfg, db):
    f = cfg.capture_dir / "slater" / "x.m4a"
    f.parent.mkdir()
    f.write_bytes(b"audio")
    c = client(cfg, db, auth="groupme")
    assert c.get("/audio/slater/x.m4a").status_code == 401
    cfg.web.public_audio = True
    c = client(cfg, db, auth="none")
    assert c.get("/audio/slater/x.m4a").content == b"audio"
    assert c.get("/audio/../stlfrc.db").status_code == 404


def test_bot_callback(cfg, db):
    load_demo(db)
    sent = []
    c = client(cfg, db, sent=sent)
    assert c.post("/groupme/callback/wrong", json={}).status_code == 404
    c.post("/groupme/callback/s3cret", json={"sender_type": "user", "text": "!active", "name": "Pat", "user_id": "9"})
    assert sent and sent[-1].startswith("Active incidents:")
    c.post("/groupme/callback/s3cret", json={"sender_type": "bot", "text": "!active"})
    assert len(sent) == 1  # ignores bots, including itself
    c.post("/groupme/callback/s3cret", json={"sender_type": "user", "text": "Responding, ETA 12", "name": "Pat", "user_id": "9"})
    recent = max((i for i in db.incidents_since(time.time() - 7200) if i["alerted_level"] or i["alerted_flags"]),
                 key=lambda i: i["last_time"])
    assert any(r["name"] == "Pat" and r["eta"] == 12 for r in recent["responses"])
    c.post("/groupme/callback/s3cret", json={"sender_type": "user", "text": "can't make it, not responding", "name": "Lee", "user_id": "8"})
    recent = db.get_incident(recent["id"])
    assert not any(r["name"] == "Lee" for r in recent["responses"])
