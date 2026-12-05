"""Match transcripts against the alert rules in config.toml."""

from __future__ import annotations

from dataclasses import dataclass

from .config import Rule


@dataclass
class Match:
    rule: str
    phrase: str
    level: int = 2
    flag: str | None = None


def find_matches(text: str, talkgroup: int, rules: list[Rule]) -> list[Match]:
    matches = []
    for rule in rules:
        if rule.talkgroups and talkgroup not in rule.talkgroups:
            continue
        for pat in rule.patterns:
            m = pat.search(text)
            if m:
                matches.append(Match(rule=rule.name, phrase=m.group(0), level=rule.level, flag=rule.flag))
                break
    return matches
