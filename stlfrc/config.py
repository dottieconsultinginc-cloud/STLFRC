"""Load STLFRC settings from a TOML file."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Rule:
    name: str
    patterns: list[re.Pattern]
    talkgroups: set[int] = field(default_factory=set)  # empty = any talkgroup
    level: int = 2           # 1 = dispatch, 2 = working fire, 3 = multiple alarm
    flag: str | None = None  # e.g. "canteen": always alerts the first time it's seen


@dataclass
class System:
    short_name: str
    area: str
    talkgroups: dict[int, str] = field(default_factory=dict)


@dataclass
class WebConfig:
    base_url: str = ""                 # public URL of the web app, used in GroupMe links
    host: str = "127.0.0.1"
    port: int = 8080
    auth: str = "groupme"              # "groupme" (members of the group only) or "none" (public)
    groupme_client_id: str = ""        # from your GroupMe application at dev.groupme.com
    groupme_group_id: str = ""         # members of this group can sign in
    admins: set[str] = field(default_factory=set)  # GroupMe user ids allowed to use admin tools
    session_secret: str = ""
    bot_callback_secret: str = ""      # secret part of the bot callback URL
    public_audio: bool = False         # allow audio playback without sign-in


@dataclass
class Config:
    groupme_bot_id: str
    capture_dir: Path
    state_file: Path
    talkgroups: dict[int, str]  # talkgroups to transcribe (any system) -> display name
    rules: list[Rule]
    systems: dict[str, System] = field(default_factory=dict)
    database: Path = Path("/var/lib/stlfrc/stlfrc.db")
    whisper_model: str = "small.en"
    whisper_device: str = "auto"
    whisper_prompt: str = ""
    cooldown_seconds: int = 120
    audio_base_url: str = ""
    min_call_seconds: float = 1.0
    silence_minutes: int = 45
    heartbeat_time: str = "08:00"
    alert_min_level: int = 2
    incident_hours: float = 3.0
    ai_extract: str = "auto"  # "auto" (use Claude if ANTHROPIC_API_KEY is set), "on", "off"
    ai_model: str = "claude-opus-5-5"
    web: WebConfig = field(default_factory=WebConfig)

    def system_for(self, short_name: str) -> System:
        return self.systems.get(short_name) or System(short_name, "St. Louis County")

    def talkgroup_name(self, short_name: str, tg: int) -> str | None:
        """Display name if this talkgroup should be transcribed, else None."""
        sysc = self.systems.get(short_name)
        if sysc and tg in sysc.talkgroups:
            return sysc.talkgroups[tg]
        if tg in self.talkgroups:
            return self.talkgroups[tg]
        configured = self.talkgroups or any(s.talkgroups for s in self.systems.values())
        return None if configured else f"TG {tg}"


def load_config(path: str | Path) -> Config:
    with open(path, "rb") as f:
        raw = tomllib.load(f)

    gm = raw.get("groupme", {})
    # Secrets come from the environment so they never have to live in git.
    bot_id = os.environ.get("STLFRC_GROUPME_BOT_ID") or gm.get("bot_id", "")

    tr = raw.get("trunk_recorder", {})
    wh = raw.get("whisper", {})
    al = raw.get("alerts", {})
    he = raw.get("health", {})
    inc = raw.get("incidents", {})
    ai = raw.get("ai", {})
    w = raw.get("web", {})

    rules = [
        Rule(
            name=r["name"],
            patterns=[re.compile(p, re.IGNORECASE) for p in r["patterns"]],
            talkgroups={int(t) for t in r.get("talkgroups", [])},
            level=int(r.get("level", 2)),
            flag=r.get("flag"),
        )
        for r in raw.get("rules", [])
    ]

    systems = {
        name: System(
            short_name=name,
            area=s.get("area", "St. Louis County"),
            talkgroups={int(k): v for k, v in s.get("talkgroups", {}).items()},
        )
        for name, s in raw.get("systems", {}).items()
    }

    web = WebConfig(
        base_url=w.get("base_url", "").rstrip("/"),
        host=w.get("host", "127.0.0.1"),
        port=int(w.get("port", 8080)),
        auth=w.get("auth", "groupme"),
        groupme_client_id=w.get("groupme_client_id", ""),
        groupme_group_id=str(w.get("groupme_group_id", "")),
        admins={str(a) for a in w.get("admins", [])},
        session_secret=os.environ.get("STLFRC_SESSION_SECRET", ""),
        bot_callback_secret=os.environ.get("STLFRC_BOT_CALLBACK_SECRET", ""),
        public_audio=bool(w.get("public_audio", False)),
    )

    return Config(
        groupme_bot_id=bot_id,
        capture_dir=Path(tr.get("capture_dir", "/var/lib/trunk-recorder/audio")),
        state_file=Path(tr.get("state_file", "/var/lib/stlfrc/processed.txt")),
        talkgroups={int(k): v for k, v in raw.get("talkgroups", {}).items()},
        rules=rules,
        systems=systems,
        database=Path(raw.get("database", "/var/lib/stlfrc/stlfrc.db")),
        whisper_model=wh.get("model", "small.en"),
        whisper_device=wh.get("device", "auto"),
        whisper_prompt=wh.get("prompt", ""),
        cooldown_seconds=int(al.get("cooldown_seconds", 120)),
        audio_base_url=al.get("audio_base_url", ""),
        min_call_seconds=float(tr.get("min_call_seconds", 1.0)),
        silence_minutes=int(he.get("silence_minutes", 45)),
        heartbeat_time=he.get("heartbeat_time", "08:00"),
        alert_min_level=int(al.get("min_level", 2)),
        incident_hours=float(inc.get("active_hours", 3)),
        ai_extract=ai.get("extract", "auto"),
        ai_model=ai.get("model", "claude-opus-5-5"),
        web=web,
    )
