"""Command line entry point."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime

from . import groupme
from .config import Config, load_config
from .matcher import find_matches


def make_extractor(cfg: Config):
    from .addresses import ClaudeExtractor, RegexExtractor

    use_ai = cfg.ai_extract == "on" or (cfg.ai_extract == "auto" and os.environ.get("ANTHROPIC_API_KEY"))
    if use_ai:
        try:
            ex = ClaudeExtractor(cfg.ai_model)
            logging.getLogger("stlfrc").info("Address extraction: Claude (%s)", cfg.ai_model)
            return ex
        except Exception:
            logging.getLogger("stlfrc").exception("Claude unavailable; using built-in address extraction")
    return RegexExtractor()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="stlfrc", description="Scanner-to-GroupMe alerts and incident map for the fire canteen")
    p.add_argument("-c", "--config", default="/etc/stlfrc/config.toml")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("watch", help="Run continuously: transcribe new calls, build incidents, send alerts")
    sub.add_parser("web", help="Run the incident map web app")
    t = sub.add_parser("test-alert", help="Send a test message to GroupMe")
    t.add_argument("message", nargs="?", default=None)
    tr = sub.add_parser("transcribe", help="Transcribe an audio file and show any rule matches")
    tr.add_argument("audio")
    tr.add_argument("--talkgroup", type=int, default=0)
    m = sub.add_parser("match", help="Check a sentence against the rules and address extraction (no audio)")
    m.add_argument("text")
    m.add_argument("--talkgroup", type=int, default=0)
    m.add_argument("--area", default="St. Louis County")
    d = sub.add_parser("demo", help="Load sample incidents into the database to try the map")
    d.add_argument("--clear", action="store_true", help="Remove previous demo data first")

    args = p.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    cfg = load_config(args.config)

    if args.cmd == "test-alert":
        msg = args.message or f"✅ STLFRC test alert – {datetime.now():%Y-%m-%d %H:%M}. No action needed."
        groupme.send(cfg.groupme_bot_id, msg)
        print("Sent.")
        return 0

    if args.cmd == "match":
        _print_matches(find_matches(args.text, args.talkgroup, cfg.rules))
        ex = make_extractor(cfg).extract(args.text, args.area)
        print(f"Address: {ex.address or '-'}  Municipality: {ex.municipality or '-'}  "
              f"Type: {ex.incident_type or '-'}  Units: {', '.join(sorted(ex.units)) or '-'}")
        return 0

    if args.cmd == "web":
        import uvicorn

        from .web import create_app

        uvicorn.run(create_app(cfg), host=cfg.web.host, port=cfg.web.port, proxy_headers=True,
                    forwarded_allow_ips="127.0.0.1")
        return 0

    from .db import DB

    db = DB(cfg.database)

    if args.cmd == "demo":
        from .demo import load_demo

        n = load_demo(db, clear=args.clear)
        print(f"Loaded {n} demo incidents into {cfg.database}. Start the web app with: stlfrc web")
        return 0

    from .transcribe import Transcriber

    transcriber = Transcriber(cfg.whisper_model, cfg.whisper_device, cfg.whisper_prompt)

    if args.cmd == "transcribe":
        text = transcriber.transcribe(args.audio)
        print(text)
        _print_matches(find_matches(text, args.talkgroup, cfg.rules))
        return 0

    from .geocode import Geocoder
    from .health import Health
    from .incidents import IncidentEngine
    from .pipeline import Processor, Watcher

    engine = IncidentEngine(db, Geocoder(db), make_extractor(cfg), cfg.alert_min_level, cfg.incident_hours)
    health = Health(cfg.groupme_bot_id, cfg.silence_minutes, cfg.heartbeat_time)
    Watcher(cfg, Processor(cfg, transcriber, db, engine), health=health).run()
    return 0


def _print_matches(matches) -> None:
    if not matches:
        print("No alert rules matched.")
    for mt in matches:
        print(f"MATCH {mt.rule} (level {mt.level}{', ' + mt.flag if mt.flag else ''}): {mt.phrase!r}")


if __name__ == "__main__":
    sys.exit(main())
