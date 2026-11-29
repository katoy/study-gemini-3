from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from aircheck import APP_DISPLAY_NAME
from aircheck.core.models import PlayerBackend
from aircheck.core.netutil import validate_public_http_url

if TYPE_CHECKING:  # pragma: no cover
    from aircheck.core.config import AppSettings


def _find_executable(candidates: list[str]) -> str | None:
    for cand in candidates:
        if not cand:
            continue
        p = Path(cand).expanduser()
        if p.is_file():
            return str(p)
        found = shutil.which(cand)
        if found:
            return found
    return None


def resolve_vlc_path(preferred: str = "") -> str | None:
    return _find_executable(
        [
            preferred,
            "/Applications/VLC.app/Contents/MacOS/VLC",
            "vlc",
            "/opt/homebrew/bin/vlc",
        ]
    )


def resolve_iina_path() -> str | None:
    return _find_executable(
        [
            "/Applications/IINA.app/Contents/MacOS/iina-cli",
            "iina-cli",
            "/opt/homebrew/bin/iina-cli",
        ]
    )


def resolve_mpv_path() -> str | None:
    return _find_executable(
        [
            "mpv",
            "/opt/homebrew/bin/mpv",
            "/usr/local/bin/mpv",
        ]
    )


def resolve_ffplay_path(preferred: str = "") -> str | None:
    return _find_executable(
        [
            preferred,
            "ffplay",
            "/opt/homebrew/bin/ffplay",
            "/usr/local/bin/ffplay",
        ]
    )


def detect_available_player(
    preferred: PlayerBackend = PlayerBackend.AUTO,
    *,
    vlc_path: str = "",
    ffplay_path: str = "",
) -> tuple[PlayerBackend, str]:
    """Detect the best available stream player in order: VLC -> IINA -> mpv -> ffplay."""
    resolvers = {
        PlayerBackend.VLC: lambda: resolve_vlc_path(vlc_path),
        PlayerBackend.IINA: resolve_iina_path,
        PlayerBackend.MPV: resolve_mpv_path,
        PlayerBackend.FFPLAY: lambda: resolve_ffplay_path(ffplay_path),
    }

    order = [
        PlayerBackend.VLC,
        PlayerBackend.IINA,
        PlayerBackend.MPV,
        PlayerBackend.FFPLAY,
    ]
    if preferred in resolvers:
        order = [preferred, *[b for b in order if b != preferred]]

    for backend in order:
        exe = resolvers[backend]()
        if exe:
            return backend, exe

    raise FileNotFoundError(
        "利用可能なプレイヤーが見つかりません。"
        "VLC / IINA / mpv / ffplay のいずれかをインストールしてください。"
    )


