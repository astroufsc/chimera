class IScheduler:
    def reschedule(self, machine):
        """
        Re-schedule using current database state. This will setup a
        timer to wakeup the Machine to process the next runnable task.

        Reschedule runs only phase-one scheduling,
        date/observability. So, may not be possible to process the new
        scheduled items because of realtime constraints.
        """

    def __next__(self):
        """
        Called to get next runnable task after run phase-two
        scheduling on the current runqueue. It may use 'now'
        information to see if we are laggy according to our last
        reschedule and cut non-runnable items or reschedule again.
        """

    def done(self, task, status, error=None):
        """
        Called when 'task' ends, with the ProgramStatus it ended with
        (DONE, FAILED, ABORTED or EXPIRED) and the error that ended it,
        if any. The caller commits the task's session.
        """
