"""Watchdog and daily check-in, so nobody has to wonder if the scanner is alive.

- If no radio traffic is heard for `silence_minutes`, post an offline warning.
  Post again when traffic comes back.
- Once a day at `heartbeat_time` (local, "HH:MM"), post a summary of how many
  calls were heard and how many alerts were sent.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime

from . import groupme

log = logging.getLogger("stlfrc")


class Health:
    def __init__(self, bot_id: str, silence_minutes: int, heartbeat_time: str,
                 sender=groupme.send, clock=time.time):
        self.bot_id = bot_id
        self.silence_seconds = silence_minutes * 60
        self.heartbeat_time = heartbeat_time  # "" disables the daily check-in
        self.sender = sender
        self.clock = clock
        self.last_call = clock()  # grace period after startup
        self.offline = False
        self.calls = 0
        self.alerts = 0
        self.last_heartbeat_day = self._now().date() if self._heartbeat_passed() else None

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self.clock())

    def _heartbeat_passed(self) -> bool:
        return bool(self.heartbeat_time) and self._now().strftime("%H:%M") >= self.heartbeat_time

    def _send(self, text: str) -> None:
        try:
            self.sender(self.bot_id, text)
        except groupme.GroupMeError:
            log.exception("Failed to send health message")

    def record_call(self, alerted: bool) -> None:
        self.last_call = self.clock()
        self.calls += 1
        if alerted:
            self.alerts += 1
        if self.offline:
            self.offline = False
            self._send("✅ Scanner back online – radio traffic is being heard again.")

    def check(self) -> None:
        now = self.clock()
        if self.silence_seconds and not self.offline and now - self.last_call >= self.silence_seconds:
            self.offline = True
            mins = int((now - self.last_call) // 60)
            self._send(
                f"⚠️ Scanner offline? No radio traffic heard for {mins} minutes. "
                "Alerts may be missed – someone please monitor a scanner until it's back."
            )
        if self._heartbeat_passed() and self._now().date() != self.last_heartbeat_day:
            self.last_heartbeat_day = self._now().date()
            state = "⚠️ currently OFFLINE" if self.offline else "✅ OK"
            self._send(
                f"Daily scanner check-in: {state}. Heard {self.calls} calls and "
                f"sent {self.alerts} alerts since the last check-in."
            )
            self.calls = self.alerts = 0
