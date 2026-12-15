# SPDX-License-Identifier: GPL-2.0-or-later
"""A start() arriving while a program runs must not fork a second execution.

START overwrites BUSY, so the machine re-entered IDLE, next(scheduler) handed
back the SAME still-unfinished program and _process forked another thread.
"""

import threading

from chimera.controllers.scheduler.machine import Machine
from chimera.controllers.scheduler.states import State


class Controller:
    def state_changed(self, new, old):
        pass


class Scheduler:
    """Always offers the same program, as a real queue does until it finishes."""

    def __init__(self, program):
        self.program = program

    def reschedule(self, machine):
        pass

    def __next__(self):
        return self.program


class Executor:
    def __start__(self):
        pass

    def stop(self):
        pass


def test_start_while_busy_does_not_duplicate(monkeypatch):
    started = []
    release = threading.Event()

    program = type("P", (), {"id": 1, "start_at": None})()
    machine = Machine(Scheduler(program), Executor(), Controller())
    machine.daemon = True

    def fake_process(prog):
        started.append(prog)
        t = threading.Thread(target=lambda: release.wait(10), daemon=True)
        machine._worker = t
        t.start()

    monkeypatch.setattr(machine, "_process", fake_process)

    thread = threading.Thread(target=machine.run, daemon=True)
    thread.start()

    for _ in range(100):
        if machine.state() == State.OFF:
            break
        threading.Event().wait(0.05)

    machine.state(State.START)  # first ingestion
    for _ in range(100):
        if started:
            break
        threading.Event().wait(0.05)
    assert len(started) == 1

    for _ in range(5):  # robobs queues more
        machine.state(State.START)
        threading.Event().wait(0.1)

    assert len(started) == 1, f"program forked {len(started)} concurrent executions"

    release.set()
    machine.state(State.SHUTDOWN)


def test_machine_recovers_when_the_worker_exits():
    """The worker signals IDLE from inside itself, just before exiting.

    A guard that sleeps on the condition variable misses that wakeup (it is
    delivered before the sleep) and the machine parks forever.
    """
    picked = []
    program = type("P", (), {"id": 1, "start_at": None})()

    class OneShotScheduler:
        def reschedule(self, machine):
            pass

        def __next__(self):
            return program if len(picked) < 2 else None

    machine = Machine(OneShotScheduler(), Executor(), Controller())
    machine.daemon = True

    def fake_process(prog):
        picked.append(prog)

        def body():
            # signal IDLE from inside the worker, as the real one does, and
            # stay alive a moment longer - that window is the race: the
            # machine sees IDLE while this thread is still running
            machine.state(State.IDLE)
            threading.Event().wait(0.4)

        t = threading.Thread(target=body, daemon=True)
        machine._worker = t
        t.start()

    machine._process = fake_process

    thread = threading.Thread(target=machine.run, daemon=True)
    thread.start()

    for _ in range(100):
        if machine.state() == State.OFF:
            break
        threading.Event().wait(0.05)
    machine.state(State.START)

    # the machine must go on to pick the SECOND program, not park
    for _ in range(120):
        if len(picked) >= 2:
            break
        threading.Event().wait(0.05)

    assert len(picked) >= 2, "machine parked after the worker exited"
    machine.state(State.SHUTDOWN)


def test_start_survives_a_slow_abort():
    """A --start must be acted on even while executor.stop() is still running.

    stop() blocks until the running action yields (a full camera readout);
    run inline it froze the machine for that long. The machine waits on the
    WORKER, never on the abort call, so a hung abort cannot park it either.
    """
    rescheduled = threading.Event()
    releasing = threading.Event()

    class SlowExecutor:
        def __start__(self):
            pass

        def stop(self):
            releasing.wait(30)  # the camera readout

    class Scheduler:
        def reschedule(self, machine):
            rescheduled.set()

        def __next__(self):
            return None

    machine = Machine(Scheduler(), SlowExecutor(), Controller())
    machine.daemon = True
    thread = threading.Thread(target=machine.run, daemon=True)
    thread.start()

    for _ in range(100):
        if machine.state() == State.OFF:
            break
        threading.Event().wait(0.05)

    machine.state(State.STOP)
    threading.Event().wait(0.1)
    machine.state(State.START)  # operator asks while the abort blocks

    assert rescheduled.wait(5), "the START was not acted on during the abort"

    releasing.set()
    machine.state(State.SHUTDOWN)


