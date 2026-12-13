from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO

from aircheck import APP_DISPLAY_NAME
from aircheck.core.filename import reserve_recording_path
from aircheck.core.models import (
    OutputFormat,
    RecordingJob,
    RecordingProgress,
    RecordingStatus,
    ServiceType,
)
from aircheck.media.hls_prefetch import (
    PrefetchProgress,
    PrefetchResult,
    format_seconds_hms,
    format_size_kb,
    prefetch_hls_vod,
)
from aircheck.media.player import _format_header_lines, validate_stream_url

logger = logging.getLogger(__name__)

PROGRESS_RE = re.compile(
    r"size=\s*(?P<size>\S+)\s+time=\s*(?P<time>\S+)\s+bitrate=\s*(?P<bitrate>\S+)(?:\s+speed=\s*(?P<speed>\S+))?"
)

ProgressCallback = Callable[[RecordingProgress], None]
PostUploadCallback = Callable[[Path], None]

RECONNECT_DELAY_MAX_SEC = 30
HTTP_RW_TIMEOUT_USEC = 15_000_000  # 15秒（マイクロ秒単位）
LOCAL_PLAYLIST_PROTOCOLS = "file,http,https,tcp,tls,crypto"
MP3_BITRATE = "320k"  # MP3 規格上の最大ビットレート
MP3_ENCODER_QUALITY = 0  # LAME の -q 0（最も高品質なアルゴリズム）
MAX_STDERR_LINE_BYTES = 65_536
MAX_COMPLETED_JOBS = 100


def build_ffmpeg_command(
    ffmpeg_path: str,
    stream_url: str,
    output_path: Path,
    output_format: OutputFormat,
    headers: dict[str, str] | None = None,
    duration_sec: int | None = None,
    title: str = "",
    artist: str = "",
    album: str = "",
) -> list[str]:
    """Construct the ffmpeg command line for recording HLS streams to m4a or mp3."""
    validate_stream_url(stream_url)
    cmd: list[str] = [ffmpeg_path, "-y", "-stats", "-stats_period", "0.5"]

    if headers:
        cmd.extend(["-headers", _format_header_lines(headers)])

    # 長時間録音中の一時的な回線断で録音が終了しないよう再接続を有効にする
    # （reconnect 系は http プロトコルのオプションなのでローカル入力には付けない）
    # -reconnect_streamed は radiko のプレイリスト応答の EOF でも再接続を繰り返し
    # 録音が終わらなくなるため使わない（2026-11 実地確認）
    if stream_url.startswith(("http://", "https://")):
        cmd.extend(
            [
                "-rw_timeout",
                str(HTTP_RW_TIMEOUT_USEC),
                "-http_persistent",
                "1",
                "-reconnect",
                "1",
                "-reconnect_on_network_error",
                "1",
                "-reconnect_on_http_error",
                "5xx",
                "-reconnect_delay_max",
                str(RECONNECT_DELAY_MAX_SEC),
            ]
        )
    elif stream_url.endswith(".m3u8"):
        # ローカルのプレイリスト（タイムフリー高速録音用）から https のセグメントを読むため許可する
        cmd.extend(["-protocol_whitelist", LOCAL_PLAYLIST_PROTOCOLS])
    cmd.extend(["-http_seekable", "0", "-i", stream_url])

    if duration_sec is not None and duration_sec > 0:
        cmd.extend(["-t", str(duration_sec)])

    cmd.append("-vn")

    if output_format == OutputFormat.MP3:
        # MP3 は再エンコードになるため、最大ビットレート固定 + エンコーダ品質最高で劣化を最小にする
        cmd.extend(
            [
                "-codec:a",
                "libmp3lame",
                "-b:a",
                MP3_BITRATE,
                "-compression_level",
                str(MP3_ENCODER_QUALITY),
            ]
        )
    else:
        # M4A は配信された AAC をそのまま格納する（無劣化。これ以上の品質はない）
        cmd.extend(["-acodec", "copy", "-bsf:a", "aac_adtstoasc", "-movflags", "faststart"])

    if title:
        cmd.extend(["-metadata", f"title={title}"])
    if artist:
        cmd.extend(["-metadata", f"artist={artist}"])
    if album:
        cmd.extend(["-metadata", f"album={album}"])

    cmd.append(str(output_path.resolve()))
    return cmd


def parse_ffmpeg_progress(line: str, job_id: str, output_path: Path | None = None) -> RecordingProgress | None:
    """Parse an ffmpeg stderr status line into a RecordingProgress instance."""
    m = PROGRESS_RE.search(line)
    if not m:
        return None
    return RecordingProgress(
        job_id=job_id,
        status=RecordingStatus.RECORDING,
        size=m.group("size"),
        time=m.group("time"),
        bitrate=m.group("bitrate"),
        speed=m.group("speed") or "",
        output_path=output_path,
    )


