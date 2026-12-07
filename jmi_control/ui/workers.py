import threading
import traceback

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

SUP_LOCK = threading.Lock()
_ACTIVE: set = set()  # strong refs so Python never collects a job (and its signals) while it runs
_ACTIVE_LOCK = threading.Lock()


class _Signals(QObject):
    done = Signal(object)
    error = Signal(str)


class Job(QRunnable):
    """Run a callable off the UI thread; supervisor calls are serialised with SUP_LOCK."""

    def __init__(self, fn, *args, lock=True, **kwargs):
        super().__init__()
        self.fn, self.args, self.kwargs, self.lock = fn, args, kwargs, lock
        self.signals = _Signals()

    def run(self):
        try:
            if self.lock:
                with SUP_LOCK:
                    res = self.fn(*self.args, **self.kwargs)
            else:
                res = self.fn(*self.args, **self.kwargs)
            self._emit(self.signals.done, res)
        except Exception as exc:  # noqa: BLE001
            self._emit(self.signals.error, f"{exc}\n{traceback.format_exc()[-1500:]}")
        finally:
            with _ACTIVE_LOCK:
                _ACTIVE.discard(self)

    @staticmethod
    def _emit(sig, value):
        try:
            sig.emit(value)
        except RuntimeError:  # receiver gone (application shutting down)
            pass


def run_bg(fn, *args, on_done=None, on_error=None, lock=True, **kwargs):
    job = Job(fn, *args, lock=lock, **kwargs)
    if on_done:
        job.signals.done.connect(on_done)
    if on_error:
        job.signals.error.connect(on_error)
    job.setAutoDelete(False)
    with _ACTIVE_LOCK:
        _ACTIVE.add(job)
    QThreadPool.globalInstance().start(job)
    return job