def test_stop_cancels_a_program_waiting_for_its_slew_time():
    """--stop must release a program that is only counting down.

    executor.stop() aborts the CURRENT action, but a program waiting for a
    future start_at has not started any: it sat in an uninterruptible
    time.sleep() and held the machine until its slew time.
    """
    machine = Machine(
        type(
            "S", (), {"reschedule": lambda self, m: None, "__next__": lambda self: None}
        )(),
        Executor(),
        Controller(),
    )

    finished = threading.Event()

    def waiter():
        # what _process does while counting down to slew_at: poll state and
        # block on the machine's wake-up Condition, which state() notifies on
        # every change, so STOP/SHUTDOWN breaks the wait at once
        wake = machine._Machine__wake_up_call
        while machine.state() not in (State.STOP, State.STOPPING, State.SHUTDOWN):
            with wake:
                wake.wait(1.0)
        finished.set()

    machine._worker = threading.Thread(target=waiter, daemon=True)
    machine._worker.start()
    threading.Event().wait(0.1)
    assert machine._worker.is_alive()

    # run() sets OFF as its very first action, so the machine has to be up
    # before STOP is requested or it is simply overwritten
    thread = threading.Thread(target=machine.run, daemon=True)
    thread.start()
    for _ in range(100):
        if machine.state() == State.OFF:
            break
        threading.Event().wait(0.05)

    machine.state(State.STOP)

    assert finished.wait(10), "the waiting program was not released by STOP"
    machine.state(State.SHUTDOWN)


def _machine_stub(mjd=None):
    """Machine stub with a site clock at mjd. None means no site at all."""

    class Site:
        @staticmethod
        def mjd():
            return mjd

    class MachineController:
        @staticmethod
        def get_site():
            if mjd is None:
                raise Exception("no site in this harness")
            return Site()

    return type(
        "M",
        (),
        {"wake_up": staticmethod(lambda: None), "controller": MachineController()},
    )()


def _drain(scheduler):
    """Pick and mark done until nothing is left, as the machine does.

    Without done() the same program comes back and this never ends.
    """
    from chimera.controllers.scheduler.model import Session

    order = []
    while True:
        program = next(scheduler)
        if program is None:
            break
        order.append(program.name)
        session = Session()
        scheduler.done(session.merge(program))
        session.commit()
    return order


def test_sequential_runs_in_time_order():
    """Timed programs run in time order when none is ready early.

    Sorting by priority alone let a future program hold the machine with
    the night queued behind it.
    """
    from chimera.controllers.scheduler.model import Program, Session
    from chimera.controllers.scheduler.sequential import SequentialScheduler

    session = Session()
    session.query(Program).delete()
    session.add(Program(name="morning-flat", priority=0, start_at=61244.35))
    session.add(Program(name="science", priority=-21, start_at=61243.93))
    session.add(Program(name="evening-flat", priority=0, start_at=61243.86))
    session.commit()

    # before every start_at: each program becomes ready in turn
    scheduler = SequentialScheduler()
    scheduler.reschedule(_machine_stub(mjd=61243.80))

    assert _drain(scheduler) == ["evening-flat", "science", "morning-flat"]

    session.query(Program).delete()
    session.commit()


def test_sequential_keeps_file_order_for_untimed_programs():
    """A `chimera-sched --new` queue runs in YAML order.

    It has no start_at and usually one priority, and the targets used to
    come out reversed (2026-07-20).
    """
    from chimera.controllers.scheduler.model import Program, Session
    from chimera.controllers.scheduler.sequential import SequentialScheduler

    session = Session()
    session.query(Program).delete()
    for name in ("first", "second", "third"):
        session.add(Program(name=name, priority=0))
    session.commit()

    # no start_at: all are ready, so insertion order decides
    scheduler = SequentialScheduler()
    scheduler.reschedule(_machine_stub(mjd=61244.0))

    assert _drain(scheduler) == ["first", "second", "third"]

    session.query(Program).delete()
    session.commit()


def test_sequential_ready_program_beats_an_unpinned_chain():
    """An overdue pinned program outranks an unpinned chain.

    Sorted by start_at, an unpinned program (0.0) always came first, so a
    monitor that queued a new visit as each ended starved the 00:58 focus
    on opd-40 (2026-07-28). Both are ready, so priority decides.
    """
    from chimera.controllers.scheduler.model import Program, Session
    from chimera.controllers.scheduler.sequential import SequentialScheduler

    session = Session()
    session.query(Program).delete()
    # higher runs first: focus -5 outranks monitor -25 (robobs negates ranks)
    session.add(Program(name="monitor-1", priority=-25, start_at=0.0))
    session.add(Program(name="monitor-2", priority=-25, start_at=0.0))
    session.add(Program(name="focus", priority=-5, start_at=61250.0410))
    session.commit()

    scheduler = SequentialScheduler()

    # before the focus's time: the monitor runs
    scheduler.reschedule(_machine_stub(mjd=61250.0000))
    assert next(scheduler).name == "monitor-1"

    # 01:16, past the focus's 00:59 start: the focus goes first
    scheduler.reschedule(_machine_stub(mjd=61250.0530))
    order = _drain(scheduler)
    assert order == ["focus", "monitor-1", "monitor-2"], order

    session = Session()
    session.query(Program).delete()
    session.commit()