def _should_prefetch(stream_url: str, service: ServiceType, is_timefree: bool) -> bool:
    """並列セグメントプリフェッチを試みるべき録音ソースかを判定する。"""
    if not stream_url.startswith(("http://", "https://")):
        return stream_url.endswith(".m3u8")
    return is_timefree or service in (ServiceType.RADIRU_ONDEMAND, ServiceType.RADIRU_GOGAKU)


def _cleanup_temp_playlist(stream_url: str) -> None:
    """radiko タイムフリー用の一時プレイリスト（aircheck-tf-*.m3u8）があれば削除する。"""
    if stream_url.startswith(("http://", "https://")):
        return
    try:
        temp_root = Path(tempfile.gettempdir()).resolve()
        resolved = Path(stream_url).resolve()
    except OSError:
        return
    if resolved.parent == temp_root and resolved.name.startswith("aircheck-tf-") and resolved.suffix == ".m3u8":
        resolved.unlink(missing_ok=True)


def _iter_stderr_lines(stderr: IO[bytes]) -> Iterator[str]:
    """ffmpeg の stderr 出力を \\r / \\n 区切りで 1 行ずつ返す（異常長行は切り詰める）。"""
    buf = b""
    while True:
        chunk = stderr.read(256)
        if not chunk:
            if buf:
                line = buf.decode("utf-8", errors="replace").strip()
                if line:
                    yield line
            break
        buf += chunk
        if len(buf) > MAX_STDERR_LINE_BYTES:
            buf = buf[-MAX_STDERR_LINE_BYTES:]
        while b"\r" in buf or b"\n" in buf:
            idx_r = buf.find(b"\r")
            idx_n = buf.find(b"\n")
            split_at = min(i for i in (idx_r, idx_n) if i != -1)
            raw_line = buf[:split_at]
            buf = buf[split_at + 1 :]
            line = raw_line.decode("utf-8", errors="replace").strip()
            if line:
                yield line


