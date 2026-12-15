"""An ImageRequest keeps its header cards and metadata sources across buses."""

import random
import threading

import msgspec
import numpy as np

from chimera.controllers.imageserver.imagerequest import ImageRequest
from chimera.core.bus import Bus, _encode_other
from chimera.core.chimeraobject import ChimeraObject
from chimera.core.manager import Manager
from chimera.core.protocol import Messages, Protocol
from chimera.core.proxy import Proxy


def program_request():
    """A request as the scheduler's expose handler makes one."""
    request = ImageRequest(exptime=10.0, object_name="Field 1")
    request.headers += [
        ("PROGRAM", "Program 1", "Program Name"),
        ("PROG_PI", "Someone", "Principal Investigator"),
    ]
    request.metadata_pre.append("/Seeing/0")
    return request


def over_the_wire(request):
    """The request as the far side of a bus receives it: a plain dict."""
    message = Protocol.request(
        src="tcp://127.0.0.1:1/A/a",
        dst="tcp://127.0.0.1:2/B/b",
        method="expose",
        args=[request],
        kwargs={},
    )
    encoder = msgspec.json.Encoder(enc_hook=_encode_other)
    received = msgspec.json.Decoder(Messages).decode(encoder.encode(message))
    (arg,) = received.args
    return arg


def test_the_cards_and_sources_travel_as_items():
    wire = over_the_wire(program_request())
    assert isinstance(wire, dict)
    assert wire["headers"] == [
        ["OBJECT", "Field 1", "name of observed object"],
        ["PROGRAM", "Program 1", "Program Name"],
        ["PROG_PI", "Someone", "Principal Investigator"],
    ]
    assert wire["metadata_pre"] == ["/Seeing/0"]
    assert wire["metadata_post"] == []
    assert wire["auto_collect_metadata"] is True


def test_a_request_rebuilt_from_its_dict_is_the_same_request():
    sent = program_request()
    sent.auto_collect_metadata = False
    rebuilt = ImageRequest(**over_the_wire(sent))
    assert rebuilt.headers == sent.headers  # tuples again, OBJECT once
    assert rebuilt.metadata_pre == ["/Seeing/0"]
    assert rebuilt.metadata_post == []
    assert rebuilt.auto_collect_metadata is False
    assert rebuilt["exptime"] == 10.0
    assert rebuilt["object_name"] == "Field 1"


def test_attributes_and_items_are_the_same_lists():
    request = ImageRequest()
    request.headers += [("A", 1, "a")]
    request.headers.append(("B", 2, "b"))
    request.metadata_post += ["/Camera/0"]
    assert request["headers"] == [("A", 1, "a"), ("B", 2, "b")]
    assert request["metadata_post"] == ["/Camera/0"]


def test_only_the_exposure_settings_can_be_set_by_key():
    request = ImageRequest()
    try:
        request["headers"] = []
    except KeyError:
        pass
    else:
        raise AssertionError("headers set by key")


def test_unknown_keywords_are_still_refused():
    try:
        ImageRequest(exptime=1.0, colour="red")
    except TypeError as e:
        assert "colour" in str(e)
    else:
        raise AssertionError("unknown keyword accepted")


def test_a_numpy_reading_in_a_card_crosses_as_a_number():
    request = ImageRequest()
    request.headers += [
        ("CCD-TEMP", np.float32(-90.5), "temperature"),
        ("NAXIS1", np.int64(9648), "columns"),
        ("SHUTTER", np.bool_(True), "open"),
    ]
    rebuilt = ImageRequest(**over_the_wire(request))
    assert rebuilt.headers == [
        ("CCD-TEMP", -90.5, "temperature"),
        ("NAXIS1", 9648, "columns"),
        ("SHUTTER", True, "open"),
    ]


class Receiver(ChimeraObject):
    """Takes a request as a camera does, and says what it got."""

    def take(self, request):
        if not isinstance(request, ImageRequest):
            request = ImageRequest(**request)
        return [list(card) for card in request.headers]


def start_manager():
    bus = Bus(f"tcp://127.0.0.1:{random.randint(20000, 60000)}")
    thread = threading.Thread(target=bus.run_forever, daemon=True)
    thread.start()
    assert bus._bus_started.wait(5)
    return Manager(bus), bus, thread


def test_the_cards_reach_an_object_on_another_bus(manager):
    manager.add_class(Receiver, "r")
    other, bus, thread = start_manager()
    try:
        url = manager.get_location().replace("/Manager/manager", "/Receiver/r")
        cards = Proxy(url, bus).take(program_request())
    finally:
        other.shutdown()
        bus.shutdown()
        thread.join(timeout=10)
    assert cards == [
        ["OBJECT", "Field 1", "name of observed object"],
        ["PROGRAM", "Program 1", "Program Name"],
        ["PROG_PI", "Someone", "Principal Investigator"],
    ]
