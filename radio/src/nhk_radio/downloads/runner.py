"""yt-dlp サブプロセス実行と進捗解析。"""

import collections
import logging
import os
import re
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Iterable
from contextlib import suppress
from pathlib import Path
from typing import Any

from ..constants import YTDLP_CONCURRENT_FRAGMENTS, YTDLP_SOCKET_TIMEOUT
from .filesystem import MEDIA_EXTENSIONS

logger = logging.getLogger(__name__)

# 失敗時のログに残す、yt-dlp の出力の末尾の行数
OUTPUT_TAIL_LINES = 20
# 出力を読み終えた後、yt-dlp の終了を待つ秒数
PROCESS_EXIT_TIMEOUT_SECONDS = 120
# 停止を求めた後、yt-dlp の終了を待つ秒数
PROCESS_STOP_TIMEOUT_SECONDS = 10
# キャンセル監視スレッドがキャンセルを確かめる間隔 (秒)
CANCEL_POLL_INTERVAL_SECONDS = 0.1


def _yt_dlp_command(
    url: str,
    output_template: str,
    *,
    audio_only: bool,
    newline: bool = False,
    max_items: int | None = None,
    force_overwrites: bool = False,
    print_filepath: bool = False,
) -> list[str]:
    cmd = ["yt-dlp"]
    if newline:
        cmd.append("--newline")
    # AES-128 暗号化 HLS ストリームで ffmpeg が aac_adtstoasc フィルタに失敗するのを防ぐ
    cmd.append("--hls-use-mpegts")
    if force_overwrites:
        cmd.append("--force-overwrites")
    if print_filepath:
        cmd += ["--print", "after_move:filepath", "--progress"]
    # HLS フラグメントの並列ダウンロードとソケットタイムアウトを設定
    cmd += ["--concurrent-fragments", str(YTDLP_CONCURRENT_FRAGMENTS)]
    cmd += ["--socket-timeout", str(YTDLP_SOCKET_TIMEOUT)]
    if audio_only:
        cmd += ["-x", "--audio-format", "mp3", "--audio-quality", "0"]
    cmd += ["-o", output_template]
    if max_items:
        cmd += ["--playlist-end", str(max_items)]
    else:
        cmd.append("--no-playlist")
    # `-` で始まる URL をオプションと解釈させないよう、`--` の後に置く (L4)
    cmd += ["--", url]
    return cmd


def output_template(output_dir: Path, filename_template: str) -> str:
    """保存先ディレクトリとファイル名テンプレートから yt-dlp の出力テンプレートを作る。

    ディレクトリ名の `%` は yt-dlp のテンプレート記法と衝突するため `%%` にエスケープする (L4)。

    Args:
        output_dir: 保存先ディレクトリ。
        filename_template: yt-dlp のファイル名テンプレート (エスケープ済み)。

    Returns:
        `-o` に渡す出力テンプレート。
    """
    return str(Path(str(output_dir).replace("%", "%%")) / filename_template)


def program_download_command(
    url: str, output_template: str, *, audio_only: bool, max_items: int | None
) -> list[str]:
    """番組の回をまとめて保存する yt-dlp コマンドを作る (CLI 用)。

    Args:
        url: 番組の URL。
        output_template: `-o` に渡す出力テンプレート。
        audio_only: True なら音声だけを mp3 で保存する。
        max_items: 保存する回の上限 (`--playlist-end`)。None か 0 なら上限を付けず、`--no-playlist` を付ける。

    Returns:
        yt-dlp のコマンド (リスト形式)。
    """
    return _yt_dlp_command(
        url, output_template, audio_only=audio_only, max_items=max_items
    )


def download_episode_command(
    url: str,
    output_dir: Path,
    filename_template: str,
    audio_only: bool = True,
    *,
    force_overwrites: bool = False,
) -> list[str]:
    return _yt_dlp_command(
        url,
        output_template(output_dir, filename_template),
        audio_only=audio_only,
        newline=True,
        force_overwrites=force_overwrites,
        print_filepath=True,
    )


