"""Desktop background work and capture lifecycle independent of Qt widgets."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread

from .diagnostics import calculation_failure

class DesktopJobs:
    def __init__(self, capacity=32, *, timings=None, name="desktop"):
        self.capacity = capacity
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio")
        self.pending = []
        self.closed = False
        self.timings = timings
        self.name = name

    def submit(self, action, completed):
        if self.closed or len(self.pending) >= self.capacity:
            return False
        future = self.executor.submit(self.timings.call, self.name, action) if self.timings else self.executor.submit(action)
        self.pending.append((future, completed))
        if self.timings:
            self.timings.queue(self.name, len(self.pending))
        return True

    def ready(self):
        ready, pending = [], []
        for job in self.pending:
            (ready if job[0].done() else pending).append(job)
        self.pending = pending
        if self.timings:
            self.timings.queue(self.name, len(self.pending))
        return ready

    def shutdown(self):
        if not self.closed:
            self.closed = True
            self.executor.shutdown(wait=False, cancel_futures=True)
            self.pending.clear()
            if self.timings:
                self.timings.queue(self.name, 0)


class ResearchJobs(DesktopJobs):
    def __init__(self, timings=None):
        super().__init__(capacity=1, timings=timings, name="research")
        self.cancel = Event()

    def submit(self, action, completed):
        if self.closed or self.pending:
            return False
        self.cancel.clear()
        return super().submit(action, completed)

    def shutdown(self):
        self.cancel.set()
        super().shutdown()


class CaptureWorker:
    def __init__(self, timings=None):
        self.stop = Event()
        self.worker = None
        self.controls = None
        self.timings = timings

    @property
    def running(self):
        return bool(self.worker and self.worker.is_alive())

    @property
    def active(self):
        return self.running and not self.stop.is_set()

    def start(self, operation, initialize, status, clear_pairing, controls=None):
        if self.running:
            return False
        self.stop.clear()
        self.controls = controls

        def work():
            try:
                initialize()
                operation(self.stop)
                status("Capture stopped")
            except Exception as error:
                failure = calculation_failure(error)
                status(f"Capture failed · {failure.code} · {failure.detail}")
            finally:
                clear_pairing()

        action = (lambda: self.timings.call("capture", work)) if self.timings else work
        self.worker = Thread(target=action, name="chrome-capture")
        self.worker.start()
        return True

    def request_stop(self, defer):
        if self.stop.is_set():
            return
        running = self.worker
        if self.controls and self.controls.issue("disconnect"):
            def finish():
                if self.worker is running:
                    self.stop.set()
            defer(finish)
        else:
            self.stop.set()
