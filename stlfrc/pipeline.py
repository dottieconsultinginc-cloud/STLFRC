"""Watch trunk-recorder output, transcribe calls, build incidents and alert.

trunk-recorder writes each call as an audio file plus a JSON sidecar with
the same name, under <captureDir>/<system shortName>/<year>/<month>/<day>/.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path

from . import groupme
from .config import Config
from .incidents import CallInfo, IncidentEngine, format_alert
from .matcher import find_matches

log = logging.getLogger("stlfrc")

AUDIO_EXTS = (".m4a", ".wav", ".mp3")


@dataclass
class Call:
    json_path: Path
    audio_path: Path
    system: str
    talkgroup: int
    start_time: float
    length: float
    tag: str = ""


def load_call(json_path: Path, config: Config) -> Call | None:
    try:
        meta = json.loads(json_path.read_text())
    except (OSError, json.JSONDecodeError):
        return None  # still being written; try again next scan
    audio = next(
        (json_path.with_suffix(ext) for ext in AUDIO_EXTS if json_path.with_suffix(ext).exists()),
        None,
    )
    if audio is None:
        return None
    try:
        rel = json_path.relative_to(config.capture_dir).parts
        system = rel[0] if len(rel) > 1 else ""
    except ValueError:
        system = ""
    return Call(
        json_path=json_path,
        audio_path=audio,
        system=system or meta.get("short_name", "") or "default",
        talkgroup=int(meta.get("talkgroup", 0)),
        start_time=float(meta.get("start_time", time.time())),
        length=float(meta.get("call_length", 0)),
        tag=meta.get("talkgroup_tag") or meta.get("talkgroup_description") or "",
    )


class Processor:
    def __init__(self, config: Config, transcriber, db, engine: IncidentEngine, sender=groupme.send):
        self.config = config
        self.transcriber = transcriber
        self.db = db
        self.engine = engine
        self.sender = sender

    def process(self, call: Call) -> str | None:
        """Handle one call. Returns the alert text if one was sent."""
        cfg = self.config
        tg_name = cfg.talkgroup_name(call.system, call.talkgroup)
        if tg_name is None:
            return None
        if call.length and call.length < cfg.min_call_seconds:
            return None
        text = self.transcriber.transcribe(str(call.audio_path))
        area = cfg.system_for(call.system).area
        log.info("[%s] %s", tg_name, text)
        try:
            audio = call.audio_path.relative_to(cfg.capture_dir).as_posix()
        except ValueError:
            audio = None
        matches = find_matches(text, call.talkgroup, cfg.rules) if text else []
        call_id = self.db.add_call(
            system=call.system, area=area, talkgroup=call.talkgroup, tg_name=tg_name,
            start_time=call.start_time, length=call.length, audio=audio, transcript=text,
            rules=[m.rule for m in matches],
        )
        if not text:
            return None
        info = CallInfo(call_id, call.system, area, call.talkgroup, tg_name, call.start_time, text)
        outcome = self.engine.handle(info, matches)
        if not outcome.alert:
            return None
        alert = format_alert(outcome.incident, info, cfg.web.base_url, update=outcome.update)
        try:
            self.sender(cfg.groupme_bot_id, alert)
            log.warning("ALERT sent: %s", alert.splitlines()[0])
        except groupme.GroupMeError:
            log.exception("Failed to send GroupMe alert")
        return alert


class Watcher:
    """Polls the capture directory for new calls. Survives restarts via a state file."""

    def __init__(self, config: Config, processor: Processor, poll_seconds: float = 1.0, health=None):
        self.config = config
        self.processor = processor
        self.health = health
        self.poll_seconds = poll_seconds
        self.seen: set[str] = set()
        if config.state_file.exists():
            self.seen = set(config.state_file.read_text().split())
        config.state_file.parent.mkdir(parents=True, exist_ok=True)
        self._started = time.time()

    def scan_once(self) -> int:
        handled = 0
        for json_path in sorted(self.config.capture_dir.rglob("*.json")):
            key = str(json_path)
            if key in self.seen:
                continue
            # Skip the backlog from before we started, so a restart doesn't
            # re-alert on old calls.
            if json_path.stat().st_mtime < self._started - 60:
                self._mark(key)
                continue
            call = load_call(json_path, self.config)
            if call is None:
                continue
            alerted = False
            try:
                alerted = self.processor.process(call) is not None
            except Exception:
                log.exception("Error processing %s", json_path)
            self.processor.db.set_meta("last_call", time.time())
            if self.health:
                # Any recorded call proves the radio chain is alive, even on
                # talkgroups we don't transcribe.
                self.health.record_call(alerted)
            self._mark(key)
            handled += 1
        return handled

    def _mark(self, key: str) -> None:
        self.seen.add(key)
        with open(self.config.state_file, "a") as f:
            f.write(key + "\n")

    def run(self) -> None:
        log.info("Watching %s", self.config.capture_dir)
        while True:
            self.scan_once()
            if self.health:
                self.health.check()
            time.sleep(self.poll_seconds)
