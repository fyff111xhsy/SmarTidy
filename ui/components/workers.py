"""Qt 后台任务线程池与信号调度工具。

文件作用：
- 基于 `QThreadPool` + `QRunnable` + 主线程亲和的 `_TaskHandle(QObject)` 槽桥接，
  确保所有回调 100% 在 GUI 主线程执行（避免 PySide6 将裸 lambda 连接到信号时在子线程运行）。
- `TaskRunner` 统一持有在途任务强引用，防止 GC 提前回收信号对象，
  并在窗口关闭后安全忽略迟到的回调。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot


class WorkerSignals(QObject):
    """后台任务发射的强类型信号集合。"""

    result = Signal(object)
    error = Signal(str)
    stage = Signal(str)
    progress = Signal(int, int, str)
    finished = Signal()


class FunctionWorker(QRunnable):
    """在 Qt 全局线程池中执行任意同步函数的轻量工作单元。"""

    def __init__(
        self,
        fn: Callable[..., Any],
        *args: Any,
        pass_signals: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.signals = WorkerSignals()
        self._fn = fn
        self._args = args
        self._pass_signals = pass_signals
        self._kwargs = kwargs

    @Slot()
    def run(self) -> None:
        try:
            if self._pass_signals:
                outcome = self._fn(self.signals, *self._args, **self._kwargs)
            else:
                outcome = self._fn(*self._args, **self._kwargs)
        except Exception as exc:  # noqa: BLE001 - 需透传到 UI 线程展示中文报错
            self.signals.error.emit(str(exc))
        else:
            self.signals.result.emit(outcome)
        finally:
            self.signals.finished.emit()


class _TaskHandle(QObject):
    """亲和于 GUI 主线程的槽桥接对象，确保跨线程信号安全投递。"""

    def __init__(
        self,
        runner: TaskRunner,
        worker: FunctionWorker,
        *,
        on_result: Callable[[Any], None] | None,
        on_error: Callable[[str], None] | None,
        on_stage: Callable[[str], None] | None,
        on_progress: Callable[[int, int, str], None] | None,
        on_finished: Callable[[], None] | None,
    ) -> None:
        super().__init__(runner)
        self._runner = runner
        self.worker = worker
        self._on_result = on_result
        self._on_error = on_error
        self._on_stage = on_stage
        self._on_progress = on_progress
        self._on_finished = on_finished

        q = Qt.ConnectionType.QueuedConnection
        worker.signals.result.connect(self._handle_result, q)
        worker.signals.error.connect(self._handle_error, q)
        worker.signals.stage.connect(self._handle_stage, q)
        worker.signals.progress.connect(self._handle_progress, q)
        worker.signals.finished.connect(self._handle_finished, q)

    @Slot(object)
    def _handle_result(self, val: object) -> None:
        if not self._runner.is_closed() and self._on_result is not None:
            self._on_result(val)

    @Slot(str)
    def _handle_error(self, msg: str) -> None:
        if not self._runner.is_closed() and self._on_error is not None:
            self._on_error(msg)

    @Slot(str)
    def _handle_stage(self, msg: str) -> None:
        if not self._runner.is_closed() and self._on_stage is not None:
            self._on_stage(msg)

    @Slot(int, int, str)
    def _handle_progress(self, cur: int, total: int, msg: str) -> None:
        if not self._runner.is_closed() and self._on_progress is not None:
            self._on_progress(cur, total, msg)

    @Slot()
    def _handle_finished(self) -> None:
        self._runner._release(self)
        if not self._runner.is_closed() and self._on_finished is not None:
            self._on_finished()


class TaskRunner(QObject):
    """管理在途后台任务生命周期与关闭守卫的调度器。"""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool.globalInstance()
        self._active: set[_TaskHandle] = set()
        self._closed = False

    def shutdown(self) -> None:
        """标记调度器已关闭，忽略之后到达的任何主线程回调。"""
        self._closed = True

    def is_closed(self) -> bool:
        return self._closed

    def _release(self, handle: _TaskHandle) -> None:
        self._active.discard(handle)
        handle.deleteLater()

    def run(
        self,
        fn: Callable[..., Any],
        *,
        pass_signals: bool = False,
        on_result: Callable[[Any], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_stage: Callable[[str], None] | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_finished: Callable[[], None] | None = None,
    ) -> WorkerSignals:
        """提交函数到 `QThreadPool` 异步执行，并返回信号对象。

        设置 `pass_signals=True` 时会将 `WorkerSignals` 作为首个参数传给 `fn`，
        避免任务启动快于返回赋值而丢失早期阶段/进度信号。
        """
        worker = FunctionWorker(fn, pass_signals=pass_signals)
        handle = _TaskHandle(
            self,
            worker,
            on_result=on_result,
            on_error=on_error,
            on_stage=on_stage,
            on_progress=on_progress,
            on_finished=on_finished,
        )
        self._active.add(handle)
        self._pool.start(worker)
        return worker.signals
