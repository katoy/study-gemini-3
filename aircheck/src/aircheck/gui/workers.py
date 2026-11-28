from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Signal

logger = logging.getLogger(__name__)


class WorkerSignals(QObject):
    finished = Signal(object)
    error = Signal(str)


class FunctionWorker(QRunnable):
    """Generic QRunnable that executes a callable off the UI thread."""

    def __init__(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            result = self.fn(*self.args, **self.kwargs)
        except Exception as exc:
            # UI には要約のみ渡すため、スタックトレースはログに残す
            logger.exception("バックグラウンド処理に失敗しました: %r", self.fn)
            self.signals.error.emit(str(exc))
            return
        self.signals.finished.emit(result)
