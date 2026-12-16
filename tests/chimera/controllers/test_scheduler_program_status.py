# SPDX-License-Identifier: GPL-2.0-or-later
"""A program's row records where it is in its life, so a reader of the
database knows how its run ended without the program_complete event."""

import time

import pytest

from chimera.controllers.scheduler.machine import Machine
from chimera.controllers.scheduler.model import Program, ProgramStatus, Session
from chimera.controllers.scheduler.sequential import SequentialScheduler
from chimera.controllers.scheduler.states import State
from chimera.controllers.scheduler.status import SchedulerStatus
from chimera.core.exceptions import ProgramExecutionAborted, ProgramExecutionException


class FakeSite:
    def mjd(self):
        return 60000.0


class Controller:
    """Stands in for the Scheduler ChimeraObject."""

    def __init__(self):
        self.begun_as = []
        self.completed = []

    def __getitem__(self, key):
        return {"stop_tracking_on_program_end": False}[key]

    def get_site(self):
        return FakeSite()

    def program_begin(self, program_id):
        # what a reader of the database sees when the program begins
        self.begun_as.append(Session().get(Program, program_id).status)

    def program_complete(self, program_id, status, message=None):
        self.completed.append((program_id, status))

    def state_changed(self, new, old):
        pass


class Executor:
    def __init__(self, raises=None):
        self.raises = raises

    def __start__(self):
        pass

    def stop(self):
        pass

    def execute(self, program):
        if self.raises:
            raise self.raises


@pytest.fixture(autouse=True)
def _empty_queue():
    session = Session()
    session.query(Program).delete()
    session.commit()
    yield
    session.query(Program).delete()
    session.commit()


def _add(**columns):
    session = Session()
    program = Program(**columns)
    session.add(program)
    session.commit()
    return program.id


def _status(program_id):
    return Session().get(Program, program_id).status


@pytest.mark.parametrize(
    "raises,ended_as",
    [
        (None, ProgramStatus.DONE),
        (ProgramExecutionException("boom"), ProgramStatus.FAILED),
        (ProgramExecutionAborted(), ProgramStatus.ABORTED),
    ],
    ids=["completed", "failed", "aborted"],
)
def test_the_row_records_the_run(raises, ended_as):
    program_id = _add(name="science")
    controller = Controller()
    scheduler = SequentialScheduler()
    machine = Machine(scheduler, Executor(raises=raises), controller)
    scheduler.reschedule(machine)

    machine.state(State.BUSY)
    machine._process(Session().get(Program, program_id))
    machine._worker.join(10)
    assert not machine._worker.is_alive(), "the program thread never finished"

    assert controller.begun_as == [ProgramStatus.RUNNING]
    assert _status(program_id) == ended_as


def test_failed_and_aborted_programs_run_again_from_the_next_reschedule():
    ids = {status: _add(name=str(status), status=status) for status in ProgramStatus}

    SequentialScheduler().reschedule(
        type("M", (), {"wake_up": staticmethod(lambda: None)})()
    )

    assert {status: _status(ids[status]) for status in ProgramStatus} == {
        ProgramStatus.QUEUED: ProgramStatus.QUEUED,
        ProgramStatus.FAILED: ProgramStatus.QUEUED,
        ProgramStatus.ABORTED: ProgramStatus.QUEUED,
        # a start() can come in the middle of a run: the row stays RUNNING
        ProgramStatus.RUNNING: ProgramStatus.RUNNING,
        ProgramStatus.DONE: ProgramStatus.DONE,
        ProgramStatus.EXPIRED: ProgramStatus.EXPIRED,
    }


def test_a_row_left_running_by_a_dead_chimera_is_aborted_at_start():
    program_id = _add(name="interrupted", status=ProgramStatus.RUNNING)
    machine = Machine(SequentialScheduler(), Executor(), Controller())
    machine.start()
    try:
        deadline = time.monotonic() + 5
        while _status(program_id) == ProgramStatus.RUNNING:
            assert time.monotonic() < deadline, "the RUNNING row was left as is"
            time.sleep(0.01)
        assert _status(program_id) == ProgramStatus.ABORTED
    finally:
        machine.state(State.SHUTDOWN)
        machine.join(timeout=10)


def test_a_stop_during_the_wait_for_start_at_records_aborted():
    program_id = _add(name="later", start_at=FakeSite().mjd() + 1)
    controller = Controller()
    scheduler = SequentialScheduler()
    machine = Machine(scheduler, Executor(), controller)
    scheduler.reschedule(machine)

    machine.state(State.BUSY)
    machine._process(Session().get(Program, program_id))
    time.sleep(0.1)
    assert machine._worker.is_alive(), "the program did not wait for start_at"
    machine.state(State.STOP)
    machine._worker.join(10)
    assert not machine._worker.is_alive(), "the STOP did not end the wait"

    assert controller.begun_as == []
    assert controller.completed == [(program_id, SchedulerStatus.ABORTED)]
    assert _status(program_id) == ProgramStatus.ABORTED
