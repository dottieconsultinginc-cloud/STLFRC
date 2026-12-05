import pytest

from stlfrc.addresses import RegexExtractor


@pytest.mark.parametrize(
    "text,address",
    [
        ("Engine 1712 respond to 4500 Lemay Ferry Road for a house fire", "4500 Lemay Ferry Road"),
        ("Ladder 5, 3600 Gravois Avenue, smoke in a building", "3600 Gravois Avenue"),
        ("respond to 1234 Gravois for a structure fire", "1234 Gravois"),
        ("at 77 north Kirkwood road commercial alarm", "77 North Kirkwood Road"),
        ("Engine 2311 respond to 1200 North Lindbergh Boulevard", "1200 North Lindbergh Boulevard"),
        ("go to 500 North Main Street in Festus", "500 North Main Street"),
        ("respond to 210 14th street", "210 14th Street"),
    ],
)
def test_addresses(text, address):
    assert RegexExtractor().extract(text).address == address


@pytest.mark.parametrize(
    "text",
    ["Battalion 17 on scene, working fire", "Engine 1712 returning to quarters", "medic 1 en route"],
)
def test_no_address(text):
    assert RegexExtractor().extract(text).address is None


def test_units_type_and_municipality():
    ex = RegexExtractor().extract("Engine 1712 and Ladder 1714 respond to 50 Main Street in Florissant for a house fire")
    assert ex.units == {"ENGINE 1712", "LADDER 1714"}
    assert ex.incident_type == "Structure fire"
    assert ex.municipality == "Florissant"
    assert ex.address == "50 Main Street"


class _Block:
    def __init__(self, text):
        self.type, self.text = "text", text


class _Resp:
    def __init__(self, text, stop="end_turn"):
        self.content, self.stop_reason = [_Block(text)], stop


def _claude(monkeypatch, resp=None, exc=None):
    from stlfrc.addresses import ClaudeExtractor

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    ex = ClaudeExtractor()
    seen = {}

    def create(**kw):
        seen.update(kw)
        if exc:
            raise exc
        return resp

    monkeypatch.setattr(ex.client.beta.messages, "create", create)
    return ex, seen


def test_claude_extractor_uses_structured_output(monkeypatch):
    ex, seen = _claude(monkeypatch, _Resp('{"address": "1234 Gravois Rd", "municipality": "Affton", '
                                          '"units": ["Engine 1712"], "incident_type": "Structure fire"}'))
    r = ex.extract("engine 1712 respond to twelve thirty four gravy oh road house fire", "St. Louis County")
    assert r.address == "1234 Gravois Rd" and r.municipality == "Affton" and "ENGINE 1712" in r.units
    assert seen["output_config"]["format"]["type"] == "json_schema"
    assert seen["model"] == "claude-opus-5-5"


def test_claude_extractor_falls_back_on_refusal_or_error(monkeypatch):
    import anthropic

    text = "respond to 4500 Lemay Ferry Road for a house fire"
    ex, _ = _claude(monkeypatch, _Resp("", stop="refusal"))
    assert ex.extract(text).address == "4500 Lemay Ferry Road"
    err = anthropic.APIConnectionError(request=__import__("httpx").Request("POST", "https://x"))
    ex, _ = _claude(monkeypatch, exc=err)
    assert ex.extract(text).address == "4500 Lemay Ferry Road"