def _parse_yt_dlp_progress(line: str) -> tuple[float | None, str | None, str | None]:
    text = line.strip()
    if not text:
        return None, None, None

    if "[ExtractAudio]" in text or "Post-process" in text:
        return 100.0, None, "変換中..."

    percent_match = re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%", text)
    if percent_match:
        percent = float(percent_match.group(1))
        eta_match = re.search(r"\bETA\s+([0-9:]+)", text)
        eta = eta_match.group(1) if eta_match else None
        status = "変換中..." if percent >= 100 else "ダウンロード中..."
        return percent, eta, status

    return None, None, None


def format_download_percent(percent: float | None) -> str:
    """進捗の割合を表示用の文字列にする。

    Args:
        percent: 進捗 (%)。分からなければ None。

    Returns:
        「42%」や「42.5%」の形。分からなければ「--%」。
    """
    if percent is None:
        return "--%"
    percent = min(max(percent, 0.0), 100.0)
    rounded = round(percent)
    if abs(percent - rounded) < 0.05:
        return f"{int(rounded)}%"
    return f"{percent:.1f}%"


def format_download_eta(eta: str | None) -> str:
    """残り時間を表示用の文字列にする。

    Args:
        eta: yt-dlp が出す残り時間 (例: 01:23)。分からなければ None。

    Returns:
        「残り 01:23」の形。分からなければ「残り --:--」。
    """
    return f"残り {eta}" if eta else "残り --:--"


def terminate_process(process: subprocess.Popen) -> None:
    """プロセス（POSIX ではプロセスグループ）を確実に終了させる (G5)。"""
    if sys.platform != "win32":
        try:
            pgid = os.getpgid(process.pid)
            os.killpg(pgid, signal.SIGTERM)
        except (AttributeError, OSError, TypeError) as e:
            logger.debug(f"プロセスグループの終了に失敗: {e}")
    with suppress(Exception):
        process.terminate()


def _failure_reason(output_lines: Iterable[str], return_code: int) -> str:
    """yt-dlp の出力から失敗理由を 1 行で取り出す。ERROR 行が無ければ終了コードを返す。"""
    for line in reversed(list(output_lines)):
        stripped = line.strip()
        if stripped.startswith("ERROR:"):
            return stripped.removeprefix("ERROR:").strip() or stripped
    return f"yt-dlp が終了コード {return_code} で終了しました"


def _is_cancelled(cancel_event: threading.Event | None) -> bool:
    """キャンセルが求められているかを返す。"""
    return cancel_event is not None and cancel_event.is_set()


def _stop_process(process: subprocess.Popen) -> None:
    """プロセスを止め、PROCESS_STOP_TIMEOUT_SECONDS 秒まで終了を待つ。"""
    terminate_process(process)
    try:
        process.wait(timeout=PROCESS_STOP_TIMEOUT_SECONDS)
    except Exception as e:
        logger.debug(f"yt-dlp の終了待ちに失敗: {e}")


def _start_cancel_watcher(
    process: subprocess.Popen,
    cancel_event: threading.Event,
    stop_monitor: threading.Event,
) -> None:
    """出力のない区間でも即座にキャンセルできるよう、監視スレッドを起動する (M10, G5)。

    Args:
        process: 監視する yt-dlp のプロセス。
        cancel_event: セットされたらプロセスを止めるイベント。
        stop_monitor: セットされたら監視をやめるイベント。
    """

    def _cancel_watcher() -> None:
        while not stop_monitor.is_set() and process.poll() is None:
            if cancel_event.wait(timeout=CANCEL_POLL_INTERVAL_SECONDS):
                terminate_process(process)
                break

    threading.Thread(target=_cancel_watcher, daemon=True).start()


def _output_path_from_line(line: str) -> Path | None:
    """yt-dlp の出力 1 行から、保存したファイルのパス (--print after_move:filepath) を取り出す (H1)。

    Args:
        line: yt-dlp の出力 1 行。

    Returns:
        メディアファイルのパス。パスの行でなければ None。
    """
    stripped = line.strip()
    if (
        stripped.startswith("[")
        or Path(stripped).suffix.lower() not in MEDIA_EXTENSIONS
    ):
        return None
    candidate_p = Path(stripped)
    if candidate_p.is_absolute() or candidate_p.parent.name:
        return candidate_p
    return None