def test_sequential_errored_program_is_not_retried_forever():
    """A failed program is skipped until the next reschedule, or the machine
    would pick it again at once and loop on it."""
    from chimera.controllers.scheduler.model import Program, Session
    from chimera.controllers.scheduler.sequential import SequentialScheduler

    session = Session()
    session.query(Program).delete()
    session.add(Program(name="bad-focus", priority=-5, start_at=0.0))
    session.add(Program(name="science", priority=-25, start_at=0.0))
    session.commit()

    scheduler = SequentialScheduler()
    scheduler.reschedule(_machine_stub(mjd=61250.0))

    failing = next(scheduler)
    assert failing.name == "bad-focus"
    scheduler.done(failing, error=Exception("Error while autofocusing"))

    picked = next(scheduler)
    assert picked is not None and picked.name == "science"

    # a reschedule makes it eligible again
    scheduler.reschedule(_machine_stub(mjd=61250.0))
    assert next(scheduler).name == "bad-focus"

    session = Session()
    session.query(Program).delete()
    session.commit()


def test_sequential_pinned_goes_before_unpinned_at_equal_priority():
    """At equal priority, overdue pinned programs go first, earliest first."""
    from chimera.controllers.scheduler.model import Program, Session
    from chimera.controllers.scheduler.sequential import SequentialScheduler

    session = Session()
    session.query(Program).delete()
    session.add(Program(name="monitor-1", priority=-25, start_at=0.0))
    session.add(Program(name="monitor-2", priority=-25, start_at=0.0))
    session.add(Program(name="focus-late", priority=-25, start_at=61250.0450))
    session.add(Program(name="focus", priority=-25, start_at=61250.0410))
    session.commit()

    scheduler = SequentialScheduler()
    scheduler.reschedule(_machine_stub(mjd=61250.0530))
    order = _drain(scheduler)
    assert order == ["focus", "focus-late", "monitor-1", "monitor-2"], order

    session = Session()
    session.query(Program).delete()
    session.commit()


def test_sequential_appended_program_waits_for_a_reschedule():
    """A program added while the machine runs waits for the next reschedule,
    as `chimera-sched --append` tells the operator."""
    from chimera.controllers.scheduler.model import Program, Session
    from chimera.controllers.scheduler.sequential import SequentialScheduler

    session = Session()
    session.query(Program).delete()
    session.add(Program(name="tonight", priority=0, start_at=0.0))
    session.commit()

    machine = _machine_stub(mjd=61250.0)
    scheduler = SequentialScheduler()
    scheduler.reschedule(machine)
    running = next(scheduler)

    session.add(Program(name="staged", priority=0, start_at=0.0))
    session.commit()

    worker_session = Session()
    scheduler.done(worker_session.merge(running))
    worker_session.commit()
    assert next(scheduler) is None

    scheduler.reschedule(machine)
    assert next(scheduler).name == "staged"

    session = Session()
    session.query(Program).delete()
    session.commit()


def test_finished_program_is_not_rerun_after_reschedule():
    """A reschedule during a run must not make the program run again."""
    from chimera.controllers.scheduler.model import Program, Session
    from chimera.controllers.scheduler.sequential import SequentialScheduler

    session = Session()
    session.query(Program).delete()
    session.add(Program(name="focus", priority=-2, start_at=61244.19))
    session.add(Program(name="science", priority=-19, start_at=61244.20))
    session.commit()

    machine = _machine_stub(mjd=61244.25)  # both are past their start_at
    scheduler = SequentialScheduler()
    scheduler.reschedule(machine)
    running = next(scheduler)
    assert running.name == "focus"

    # robobs hands over another program while the focus runs
    scheduler.reschedule(machine)

    # the focus completes, as machine._process does it
    worker_session = Session()
    task = worker_session.merge(running)
    scheduler.done(task)
    worker_session.commit()

    picked = next(scheduler)
    assert picked is not None, "the science program was not offered"
    assert picked.name == "science", f"finished program re-ran: {picked.name}"

    session = Session()
    session.query(Program).delete()
    session.commit()


def test_reschedule_during_run_does_not_unbalance_the_queue():
    """A reschedule during the only program's run ends the night cleanly.

    The old queue counted that program twice and raised 'task_done() called
    too many times', which killed the machine thread.
    """
    from chimera.controllers.scheduler.model import Program, Session
    from chimera.controllers.scheduler.sequential import SequentialScheduler

    session = Session()
    session.query(Program).delete()
    session.add(Program(name="only", priority=0, start_at=61244.0))
    session.commit()

    machine = _machine_stub(mjd=61244.25)
    scheduler = SequentialScheduler()
    scheduler.reschedule(machine)
    running = next(scheduler)
    assert running.name == "only"

    # re-plan while it runs
    scheduler.reschedule(machine)

    worker_session = Session()
    scheduler.done(worker_session.merge(running))
    worker_session.commit()

    # nothing is left, and nothing raises
    assert next(scheduler) is None

    session = Session()
    session.query(Program).delete()
    session.commit()
