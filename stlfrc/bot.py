"""Two-way GroupMe: the bot reads messages posted in the group.

Commands:  !active  !status  !test  !help
Replies like "responding", "en route", "omw" or "ETA 15" are attached to the
most recent incident GroupMe was alerted about, and show on the map.

Set the bot's callback URL at dev.groupme.com to
  <base_url>/groupme/callback/<STLFRC_BOT_CALLBACK_SECRET>
"""

from __future__ import annotations

import re
import time
from datetime import datetime

from .incidents import headline

RESPONDING = re.compile(r"\b(responding|en ?route|on (my|the) way|omw|headed (there|that way)|i'?m (going|coming))\b", re.I)
ETA = re.compile(r"\beta\s*:?\s*(\d{1,3})\b", re.I)
NOT_RESPONDING = re.compile(r"\b(can'?t|cannot|unable|not (going|responding|available))\b", re.I)
RESPONSE_WINDOW = 2 * 3600

HELP = (
    "STLFRC bot commands:\n"
    "!active – current incidents\n"
    "!status – is the scanner working?\n"
    "!test – check the bot is alive\n"
    "Reply \"responding\" or \"ETA 15\" after an alert to show on the map."
)


def _ago(ts: float, now: float) -> str:
    mins = int((now - ts) // 60)
    return "just now" if mins < 1 else f"{mins} min ago" if mins < 120 else f"{mins // 60} hr ago"


def status_text(db, now: float | None = None) -> str:
    now = now or time.time()
    last = db.get_meta("last_call")
    hour = db.count_calls_since(now - 3600)
    if last is None:
        return "⚠️ Scanner has not reported any radio traffic yet."
    state = "✅ OK" if now - last < 45 * 60 else "⚠️ No traffic recently – may be offline"
    return f"Scanner {state}. Last call heard {_ago(last, now)}; {hour} calls transcribed in the last hour."


def active_text(db, base_url: str, active_hours: float, now: float | None = None) -> str:
    now = now or time.time()
    incs = [i for i in db.incidents_since(now - active_hours * 3600) if i["level"] >= 1][:6]
    if not incs:
        return "No active incidents."
    lines = ["Active incidents:"]
    for i in incs:
        where = i["address"] or "location unknown"
        line = f"• {headline(i)} {i['type']} – {where} ({i['area']}), {_ago(i['last_time'], now)}"
        if base_url:
            line += f" {base_url}/?i={i['id']}"
        lines.append(line)
    return "\n".join(lines)


def handle_message(msg: dict, db, base_url: str = "", active_hours: float = 3.0, now: float | None = None) -> str | None:
    """Process one GroupMe callback payload. Returns text for the bot to post, if any."""
    if msg.get("sender_type") != "user":
        return None  # ignore bots (including ourselves) and system messages
    text = (msg.get("text") or "").strip()
    now = now or time.time()
    cmd = text.lower().split()[0] if text else ""
    if cmd == "!help":
        return HELP
    if cmd == "!test":
        return f"✅ STLFRC bot is running ({datetime.fromtimestamp(now):%H:%M})."
    if cmd == "!status":
        return status_text(db, now)
    if cmd == "!active":
        return active_text(db, base_url, active_hours, now)

    eta = ETA.search(text)
    if not (RESPONDING.search(text) or eta) or NOT_RESPONDING.search(text):
        return None
    alerted = [i for i in db.incidents_since(now - RESPONSE_WINDOW) if i["alerted_level"] or i["alerted_flags"]]
    if not alerted:
        return None
    inc = max(alerted, key=lambda i: i["last_time"])
    resp = {"name": msg.get("name", "Member"), "user_id": str(msg.get("user_id", "")), "text": text[:140], "time": now}
    if eta:
        resp["eta"] = int(eta.group(1))
    responses = [r for r in inc["responses"] if r.get("user_id") != resp["user_id"]] + [resp]
    db.update_incident(inc["id"], responses=responses)
    return None