def _relay_output(
    process: subprocess.Popen,
    output_lines: collections.deque[str],
    cancel_event: threading.Event | None,
    on_progress: Callable[[float | None, str | None, str | None], None] | None,
    on_output_path: Callable[[Path], None] | None,
) -> None:
    """yt-dlp の出力を読み、保存先と進捗をコールバックへ渡す。キャンセルされたらプロセスを止める。"""
    if not process.stdout:
        return
    for line in process.stdout:
        output_lines.append(line)
        # キャンセルイベントがセットされたら terminate (G5)
        if _is_cancelled(cancel_event):
            terminate_process(process)
            break

        if on_output_path:
            output_path = _output_path_from_line(line)
            if output_path is not None:
                on_output_path(output_path)

        # 進捗コールバックを実行
        if on_progress:
            percent, eta, status = _parse_yt_dlp_progress(line)
            if percent is not None or eta is not None or status is not None:
                on_progress(percent, eta, status)


def _wait_for_exit(
    process: subprocess.Popen,
    output_lines: collections.deque[str],
    cancel_event: threading.Event | None,
    on_error: Callable[[str], None] | None,
) -> bool:
    """yt-dlp の終了を待ち、成功したかを返す。応答しなければ強制終了する。"""
    try:
        return_code = process.wait(timeout=PROCESS_EXIT_TIMEOUT_SECONDS)
        if return_code != 0 and not _is_cancelled(cancel_event):
            logger.error(
                f"yt-dlp 実行失敗 (終了コード {return_code}):\n" + "".join(output_lines)
            )
            if on_error:
                on_error(_failure_reason(output_lines, return_code))
        return return_code == 0 and not _is_cancelled(cancel_event)
    except subprocess.TimeoutExpired:
        logger.warning("yt-dlp プロセスが応答しません。強制終了します。")
        process.kill()
        process.wait()
        if on_error:
            on_error("yt-dlp が応答しないため強制終了しました")
        return False


def run_yt_dlp_subprocess(
    cmd: list[str],
    on_progress: Callable[[float | None, str | None, str | None], None] | None = None,
    cancel_event: threading.Event | None = None,
    on_process: Callable[[subprocess.Popen], None] | None = None,
    on_output_path: Callable[[Path], None] | None = None,
    on_error: Callable[[str], None] | None = None,
) -> bool:
    """yt-dlp サブプロセスを実行し、進捗をコールバックで報告する。

    Args:
        cmd: yt-dlp コマンド (リスト形式)
        on_progress: 進捗コールバック (percent, eta, status)
        cancel_event: キャンセルイベント（設定されたら terminate）
        on_process: Popen 生成時のコールバック (G5)
        on_output_path: 移動先パス検出時のコールバック (H1)
        on_error: 失敗時 (キャンセルを除く) に理由を受け取るコールバック (F4)

    Returns:
        成功時 True、キャンセル時 False、失敗時 False
    """
    process = None
    output_lines: collections.deque[str] = collections.deque(maxlen=OUTPUT_TAIL_LINES)
    stop_monitor = threading.Event()

    popen_kwargs: dict[str, Any] = {}
    if sys.platform != "win32":
        popen_kwargs["start_new_session"] = True

    try:
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            **popen_kwargs,
        )

        if on_process:
            on_process(process)

        if cancel_event:
            _start_cancel_watcher(process, cancel_event, stop_monitor)

        _relay_output(process, output_lines, cancel_event, on_progress, on_output_path)
        return _wait_for_exit(process, output_lines, cancel_event, on_error)
    except Exception as e:
        logger.error(f"yt-dlp 実行エラー: {e}")
        if on_error:
            on_error(f"yt-dlp の実行エラー: {e}")
        if process is not None:
            _stop_process(process)
        return False
    except BaseException:
        # start_new_session により SIGINT が子へ届かないため、明示的に停止してから再送出する (2-2)
        if process is not None:
            _stop_process(process)
        raise
    finally:
        stop_monitor.set()
