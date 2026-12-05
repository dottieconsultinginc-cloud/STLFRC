"""Web app: live incident map, incident timelines with audio, GroupMe sign-in.

Run with `stlfrc web`. Put it behind HTTPS (Caddy, nginx, or a Cloudflare
Tunnel) before exposing it to the internet.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from importlib import resources
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from starlette.middleware.sessions import SessionMiddleware

from . import bot, groupme
from .config import Config
from .db import DB

log = logging.getLogger("stlfrc")

GROUPME_API = "https://api.groupme.com/v3"


def _static(name: str) -> str:
    return resources.files("stlfrc").joinpath("static", name).read_text()


def _groupme_get(path: str, token: str):
    url = f"{GROUPME_API}{path}?" + urllib.parse.urlencode({"token": token})
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return json.loads(r.read()).get("response")
    except urllib.error.HTTPError:
        return None


def incident_public(i: dict, now: float, active_seconds: float) -> dict:
    return {
        "id": i["id"], "area": i["area"], "address": i["address"], "municipality": i["municipality"],
        "lat": i["lat"], "lon": i["lon"], "type": i["type"], "level": i["level"], "flags": i["flags"],
        "units": i["units"], "first_time": i["first_time"], "last_time": i["last_time"],
        "active": now - i["last_time"] < active_seconds,
        "responses": [{"name": r["name"], "eta": r.get("eta"), "text": r["text"], "time": r["time"]}
                      for r in i["responses"]],
    }


def create_app(cfg: Config, db: DB | None = None, groupme_get=_groupme_get, sender=groupme.send) -> FastAPI:
    db = db or DB(cfg.database)
    w = cfg.web
    auth_on = w.auth == "groupme"
    active_seconds = cfg.incident_hours * 3600
    app = FastAPI(title="STLFRC", docs_url=None, redoc_url=None)
    # Leaflet is bundled so the map doesn't depend on a CDN being up.
    app.mount("/static", StaticFiles(directory=str(resources.files("stlfrc").joinpath("static"))), name="static")
    secret = w.session_secret or secrets.token_hex(32)
    if auth_on and not w.session_secret:
        log.warning("STLFRC_SESSION_SECRET not set; sign-ins will reset when the app restarts")
    app.add_middleware(SessionMiddleware, secret_key=secret, max_age=30 * 86400,
                       https_only=w.base_url.startswith("https://"), same_site="lax")

    def user(request: Request) -> dict | None:
        if not auth_on:
            return {"id": "public", "name": "Guest", "admin": False}
        return request.session.get("user")

    def require_user(request: Request) -> dict:
        u = user(request)
        if not u:
            raise HTTPException(401, "Sign in required")
        return u

    def require_admin(request: Request) -> dict:
        u = user(request)
        # Public mode has no admins, so strangers can't post to GroupMe.
        if not (auth_on and u and u.get("admin")):
            raise HTTPException(403, "Admins only")
        return u

    # -- pages ------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        if auth_on and not user(request):
            return RedirectResponse("/login" + (f"?next={request.url.query}" if request.url.query else ""))
        return HTMLResponse(_static("index.html"))

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request, next: str = ""):
        request.session["next"] = next
        return HTMLResponse(_static("login.html"))

    @app.get("/auth/start")
    def auth_start():
        if not w.groupme_client_id:
            raise HTTPException(500, "GroupMe sign-in is not configured (web.groupme_client_id)")
        return RedirectResponse("https://oauth.groupme.com/oauth/authorize?" +
                                urllib.parse.urlencode({"client_id": w.groupme_client_id}))

    @app.get("/auth/callback")
    def auth_callback(request: Request, access_token: str = ""):
        # GroupMe sends the user's token here. We only use it to confirm who they
        # are and that they're in the canteen group, then discard it.
        me = groupme_get("/users/me", access_token) if access_token else None
        if not me:
            return RedirectResponse("/login?error=signin")
        if w.groupme_group_id and groupme_get(f"/groups/{w.groupme_group_id}", access_token) is None:
            return HTMLResponse(_static("login.html").replace(
                "<!--MSG-->", "<p class='err'>Your GroupMe account isn't in the canteen group.</p>"), 403)
        uid = str(me.get("id") or me.get("user_id"))
        request.session["user"] = {"id": uid, "name": me.get("name", "Member"), "admin": uid in w.admins}
        nxt = request.session.pop("next", "")
        return RedirectResponse("/" + (f"?{nxt}" if nxt else ""))

    @app.get("/logout")
    def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login")

    # -- API ---------------------------------------------------------------
    @app.get("/api/me")
    def me(u: dict = Depends(require_user)):
        return {"name": u["name"], "admin": bool(auth_on and u.get("admin")),
                "auth": auth_on, "audio": bool(auth_on or w.public_audio)}

    @app.get("/api/incidents")
    def incidents(hours: float = 12, area: str = "", min_level: int = 0, _: dict = Depends(require_user)):
        now = time.time()
        hours = min(max(hours, 0.5), 24 * 7)
        out = [incident_public(i, now, active_seconds) for i in db.incidents_since(now - hours * 3600)]
        out = [i for i in out if i["level"] >= min_level or i["flags"]]
        if area:
            out = [i for i in out if i["area"] == area]
        return {"now": now, "incidents": out, "areas": sorted({s.area for s in cfg.systems.values()}
                                                              | {i["area"] for i in out})}

    @app.get("/api/incidents/{incident_id}")
    def incident(incident_id: int, _: dict = Depends(require_user)):
        i = db.get_incident(incident_id)
        if not i:
            raise HTTPException(404)
        calls = [{"id": c["id"], "time": c["start_time"], "tg": c["tg_name"], "text": c["transcript"],
                  "audio": f"/audio/{c['audio']}" if c["audio"] and (auth_on or w.public_audio) else None,
                  "rules": c["rules"]} for c in db.calls_for(incident_id)]
        return {"incident": incident_public(i, time.time(), active_seconds), "calls": calls}

    @app.get("/api/status")
    def status(_: dict = Depends(require_user)):
        now = time.time()
        last = db.get_meta("last_call")
        return {"now": now, "last_call": last, "calls_last_hour": db.count_calls_since(now - 3600),
                "ok": last is not None and now - last < cfg.silence_minutes * 60 if cfg.silence_minutes else True,
                "text": bot.status_text(db, now)}

    @app.get("/api/events")
    async def events(request: Request, _: dict = Depends(require_user)):
        async def stream():
            last = None
            yield "retry: 5000\n\n"
            while not await request.is_disconnected():
                cur = (db.last_change(), db.get_meta("last_call"))
                if cur != last:
                    last = cur
                    yield f"data: {json.dumps({'changed': cur[0]})}\n\n"
                else:
                    yield ": keepalive\n\n"
                await asyncio.sleep(3)
        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/audio/{path:path}")
    def audio(path: str, request: Request):
        if not w.public_audio:
            require_user(request)
        root = cfg.capture_dir.resolve()
        f = (root / path).resolve()
        if root not in f.parents or not f.is_file() or f.suffix not in (".m4a", ".wav", ".mp3"):
            raise HTTPException(404)
        return FileResponse(f)

    @app.post("/api/test-alert")
    def test_alert(u: dict = Depends(require_admin)):
        try:
            sender(cfg.groupme_bot_id, f"✅ STLFRC test alert sent from the web app by {u['name']}. No action needed.")
        except groupme.GroupMeError as e:
            raise HTTPException(502, str(e))
        return {"ok": True}

    # -- GroupMe bot callback (two-way) --------------------------------------
    @app.post("/groupme/callback/{key}")
    async def bot_callback(key: str, request: Request):
        if not w.bot_callback_secret or not secrets.compare_digest(key, w.bot_callback_secret):
            raise HTTPException(404)
        try:
            payload = await request.json()
        except json.JSONDecodeError:
            raise HTTPException(400)
        reply = bot.handle_message(payload, db, w.base_url, cfg.incident_hours)
        if reply:
            try:
                await asyncio.to_thread(sender, cfg.groupme_bot_id, reply)
            except groupme.GroupMeError:
                log.exception("Bot reply failed")
        return JSONResponse({"ok": True})

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    return app
