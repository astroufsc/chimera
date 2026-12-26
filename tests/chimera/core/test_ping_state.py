# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: 2006-present Paulo Henrique Silva <ph.silva@gmail.com>

"""Proxy.ping() tells if an object exists, Proxy.ping_state() if it runs."""

import random
import threading

import pytest

from chimera.core.bus import Bus
from chimera.core.chimeraobject import ChimeraObject
from chimera.core.exceptions import ChimeraObjectException
from chimera.core.lock import lock
from chimera.core.proxy import Proxy
from chimera.core.state import State


class Simple(ChimeraObject):
    pass


class FailsToStart(ChimeraObject):
    def __start__(self):
        raise RuntimeError("no hardware")


class OwnStates(ChimeraObject):
    """An object with states of its own behind the same method name."""

    def get_state(self):
        raise AssertionError("a ping must not call get_state()")


class Busy(ChimeraObject):
    def __init__(self):
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    @lock
    def expose(self):
        self.entered.set()
        self.release.wait(10)


@pytest.fixture(params=["same bus", "another bus"])
def proxy_to(request, manager):
    """Make a proxy to an object of the manager, from its bus or over the wire."""
    if request.param == "same bus":
        yield lambda path: Proxy(f"{manager._bus.url.bus}{path}", manager._bus)
        return

    bus = Bus(f"tcp://127.0.0.1:{random.randint(20000, 60000)}")
    thread = threading.Thread(target=bus.run_forever, daemon=True)
    thread.start()
    assert bus._bus_started.wait(5)

    yield lambda path: Proxy(f"{manager._bus.url.bus}{path}", bus)

    bus.shutdown()
    thread.join(timeout=10)


def test_a_running_object(manager, proxy_to):
    manager.add_class(Simple, "simple")

    assert proxy_to("/Simple/simple").ping() is True
    assert proxy_to("/Simple/simple").ping_state() is State.RUNNING


def test_an_object_that_failed_to_start_exists_but_is_stopped(manager, proxy_to):
    with pytest.raises(ChimeraObjectException):
        manager.add_class(FailsToStart, "broken")

    assert proxy_to("/FailsToStart/broken").ping() is True
    assert proxy_to("/FailsToStart/broken").ping_state() is State.STOPPED


def test_the_state_follows_start_and_stop(manager, proxy_to):
    manager.add_class(Simple, "simple", start=False)
    proxy = proxy_to("/Simple/simple")

    assert proxy.ping_state() is State.STOPPED
    manager.start("/Simple/simple")
    assert proxy.ping_state() is State.RUNNING
    manager.stop("/Simple/simple")
    assert proxy.ping_state() is State.STOPPED


def test_an_object_that_does_not_exist_has_no_state(proxy_to):
    assert proxy_to("/Simple/typo").ping() is False
    assert proxy_to("/Simple/typo").ping_state() is None


def test_the_manager_runs(proxy_to):
    assert proxy_to("/Manager/manager").ping_state() is State.RUNNING


def test_a_get_state_of_the_object_is_not_used(manager, proxy_to):
    manager.add_class(OwnStates, "own", start=False)

    assert proxy_to("/OwnStates/own").ping_state() is State.STOPPED


def test_a_busy_object_answers(manager, proxy_to):
    manager.add_class(Busy, "busy")
    busy = manager.resources.get("/Busy/busy").instance
    caller = threading.Thread(target=proxy_to("/Busy/busy").expose, daemon=True)
    caller.start()
    assert busy.entered.wait(5)

    try:
        assert proxy_to("/Busy/busy").ping_state() is State.RUNNING
    finally:
        busy.release.set()
        caller.join(5)
