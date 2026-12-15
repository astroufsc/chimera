import io
import json
import urllib.error

import pytest

from chimera.util import simbad
from chimera.util.simbad import SIMBAD_TAP_URLS, simbad_lookup

SIRIUS_ROW = {"data": [[8399845, "* alf CMa", 101.28715533333335, -16.71611586111111]]}


@pytest.fixture
def fake_simbad(monkeypatch):
    """Replace urlopen; ``fail`` lists the URLs that answer 404."""
    calls = []
    fail = set()

    def urlopen(req, timeout=None):
        calls.append(req.full_url)
        if req.full_url in fail:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", None, None)
        return io.BytesIO(json.dumps(SIRIUS_ROW).encode())

    monkeypatch.setattr(simbad.urllib.request, "urlopen", urlopen)
    simbad_lookup.cache_clear()
    yield calls, fail
    simbad_lookup.cache_clear()


def test_simbad_lookup_asks_the_cfa_mirror_first(fake_simbad):
    calls, _ = fake_simbad
    assert simbad_lookup("Sirius")[0] == "* alf CMa"
    assert calls == ["https://simbad.harvard.edu/simbad/sim-tap/sync"]


def test_simbad_lookup_falls_back_to_the_next_server(fake_simbad):
    calls, fail = fake_simbad
    fail.add(SIMBAD_TAP_URLS[0])
    assert simbad_lookup("Sirius") == (
        "* alf CMa",
        101.28715533333335 / 15.0,
        -16.71611586111111,
        2000.0,
    )
    assert calls == list(SIMBAD_TAP_URLS)


def test_simbad_lookup_raises_when_every_server_fails(fake_simbad):
    calls, fail = fake_simbad
    fail.update(SIMBAD_TAP_URLS)
    with pytest.raises(urllib.error.HTTPError):
        simbad_lookup("Sirius")
    assert calls == list(SIMBAD_TAP_URLS)


def test_simbad_lookup():
    """
    Test the simbad_lookup function to ensure it returns the expected data.
    """
    # Example object name for testing
    object_name = "Sirius"
    expected_result = ("* alf CMa", 6.752477022222223, -16.71611586111111, 2000.0)

    result = simbad_lookup(object_name)

    assert result == expected_result, f"Expected {expected_result}, but got {result}"
