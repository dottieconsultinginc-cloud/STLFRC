from datetime import datetime

from stlfrc.health import Health


def make(start="2026-12-05 07:00", silence=45, heartbeat="08:00"):
    now = [datetime.fromisoformat(start).timestamp()]
    sent = []
    h = Health("bot", silence, heartbeat, sender=lambda b, t: sent.append(t), clock=lambda: now[0])
    return h, now, sent


def test_offline_then_back_online_alerts_once_each():
    h, now, sent = make()
    now[0] += 44 * 60
    h.check()
    assert sent == []
    now[0] += 2 * 60
    h.check()
    h.check()  # no repeat while still offline
    assert len(sent) == 1 and "offline" in sent[0].lower()
    h.record_call(alerted=False)
    assert len(sent) == 2 and "back online" in sent[1]


def test_traffic_keeps_it_quiet():
    h, now, sent = make()
    for _ in range(10):
        now[0] += 30 * 60
        h.record_call(alerted=False)
        h.check()
    assert not any("offline" in s.lower() for s in sent)


def test_daily_heartbeat_once_per_day_with_counts():
    h, now, sent = make(start="2026-12-05 07:58", silence=0)
    h.record_call(alerted=True)
    h.record_call(alerted=False)
    h.check()
    assert sent == []
    now[0] += 3 * 60  # 08:01
    h.check()
    h.check()
    assert len(sent) == 1
    assert "Heard 2 calls" in sent[0] and "1 alerts" in sent[0] and "OK" in sent[0]
    now[0] += 24 * 3600
    h.check()
    assert len(sent) == 2 and "Heard 0 calls" in sent[1]


def test_no_heartbeat_right_after_late_start():
    # Starting after 08:00 shouldn't immediately post today's check-in.
    h, now, sent = make(start="2026-12-05 15:00", silence=0)
    h.check()
    assert sent == []
