"""Every object's control loop runs, however many loop at once."""

import os
import threading
import time

from chimera.core.chimeraobject import ChimeraObject

# more looping objects than the default pool's size (CPUs + 4, at most 32)
LOOPING = max(40, (os.cpu_count() or 1) + 8)

started = {}


class Looper(ChimeraObject):
    """Loops forever, as a polling instrument does."""

    __config__ = {"key": ""}

    def __start__(self):
        self.set_hz(20)

    def control(self):
        started[self["key"]].set()
        return True


def test_every_control_loop_runs(manager):
    names = [f"looper{i}" for i in range(LOOPING)]
    for name in names:
        started[name] = threading.Event()
        manager.add_class(Looper, name, {"key": name})
    deadline = time.monotonic() + 15
    for name, event in started.items():
        assert event.wait(max(0.0, deadline - time.monotonic())), (
            f"{name}'s control loop never ran"
        )
