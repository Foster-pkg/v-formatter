from functools import partial
from typing import Callable

from loguru import logger
from PySide6.QtCore import QObject, QRunnable, Qt, Signal, Slot

from vformatter.workers.task_worker import TaskWorker


class TaskScheduler:
    def __init__(self) -> None:
        self._tasks: list[TaskWorker] = []

    def add_task(
        self,
        callback: Callable[..., None],
        interval_s: int = 0,
        *callback_args,
        **callback_kwargs,
    ) -> TaskWorker:
        worker = TaskWorker(
            callback,
            interval_s,
            *callback_args,
            **callback_kwargs,
        )

        self._tasks.append(worker)
        worker.start()

        return worker

    def stop_all(self) -> None:
        for worker in self._tasks:
            worker.stop()


class Runnable(QRunnable):
    """A callable for QThreadPool. It must not touch widgets: hand results to ``GuiInvoker``."""

    def __init__(self, func: Callable, *args, **kwargs) -> None:
        super().__init__()
        self.func = func
        self.args = args
        self.kwargs = kwargs

    @Slot()
    def run(self):
        try:
            self.func(*self.args, **self.kwargs)
        except Exception:
            # QThreadPool drops exceptions silently.
            logger.exception("Background task {} failed", getattr(self.func, "__name__", self.func))


class GuiInvoker(QObject):
    """Runs callables in the thread that created it (the GUI thread) from any thread.

    Qt widgets may only be used from the GUI thread; a worker posts its result here.
    """

    _invoke = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._invoke.connect(self._run, Qt.ConnectionType.QueuedConnection)

    def call(self, func: Callable, *args, **kwargs) -> None:
        self._invoke.emit(partial(func, *args, **kwargs))

    @Slot(object)
    def _run(self, func: Callable) -> None:
        try:
            func()
        except Exception:
            logger.exception("GUI callback {} failed", func)
