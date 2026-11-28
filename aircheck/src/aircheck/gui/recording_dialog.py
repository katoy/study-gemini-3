from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from aircheck import APP_DISPLAY_NAME
from aircheck.core.models import RecordingJob, RecordingProgress, RecordingStatus
from aircheck.media.recorder import RadioRecorder


def _parse_time_seconds(time_str: str) -> float | None:
    """Parse ffmpeg HH:MM:SS.xx string into seconds."""
    if not time_str or ":" not in time_str:
        return None
    parts = time_str.split(":")
    if len(parts) != 3:
        return None
    try:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except ValueError:
        return None


class RecordingDialog(QDialog):
    """録音の進捗を表示する 300x100 のウィンドウ。"""

    progress_signal = Signal(object)  # RecordingProgress

    def __init__(
        self,
        recorder: RadioRecorder,
        job: RecordingJob,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.recorder = recorder
        self.job = job
        self._finished = False

        self.setWindowTitle(APP_DISPLAY_NAME)
        self.setFixedSize(300, 100)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(7, 8, 7, 6)
        layout.setSpacing(6)

        full_title = f"録音中:〈{job.station_name}〉{job.title}"
        self.title_label = QLabel(full_title, self)
        self.title_label.setToolTip(full_title)
        self.title_label.setStyleSheet("font-size: 13px;")
        fm = self.title_label.fontMetrics()
        self.title_label.setText(fm.elidedText(full_title, Qt.TextElideMode.ElideRight, 284))
        layout.addWidget(self.title_label)

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setFixedHeight(18)
        self.progress_bar.setTextVisible(False)
        if job.is_timefree and job.duration_sec and job.duration_sec > 0:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
        else:
            self.progress_bar.setRange(0, 0)
        layout.addWidget(self.progress_bar)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(6)

        self.info_label = QLabel("録音開始待ち", self)
        self.info_label.setStyleSheet("font-size: 12px;")
        bottom_row.addWidget(self.info_label, stretch=1)

        self.cancel_btn = QPushButton("録音終了", self)
        self.cancel_btn.setFixedWidth(89)
        self.cancel_btn.clicked.connect(self._on_cancel_or_close)
        bottom_row.addWidget(self.cancel_btn)

        layout.addLayout(bottom_row)

        self.progress_signal.connect(self._apply_progress)

    def handle_progress_from_thread(self, progress: RecordingProgress) -> None:
        """Thread-safe entry point called from RadioRecorder monitor thread."""
        self.progress_signal.emit(progress)

    def _apply_progress(self, progress: RecordingProgress) -> None:
        if progress.job_id != self.job.job_id:
            return

        if progress.status == RecordingStatus.RECORDING:
            time_str = progress.time or "00:00:00"
            speed_str = progress.speed or "-"
            self.info_label.setText(f"時間 : {time_str} | 速度 : {speed_str}")
            if self.job.is_timefree and self.job.duration_sec and self.job.duration_sec > 0:
                sec = _parse_time_seconds(time_str)
                if sec is not None:
                    pct = max(0, min(100, int((sec / self.job.duration_sec) * 100)))
                    self.progress_bar.setValue(pct)
        elif progress.status == RecordingStatus.FINISHED:
            self._mark_done("録音を終了しました。")
        elif progress.status == RecordingStatus.CANCELED:
            self._mark_done("キャンセルされました")
        elif progress.status == RecordingStatus.ERROR:
            msg = progress.error_message or "録音できませんでした。"
            self._mark_done("録音できませんでした。")
            self.info_label.setToolTip(msg)

    def _mark_done(self, message: str) -> None:
        self._finished = True
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.info_label.setText(message)
        self.cancel_btn.setText("閉じる")

    def _on_cancel_or_close(self) -> None:
        if self._finished:
            self.close()
        else:
            self.cancel_btn.setEnabled(False)
            self.info_label.setText("録音を終了しています...")
            self.recorder.stop_recording(self.job.job_id)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if not self._finished:
            self.recorder.stop_recording(self.job.job_id)
        super().closeEvent(event)