class RadioRecorder:
    """Manages one or more concurrent ffmpeg recording processes."""

    def __init__(self, ffmpeg_path: str = "ffmpeg") -> None:
        self.ffmpeg_path = ffmpeg_path
        self._lock = threading.Lock()
        self._jobs: dict[str, RecordingJob] = {}
        self._procs: dict[str, subprocess.Popen[bytes]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._canceled: set[str] = set()

    def list_jobs(self) -> list[RecordingJob]:
        with self._lock:
            return list(self._jobs.values())

    def get_job(self, job_id: str) -> RecordingJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def _spawn_ffmpeg(
        self,
        job: RecordingJob,
        stream_url: str,
        headers: dict[str, str] | None,
    ) -> subprocess.Popen[bytes]:
        cmd = build_ffmpeg_command(
            ffmpeg_path=self.ffmpeg_path,
            stream_url=stream_url,
            output_path=job.output_path,
            output_format=job.output_format,
            headers=headers,
            duration_sec=job.duration_sec,
            title=job.title,
            artist=job.station_name,
            album=APP_DISPLAY_NAME,
        )
        return subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

    def start_recording(
        self,
        *,
        title: str,
        station_name: str,
        service: ServiceType,
        stream_url: str,
        output_path: Path,
        output_format: OutputFormat = OutputFormat.M4A,
        headers: dict[str, str] | None = None,
        duration_sec: int | None = None,
        is_timefree: bool = False,
        on_progress: ProgressCallback | None = None,
        post_upload: PostUploadCallback | None = None,
        on_recorded: PostUploadCallback | None = None,
        auto_rename: bool = False,
    ) -> RecordingJob:
        output_path = reserve_recording_path(output_path, auto_rename=auto_rename)
        job_id = uuid.uuid4().hex[:8]
        job = RecordingJob(
            job_id=job_id,
            title=title,
            station_name=station_name,
            service=service,
            stream_url=stream_url,
            output_path=output_path,
            output_format=output_format,
            headers=dict(headers or {}),
            duration_sec=duration_sec,
            is_timefree=is_timefree,
            status=RecordingStatus.RECORDING,
        )

        if _should_prefetch(stream_url, service, is_timefree):
            cancel_event = threading.Event()
            with self._lock:
                self._jobs[job_id] = job
                self._cancel_events[job_id] = cancel_event
            worker = threading.Thread(
                target=self._run_prefetch_and_record,
                args=(job, cancel_event, on_progress, post_upload, on_recorded),
                daemon=True,
            )
            try:
                worker.start()
            except Exception:
                with self._lock:
                    self._jobs.pop(job_id, None)
                    self._cancel_events.pop(job_id, None)
                output_path.unlink(missing_ok=True)
                raise
            return job

        try:
            proc = self._spawn_ffmpeg(job, stream_url, headers)
        except Exception:
            output_path.unlink(missing_ok=True)
            raise

        with self._lock:
            self._jobs[job_id] = job
            self._procs[job_id] = proc

        worker = threading.Thread(
            target=self._monitor_process,
            args=(job, proc, on_progress, post_upload, on_recorded),
            daemon=True,
        )
        try:
            worker.start()
        except Exception:
            self._terminate_process(proc)
            with self._lock:
                self._jobs.pop(job_id, None)
                self._procs.pop(job_id, None)
            output_path.unlink(missing_ok=True)
            raise
        return job

    def _run_prefetch_and_record(
        self,
        job: RecordingJob,
        cancel_event: threading.Event,
        on_progress: ProgressCallback | None,
        post_upload: PostUploadCallback | None = None,
        on_recorded: PostUploadCallback | None = None,
    ) -> None:
        prefetched: PrefetchResult | None = None
        try:
            def _on_prefetch_progress(p: PrefetchProgress) -> None:
                speed_x = p.downloaded_seconds / p.elapsed_seconds
                bitrate_kbps = (p.downloaded_bytes * 8.0) / max(1.0, p.downloaded_seconds) / 1000.0
                prog = RecordingProgress(
                    job_id=job.job_id,
                    status=RecordingStatus.RECORDING,
                    size=format_size_kb(p.downloaded_bytes),
                    time=format_seconds_hms(p.downloaded_seconds),
                    bitrate=f"{bitrate_kbps:.1f}kbits/s",
                    speed=f"{speed_x:.1f}x",
                    output_path=job.output_path,
                )
                job.progress = prog
                if on_progress:
                    on_progress(prog)

            try:
                prefetched = prefetch_hls_vod(
                    job.stream_url,
                    headers=job.headers or None,
                    duration_sec=job.duration_sec,
                    cancel_event=cancel_event,
                    on_progress=_on_prefetch_progress,
                )
            except Exception as exc:
                logger.warning("並列セグメント取得に失敗したため通常録音に切り替えます: %s", exc)
                prefetched = None

            if cancel_event.is_set():
                with self._lock:
                    self._cancel_events.pop(job.job_id, None)
                self._finish_job(job, RecordingStatus.CANCELED, "", on_progress)
                return

            effective_url = str(prefetched.playlist_path) if prefetched else job.stream_url
            effective_headers = None if prefetched else (job.headers or None)

            try:
                proc = self._spawn_ffmpeg(job, effective_url, effective_headers)
            except Exception as exc:
                logger.exception("ffmpeg の起動に失敗しました")
                self._finish_job(job, RecordingStatus.ERROR, f"ffmpeg の起動に失敗しました: {exc}", on_progress)
                return

            canceled_before_register = False
            with self._lock:
                if cancel_event.is_set() or job.job_id in self._canceled:
                    canceled_before_register = True
                else:
                    self._procs[job.job_id] = proc
            if canceled_before_register:
                self._terminate_process(proc)
                self._finish_job(job, RecordingStatus.CANCELED, "", on_progress)
                return

            self._monitor_process(job, proc, on_progress, post_upload, on_recorded)
        finally:
            with self._lock:
                self._cancel_events.pop(job.job_id, None)
            if prefetched is not None:
                shutil.rmtree(prefetched.temp_dir, ignore_errors=True)
            _cleanup_temp_playlist(job.stream_url)

    @staticmethod
    def _terminate_process(proc: subprocess.Popen[bytes], timeout: float = 2.0) -> None:
        """子プロセスを安全に停止・回収し、標準入出力パイプを閉じる。"""
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        pass
        except OSError:
            pass
        for pipe in (proc.stdin, proc.stderr):
            if pipe is not None and hasattr(pipe, "fileno"):
                try:
                    pipe.fileno()
                    pipe.close()
                except (OSError, ValueError):
                    pass

    def _prune_completed_jobs_locked(self) -> None:
        """完了済みジョブの保持数を上限内に収め、メモリ・トークン滞留を防ぐ。"""
        terminal = (RecordingStatus.FINISHED, RecordingStatus.CANCELED, RecordingStatus.ERROR)
        done_ids = [jid for jid, j in self._jobs.items() if j.status in terminal]
        overflow = len(done_ids) - MAX_COMPLETED_JOBS
        if overflow > 0:
            for jid in done_ids[:overflow]:
                self._jobs.pop(jid, None)
                self._canceled.discard(jid)

    def _finish_job(
        self,
        job: RecordingJob,
        final_status: RecordingStatus,
        err_msg: str,
        on_progress: ProgressCallback | None,
    ) -> None:
        if final_status in (RecordingStatus.CANCELED, RecordingStatus.ERROR):
            try:
                if job.output_path.is_file() and job.output_path.stat().st_size == 0:
                    job.output_path.unlink()
            except OSError:
                logger.warning("空の録音ファイルを削除できませんでした: %s", job.output_path)
        if final_status in (RecordingStatus.FINISHED, RecordingStatus.CANCELED, RecordingStatus.ERROR):
            # 認証トークン等をメモリに長期間残さない
            job.headers.clear()
        prev = job.progress
        final_progress = RecordingProgress(
            job_id=job.job_id,
            status=final_status,
            size=prev.size if prev else "",
            time=prev.time if prev else "00:00:00.00",
            bitrate=prev.bitrate if prev else "",
            speed=prev.speed if prev else "",
            output_path=job.output_path,
            error_message=err_msg,
        )
        job.progress = final_progress
        job.status = final_status
        if final_status in (RecordingStatus.FINISHED, RecordingStatus.CANCELED, RecordingStatus.ERROR):
            with self._lock:
                self._prune_completed_jobs_locked()
        if on_progress:
            try:
                on_progress(final_progress)
            except Exception:
                logger.exception("録音完了コールバックの実行中にエラーが発生しました: %s", job.job_id)

    def stop_recording(self, job_id: str, timeout: float = 5.0) -> None:
        with self._lock:
            cancel_ev = self._cancel_events.get(job_id)
            proc = self._procs.get(job_id)
            if cancel_ev is None and proc is None:
                return
            self._canceled.add(job_id)

        if cancel_ev is not None:
            cancel_ev.set()

        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.write(b"q\n")
                    proc.stdin.flush()
            except OSError:
                pass
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        pass

    def stop_all(self) -> None:
        with self._lock:
            ids = list(set(self._procs.keys()) | set(self._cancel_events.keys()))
        for jid in ids:
            self.stop_recording(jid)

    def _monitor_process(
        self,
        job: RecordingJob,
        proc: subprocess.Popen[bytes],
        on_progress: ProgressCallback | None,
        post_upload: PostUploadCallback | None = None,
        on_recorded: PostUploadCallback | None = None,
    ) -> None:
        last_error_lines: list[str] = []
        returncode: int = -1
        try:
            if proc.stderr is not None:
                for line in _iter_stderr_lines(proc.stderr):
                    progress = parse_ffmpeg_progress(line, job.job_id, job.output_path)
                    if progress is not None:
                        job.progress = progress
                        if on_progress:
                            try:
                                on_progress(progress)
                            except Exception:
                                logger.exception("進捗コールバックの実行中にエラーが発生しました: %s", job.job_id)
                    else:
                        last_error_lines.append(line)
                        if len(last_error_lines) > 10:
                            last_error_lines.pop(0)

            returncode = proc.wait()
        except Exception as exc:
            logger.exception("ffmpeg 監視スレッドで予期しないエラーが発生しました: %s", job.job_id)
            self._terminate_process(proc)
            with self._lock:
                self._procs.pop(job.job_id, None)
            self._finish_job(job, RecordingStatus.ERROR, f"録音監視中にエラーが発生しました: {exc}", on_progress)
            return
        finally:
            for pipe in (proc.stdin, proc.stderr):
                if pipe is not None and hasattr(pipe, "fileno"):
                    try:
                        pipe.fileno()
                        pipe.close()
                    except (OSError, ValueError):
                        pass

        with self._lock:
            was_canceled = job.job_id in self._canceled
            self._procs.pop(job.job_id, None)

        has_saved_output = (
            returncode == 0
            and job.output_path.is_file()
            and job.output_path.stat().st_size > 0
        )

        if returncode == 0 and (not was_canceled or has_saved_output):
            if post_upload is not None:
                self._finish_job(job, RecordingStatus.UPLOADING, "", on_progress)
                try:
                    post_upload(job.output_path)
                except Exception as exc:
                    logger.exception("録音後のアップロードに失敗しました: %s", job.output_path)
                    self._finish_job(
                        job,
                        RecordingStatus.ERROR,
                        f"録音後処理に失敗しました（ローカルに保存済み）: {exc}",
                        on_progress,
                    )
                    return
            elif on_recorded is not None:
                try:
                    on_recorded(job.output_path)
                except Exception as exc:
                    logger.exception("録音後処理（一覧更新など）に失敗しました: %s", job.output_path)
                    self._finish_job(
                        job,
                        RecordingStatus.ERROR,
                        f"録音後処理に失敗しました（ローカルに保存済み）: {exc}",
                        on_progress,
                    )
                    return
            final_status = RecordingStatus.CANCELED if was_canceled else RecordingStatus.FINISHED
            err_msg = ""
        elif was_canceled:
            final_status = RecordingStatus.CANCELED
            err_msg = ""
        else:
            final_status = RecordingStatus.ERROR
            err_msg = "\n".join(last_error_lines[-3:]) or f"ffmpeg exited with code {returncode}"

        self._finish_job(job, final_status, err_msg, on_progress)
