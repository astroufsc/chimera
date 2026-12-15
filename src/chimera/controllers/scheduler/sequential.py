import logging

from sqlalchemy import case, desc, func, or_

from chimera.controllers.scheduler.ischeduler import IScheduler
from chimera.controllers.scheduler.model import Program, ProgramStatus, Session

log = logging.getLogger(__name__)

#: Ready programs: highest priority, then pinned (start_at set) before
#: unpinned, then earliest start_at, then insertion order, so a
#: `chimera-sched --new` queue runs in YAML order.
_READY_ORDER = (
    desc(Program.priority),
    case((Program.start_at > 0, 0), else_=1),
    Program.start_at.asc().nullsfirst(),
    Program.id.asc(),
)

#: Nothing ready: the program that becomes ready soonest.
_WAITING_ORDER = (Program.start_at.asc(), desc(Program.priority), Program.id.asc())


class SequentialScheduler(IScheduler):
    def __init__(self):
        self.machine = None
        # highest program id at the last reschedule: rows added later wait
        # for the next one, as `chimera-sched --append` says
        self._last_id = None

    def reschedule(self, machine):
        self.machine = machine

        # a program that failed or was aborted runs again from the next
        # reschedule; until then __next__ skips it, so it cannot hold the
        # machine. A RUNNING program keeps its status: a start() can come
        # in the middle of its run.
        session = Session()
        session.query(Program).filter(
            Program.status.in_((ProgramStatus.FAILED, ProgramStatus.ABORTED))
        ).update({Program.status: ProgramStatus.QUEUED})
        session.commit()
        self._last_id = session.query(func.max(Program.id)).scalar() or 0
        pending = (
            session.query(Program)
            .filter(Program.status == ProgramStatus.QUEUED)
            .count()
        )
        log.debug(f"rescheduling, found {pending} runnable programs")
        if pending:
            machine.wake_up()

    def __next__(self):
        """Return the highest-priority ready program, else the next to be ready.

        A program is ready when its start_at is 0, None or past. Priority
        ranks the ready ones, even over an earlier start_at, and at equal
        priority a pinned program goes before an unpinned one. A program
        with a future start_at waits for it.

        Only QUEUED programs that existed at the last reschedule are offered.
        """
        session = Session()
        pending = session.query(Program).filter(Program.status == ProgramStatus.QUEUED)
        if self._last_id is not None:
            pending = pending.filter(Program.id <= self._last_id)

        now = self.machine.controller.get_site().mjd()
        program = (
            pending.filter(
                or_(Program.start_at == None, Program.start_at <= now)  # noqa
            )
            .order_by(*_READY_ORDER)
            .first()
        )

        if program is None:
            # nothing ready: the machine waits for the soonest start_at
            program = pending.order_by(*_WAITING_ORDER).first()

        return program

    def done(self, task, status, error=None):
        if error:
            log.debug(f"Error processing program {str(task)}.")
            log.exception(error)
        task.status = status

        self.machine.wake_up()
