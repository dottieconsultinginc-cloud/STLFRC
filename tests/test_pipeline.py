import json
import os
import time

import pytest
from conftest import FakeGeocoder

from stlfrc.addresses import RegexExtractor
from stlfrc.incidents import IncidentEngine
from stlfrc.matcher import find_matches
from stlfrc.pipeline import Processor, Watcher, load_call


@pytest.mark.parametrize(
    "text,rule",
    [
        ("Engine 1712 requesting the canteen to the scene", "canteen request"),
        ("go ahead and send the can teen", "canteen request"),
        ("Canteen 2 responding", "canteen request"),
        ("command requesting rehab on side alpha", "rehab request"),
        ("battalion 17 going to a second alarm", "multiple alarm"),
        ("we have a 3rd-alarm", "multiple alarm"),
        ("we have a working house fire", "working fire"),
    ],
)
def test_rules_match(cfg, text, rule):
    assert rule in {m.rule for m in find_matches(text, 0, cfg.rules)}


@pytest.mark.parametrize(
    "text",
    ["medic 1 en route to a fall", "fire alarm activation, nothing showing", "engine 12 back in quarters"],
)
def test_rules_ignore_routine_traffic(cfg, text):
    assert find_matches(text, 0, cfg.rules) == []


class FakeTranscriber:
    def __init__(self, text):
        self.text = text

    def transcribe(self, path):
        return self.text


def write_call(dirpath, name, talkgroup=54755, length=5.0, system="slater"):
    d = dirpath / system / "2026" / "12" / "05"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.m4a").write_bytes(b"fake")
    j = d / f"{name}.json"
    j.write_text(json.dumps({"talkgroup": talkgroup, "start_time": time.time(), "call_length": length}))
    return j


def make_processor(cfg, db, text, sent):
    engine = IncidentEngine(db, FakeGeocoder(), RegexExtractor())
    return Processor(cfg, FakeTranscriber(text), db, engine, sender=lambda b, t: sent.append((b, t)))


def test_processor_sends_alert_with_map_link(cfg, db):
    sent = []
    cfg.web.base_url = "https://map.example"
    proc = make_processor(cfg, db, "Command requesting the canteen", sent)
    call = load_call(write_call(cfg.capture_dir, "call1"), cfg)
    assert call.system == "slater"
    proc.process(call)
    assert len(sent) == 1
    bot, text = sent[0]
    assert bot == "test-bot"
    assert "CANTEEN REQUESTED" in text and "South Fire Dispatch" in text and "https://map.example/?i=" in text
    stored = db.recent_calls()
    assert stored[0]["audio"] == "slater/2026/12/05/call1.m4a" and stored[0]["incident_id"]


def test_processor_skips_other_talkgroups_and_short_calls(cfg, db):
    sent = []
    proc = make_processor(cfg, db, "requesting the canteen", sent)
    proc.process(load_call(write_call(cfg.capture_dir, "a", talkgroup=9999), cfg))
    proc.process(load_call(write_call(cfg.capture_dir, "b", length=0.5), cfg))
    assert sent == [] and db.recent_calls() == []


def test_watcher_processes_new_calls_once_and_skips_backlog(cfg, db):
    sent = []
    old = write_call(cfg.capture_dir, "old")
    past = time.time() - 3600
    os.utime(old, (past, past))
    proc = make_processor(cfg, db, "requesting the canteen", sent)
    w = Watcher(cfg, proc)
    write_call(cfg.capture_dir, "new")
    w.scan_once()
    w.scan_once()
    assert len(sent) == 1
    assert db.get_meta("last_call") is not None
    # A restarted watcher must not re-alert.
    Watcher(cfg, proc).scan_once()
    assert len(sent) == 1