def _spawn_detached(cmd: list[str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def validate_stream_url(stream_url: str) -> None:
    """ストリーム URL が安全（オプション注入・SSRF でない）であることを検証する。"""
    if not stream_url or stream_url.startswith("-") or any(ord(ch) < 32 for ch in stream_url):
        raise ValueError(f"不正なストリーム URL です: {stream_url!r}")
    if stream_url.startswith(("http://", "https://")):
        validate_public_http_url(stream_url)
        return
    if "://" in stream_url:
        raise ValueError(f"許可されていないストリーム URL スキームです: {stream_url!r}")


def _sanitize_title(title: str) -> str:
    cleaned = title.replace("\r", " ").replace("\n", " ").strip()
    if not cleaned:
        return APP_DISPLAY_NAME
    if cleaned.startswith("-"):
        return " " + cleaned
    return cleaned


def _format_header_lines(headers: dict[str, str]) -> str:
    """HTTP ヘッダを ffmpeg/ffplay の -headers 用に整形する。CRLF 注入を拒否する。"""
    lines: list[str] = []
    for k, v in headers.items():
        if "\r" in k or "\n" in k or "\r" in v or "\n" in v:
            raise ValueError(f"不正な HTTP ヘッダが含まれています: {k!r}")
        lines.append(f"{k}: {v}\r\n")
    return "".join(lines)


def _format_header_csv(headers: dict[str, str]) -> str:
    items: list[str] = []
    for k, v in headers.items():
        if any(c in k or c in v for c in ("\r", "\n", ",")):
            raise ValueError(f"不正な HTTP ヘッダが含まれています: {k!r}")
        items.append(f"{k}: {v}")
    return ",".join(items)


class RadioPlayer:
    """Plays radio streams directly by auto-detecting VLC -> IINA -> mpv -> ffplay."""

    def __init__(
        self,
        backend: PlayerBackend = PlayerBackend.AUTO,
        ffplay_path: str = "ffplay",
        ffmpeg_path: str = "ffmpeg",
        vlc_path: str = "",
    ) -> None:
        self.backend = backend
        self.ffplay_path = ffplay_path
        self.ffmpeg_path = ffmpeg_path
        self.vlc_path = vlc_path
        self._lock = threading.RLock()
        self._procs: list[subprocess.Popen[bytes]] = []
        self._current_title: str = ""
        self._active_backend: PlayerBackend | None = None

    @classmethod
    def from_settings(cls, settings: AppSettings) -> RadioPlayer:
        """AppSettings から RadioPlayer を構築する。"""
        return cls(
            backend=settings.player_enum,
            ffplay_path=settings.ffplay_path,
            ffmpeg_path=settings.ffmpeg_path,
            vlc_path=settings.vlc_path,
        )

    @property
    def current_title(self) -> str:
        with self._lock:
            return self._current_title

    @property
    def active_backend(self) -> PlayerBackend | None:
        with self._lock:
            return self._active_backend

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return any(p.poll() is None for p in self._procs)

    def play(
        self,
        stream_url: str,
        title: str = "",
        headers: dict[str, str] | None = None,
        backend: PlayerBackend | None = None,
    ) -> PlayerBackend:
        """Launch the detected player directly on stream_url."""
        validate_stream_url(stream_url)
        use_backend, exe = detect_available_player(
            preferred=backend or self.backend,
            vlc_path=self.vlc_path,
            ffplay_path=self.ffplay_path,
        )
        meta_title = _sanitize_title(title or APP_DISPLAY_NAME)

        launchers = {
            PlayerBackend.VLC: self._launch_vlc,
            PlayerBackend.IINA: self._launch_iina,
            PlayerBackend.MPV: self._launch_mpv,
            PlayerBackend.FFPLAY: self._launch_ffplay,
        }
        with self._lock:
            self.stop()
            procs = launchers[use_backend](exe, stream_url, meta_title, headers)
            self._procs = procs
            self._current_title = meta_title
            self._active_backend = use_backend
        return use_backend

    def _launch_vlc(
        self,
        vlc_bin: str,
        stream_url: str,
        title: str,
        headers: dict[str, str] | None,
    ) -> list[subprocess.Popen[bytes]]:
        safe_title = _sanitize_title(title)
        if not headers:
            return [_spawn_detached([vlc_bin, "--meta-title", safe_title, "--", stream_url])]

        ff_cmd = [
            self.ffmpeg_path,
            "-loglevel",
            "error",
            "-headers",
            _format_header_lines(headers),
            "-http_seekable",
            "0",
            "-i",
            stream_url,
            "-vn",
            "-c",
            "copy",
            "-f",
            "mpegts",
            "-",
        ]
        p_ff = subprocess.Popen(
            ff_cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        try:
            p_vlc = subprocess.Popen(
                [vlc_bin, "--meta-title", safe_title, "-"],
                stdin=p_ff.stdout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            if p_ff.stdout is not None:
                p_ff.stdout.close()
            p_ff.terminate()
            try:
                p_ff.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                p_ff.kill()
                try:
                    p_ff.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
            raise
        if p_ff.stdout is not None:
            p_ff.stdout.close()
        return [p_ff, p_vlc]

    def _launch_iina(
        self,
        iina_bin: str,
        stream_url: str,
        title: str,
        headers: dict[str, str] | None,
    ) -> list[subprocess.Popen[bytes]]:
        cmd = [iina_bin, "--no-stdin", f"--mpv-force-media-title={_sanitize_title(title)}"]
        if headers:
            cmd.append(f"--mpv-http-header-fields={_format_header_csv(headers)}")
        cmd.extend(["--", stream_url])
        return [_spawn_detached(cmd)]

    def _launch_mpv(
        self,
        mpv_bin: str,
        stream_url: str,
        title: str,
        headers: dict[str, str] | None,
    ) -> list[subprocess.Popen[bytes]]:
        cmd = [mpv_bin, "--no-video", f"--force-media-title={_sanitize_title(title)}"]
        if headers:
            cmd.append(f"--http-header-fields={_format_header_csv(headers)}")
        cmd.extend(["--", stream_url])
        return [_spawn_detached(cmd)]

    def _launch_ffplay(
        self,
        ffplay_bin: str,
        stream_url: str,
        title: str,
        headers: dict[str, str] | None,
    ) -> list[subprocess.Popen[bytes]]:
        cmd = [
            ffplay_bin,
            "-nodisp",
            "-autoexit",
            "-loglevel",
            "warning",
            "-window_title",
            _sanitize_title(title),
        ]
        if headers:
            cmd.extend(["-headers", _format_header_lines(headers)])
        cmd.extend(["-i", stream_url])
        return [_spawn_detached(cmd)]

    def stop(self) -> None:
        with self._lock:
            procs = list(self._procs)
            self._procs.clear()
            self._current_title = ""
            self._active_backend = None

        for proc in procs:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        pass
