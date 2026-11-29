from __future__ import annotations

import html
import logging
import threading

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

logger = logging.getLogger(__name__)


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


def _format_duration_hms(seconds: int) -> str:
    h, rem = divmod(max(0, seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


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
        self._stopping = False
        self._closed = False

        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(APP_DISPLAY_NAME)
        self.setFixedSize(300, 100)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(7, 8, 7, 6)
        layout.setSpacing(6)

        full_title = f"録音中:〈{job.station_name}〉{job.title}"
        self.title_label = QLabel(self)
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setToolTip(html.escape(full_title))
        self.title_label.setStyleSheet("font-size: 13px;")
        fm = self.title_label.fontMetrics()
        self.title_label.setText(fm.elidedText(full_title, Qt.TextElideMode.ElideRight, 284))
        layout.addWidget(self.title_label)

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setFixedHeight(18)
        self.progress_bar.setTextVisible(False)
        if job.duration_sec and job.duration_sec > 0:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
        else:
            self.progress_bar.setRange(0, 0)
        layout.addWidget(self.progress_bar)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(6)

        self.info_label = QLabel("録音開始待ち", self)
        self.info_label.setTextFormat(Qt.TextFormat.PlainText)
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
        if self._closed:
            return
        try:
            self.progress_signal.emit(progress)
        except RuntimeError:
            pass

    def _apply_progress(self, progress: RecordingProgress) -> None:
        if self._closed or progress.job_id != self.job.job_id:
            return

        if progress.status == RecordingStatus.RECORDING:
            time_str = progress.time or "00:00:00"
            speed_str = progress.speed or "-"
            if self.job.duration_sec and self.job.duration_sec > 0:
                total_str = _format_duration_hms(self.job.duration_sec)
                self.info_label.setText(f"{time_str.split('.')[0]} / {total_str} ({speed_str})")
                sec = _parse_time_seconds(time_str)
                if sec is not None:
                    pct = max(0, min(100, int((sec / self.job.duration_sec) * 100)))
                    self.progress_bar.setValue(pct)
            else:
                self.info_label.setText(f"時間 : {time_str} | 速度 : {speed_str}")
        elif progress.status == RecordingStatus.UPLOADING:
            self.progress_bar.setRange(0, 0)
            self.info_label.setText("Google Drive にアップロード中...")
            self.cancel_btn.setEnabled(False)
        elif progress.status == RecordingStatus.FINISHED:
            self.cancel_btn.setEnabled(True)
            self._mark_done("録音を終了しました。")
        elif progress.status == RecordingStatus.CANCELED:
            self.cancel_btn.setEnabled(True)
            self._mark_done("キャンセルされました")
        elif progress.status == RecordingStatus.ERROR:
            self.cancel_btn.setEnabled(True)
            msg = progress.error_message or "録音できませんでした。"
            first_line = msg.splitlines()[0].strip()
            short = f"エラー: {first_line}" if first_line else "録音できませんでした。"
            fm = self.info_label.fontMetrics()
            self._mark_done(fm.elidedText(short, Qt.TextElideMode.ElideRight, 190))
            self.info_label.setToolTip(html.escape(msg))

    def _mark_done(self, message: str) -> None:
        self._finished = True
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.info_label.setText(message)
        self.cancel_btn.setText("閉じる")

    def _request_stop_async(self) -> None:
        if self._stopping or self._finished:
            return
        self._stopping = True
        self.cancel_btn.setEnabled(False)
        self.info_label.setText("録音を終了しています...")

        def _stop_worker() -> None:
            try:
                self.recorder.stop_recording(self.job.job_id)
            except Exception as exc:
                logger.exception("録音の停止処理に失敗しました: %s", self.job.job_id)
                self.handle_progress_from_thread(
                    RecordingProgress(
                        job_id=self.job.job_id,
                        status=RecordingStatus.ERROR,
                        output_path=self.job.output_path,
                        error_message=f"停止処理に失敗しました: {exc}",
                    )
                )

        threading.Thread(target=_stop_worker, daemon=True).start()

    def _on_cancel_or_close(self) -> None:
        if self._finished:
            self.close()
        else:
            self._request_stop_async()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._closed = True
        if not self._finished and not self._stopping:
            self._stopping = True
            threading.Thread(
                target=self.recorder.stop_recording,
                args=(self.job.job_id,),
                daemon=True,
            ).start()
        super().closeEvent(event)
