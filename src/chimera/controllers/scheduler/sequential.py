import logging

from sqlalchemy import case, desc, func, or_

from chimera.controllers.scheduler.ischeduler import IScheduler
from chimera.controllers.scheduler.model import Program, Session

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

#: No site clock (bare test harnesses): sort by start_at.
_STATIC_ORDER = (
    Program.start_at.asc().nullsfirst(),
    desc(Program.priority),
    Program.id.asc(),
)


class SequentialScheduler(IScheduler):
    def __init__(self):
        self.machine = None
        # highest program id at the last reschedule: rows added later wait
        # for the next one, as `chimera-sched --append` says
        self._last_id = None
        # ids of programs that failed since the last reschedule, skipped by
        # __next__ so a failing program cannot hold the machine
        self._deferred = set()

    def reschedule(self, machine):
        self.machine = machine
        self._deferred = set()

        session = Session()
        self._last_id = session.query(func.max(Program.id)).scalar() or 0
        pending = (
            session.query(Program).filter(Program.finished == False).count()  # noqa
        )
        log.debug(f"rescheduling, found {pending} runnable programs")
        if pending:
            machine.wake_up()

    def _now_mjd(self):
        try:
            return float(self.machine.controller.get_site().mjd())
        except Exception:
            log.exception("No site clock available; using the static time order.")
            return None

    def __next__(self):
        """Return the highest-priority ready program, else the next to be ready.

        A program is ready when its start_at is 0, None or past. Priority
        ranks the ready ones, even over an earlier start_at, and at equal
        priority a pinned program goes before an unpinned one. A program
        with a future start_at waits, so a morning flat cannot hold up the
        night (2026-07-22), and an unpinned chain cannot starve an overdue
        pinned program (opd-40, 2026-07-28).

        Only programs that existed at the last reschedule are offered, and
        those that failed since then are skipped.
        """
        session = Session()
        pending = session.query(Program).filter(Program.finished == False)  # noqa
        if self._last_id is not None:
            pending = pending.filter(Program.id <= self._last_id)
        if self._deferred:
            pending = pending.filter(Program.id.notin_(self._deferred))

        now = self._now_mjd()
        if now is None:
            return pending.order_by(*_STATIC_ORDER).first()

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

    def done(self, task, error=None):
        if error:
            log.debug(f"Error processing program {str(task)}.")
            log.exception(error)
            self._deferred.add(task.id)
        else:
            task.finished = True

        self.machine.wake_up()
