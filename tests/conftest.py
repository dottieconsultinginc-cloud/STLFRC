from pathlib import Path

import pytest

from stlfrc.config import load_config
from stlfrc.db import DB

ROOT = Path(__file__).resolve().parent.parent


class FakeGeocoder:
    """Returns fixed coordinates for known addresses."""

    def __init__(self, places=None):
        self.places = places or {}
        self.calls = []

    def geocode(self, address, area, municipality=None):
        from stlfrc.geocode import GeoResult

        self.calls.append(address)
        hit = self.places.get(address)
        return GeoResult(*hit, address) if hit else None


@pytest.fixture
def cfg(tmp_path):
    c = load_config(ROOT / "config.example.toml")
    c.capture_dir = tmp_path / "audio"
    c.capture_dir.mkdir()
    c.state_file = tmp_path / "state" / "processed.txt"
    c.database = tmp_path / "stlfrc.db"
    c.groupme_bot_id = "test-bot"
    return c


@pytest.fixture
def db(cfg):
    return DB(cfg.database)
