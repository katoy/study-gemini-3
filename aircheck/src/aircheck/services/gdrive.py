"""rclone 経由で Google Drive へ録音ファイルを直接アップロードするクライアント。

Google Cloud Console での OAuth JSON 作成や Google Drive デスクトップ版は不要で、
`rclone` の組み込み OAuth フローによりブラウザログイン 1 回だけで接続できる。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from aircheck.core.catalog import (
    AUDIO_EXTENSIONS,
    GSHEET_CATALOG_FILENAME,
    GSHEET_MACRO_FILENAME,
    RecordingEntry,
    get_gsheet_macro_source,
    parse_mp4_duration_bytes,
    parse_recording_entry,
    write_catalog_workbook_xlsx,
)

RCLONE_REMOTE_NAME = "aircheck_gdrive"
CONNECT_TIMEOUT_SEC = 180.0
UPLOAD_TIMEOUT_SEC = 600.0


class GDriveError(RuntimeError):
    """Google Drive 接続・アップロード時のエラー。"""


def resolve_rclone_path(configured: str = "") -> str | None:
    """利用可能な rclone 実行ファイルのパスを返す。"""
    for candidate in (
        configured,
        shutil.which("rclone") or "",
        "/opt/homebrew/bin/rclone",
        "/usr/local/bin/rclone",
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


class GoogleDriveClient:
    """AirCheck 専用の rclone.conf を使って Google Drive へ直接アップロードする。"""

    def __init__(
        self,
        *,
        config_path: Path,
        rclone_path: str = "",
        remote_name: str = RCLONE_REMOTE_NAME,
    ) -> None:
        self.config_path = config_path
        self.rclone_path = rclone_path
        self.remote_name = remote_name

    def _require_rclone(self) -> str:
        found = resolve_rclone_path(self.rclone_path)
        if not found:
            raise GDriveError(
                "rclone が見つかりません。ターミナルで `brew install rclone` を実行してから再度お試しください。"
            )
        return found

    def is_connected(self) -> bool:
        """AirCheck 専用 rclone.conf に認証済みリモートが存在するか判定する。"""
        if not self.config_path.is_file():
            return False
        try:
            text = self.config_path.read_text(encoding="utf-8")
        except OSError:
            return False
        return f"[{self.remote_name}]" in text and "token =" in text

    def connect(self, *, timeout_sec: float = CONNECT_TIMEOUT_SEC) -> None:
        """ブラウザを開いて Google Drive へ OAuth ログインし、認証情報を保存する。"""
        rclone = self._require_rclone()
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            rclone,
            "--config",
            str(self.config_path),
            "config",
            "create",
            self.remote_name,
            "drive",
            "scope=drive.file",
            "--non-interactive=false",
        ]
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise GDriveError("Google Drive のログインがタイムアウトしました。") from exc
        except OSError as exc:
            raise GDriveError(f"rclone の起動に失敗しました: {exc}") from exc

        if res.returncode != 0 or not self.is_connected():
            detail = (res.stderr or res.stdout).strip()
            raise GDriveError(f"Google Drive の認証に失敗しました: {detail or f'exit {res.returncode}'}")

        os.chmod(self.config_path, 0o600)

    def disconnect(self) -> None:
        """保存済みの Google Drive 認証情報を削除する。"""
        self.config_path.unlink(missing_ok=True)

    def upload_file(
        self,
        file_path: Path,
        *,
        folder_name: str = "AirCheck",
        subfolder: str = "",
        import_format: str = "",
    ) -> str:
        """録音ファイルを Google Drive の指定フォルダ（必要なら局サブフォルダ配下）へアップロードする。

        ``import_format``（例: ``"xlsx"``）を指定すると、rclone の ``--drive-import-formats`` を
        付与して Google ドキュメント／スプレッドシート形式へ自動変換して保存する。
        """
        if not file_path.is_file():
            raise GDriveError(f"アップロード対象のファイルが見つかりません: {file_path}")
        if not self.is_connected():
            raise GDriveError("Google Drive に接続されていません。設定タブから接続してください。")

        rclone = self._require_rclone()
        folder = folder_name.strip().strip("/") or "AirCheck"
        sub = subfolder.strip().strip("/")
        remote_dir = f"{folder}/{sub}" if sub else folder
        dest = f"{self.remote_name}:{remote_dir}/{file_path.name}"
        cmd = [
            rclone,
            "--config",
            str(self.config_path),
            "copyto",
        ]
        if import_format:
            cmd.extend(["--drive-import-formats", import_format])
        cmd.extend([str(file_path), dest])
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=UPLOAD_TIMEOUT_SEC,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise GDriveError("Google Drive へのアップロードがタイムアウトしました。") from exc
        except OSError as exc:
            raise GDriveError(f"rclone の実行に失敗しました: {exc}") from exc

        if res.returncode != 0:
            detail = (res.stderr or res.stdout).strip()
            raise GDriveError(f"Google Drive へのアップロードに失敗しました: {detail or f'exit {res.returncode}'}")
        return dest

    def _probe_remote_m4a_duration(self, remote_path: str, file_size: int) -> float | None:
        """rclone cat で先頭・末尾 64KB だけを取得し、MP4/M4A の再生時間（秒）を抽出する。"""
        rclone = self._require_rclone()
        chunk_bytes = 65536
        offsets = [0]
        if file_size > chunk_bytes:
            offsets.append(max(0, file_size - chunk_bytes))

        for offset in offsets:
            cmd = [
                rclone,
                "--config",
                str(self.config_path),
                "cat",
                "--offset",
                str(offset),
                "--count",
                str(chunk_bytes),
                remote_path,
            ]
            try:
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    timeout=10.0,
                    check=False,
                )
            except (subprocess.TimeoutExpired, OSError):
                return None
            if res.returncode == 0 and res.stdout:
                dur = parse_mp4_duration_bytes(res.stdout)
                if dur is not None:
                    return dur
        return None

    def list_recordings(
        self,
        *,
        folder_name: str = "AirCheck",
        known_durations: dict[str, float] | None = None,
        probe_durations: bool = False,
    ) -> list[RecordingEntry]:
        """Google Drive の指定フォルダ配下にある録音ファイル一覧を取得する。"""
        if not self.is_connected():
            raise GDriveError("Google Drive に接続されていません。設定タブから接続してください。")

        rclone = self._require_rclone()
        folder = folder_name.strip().strip("/") or "AirCheck"
        cmd = [
            rclone,
            "--config",
            str(self.config_path),
            "lsjson",
            "-R",
            "--files-only",
            f"{self.remote_name}:{folder}",
        ]
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=UPLOAD_TIMEOUT_SEC,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise GDriveError(f"Google Drive のファイル一覧取得に失敗しました: {exc}") from exc

        if res.returncode != 0:
            detail = (res.stderr or res.stdout).strip()
            raise GDriveError(f"Google Drive のファイル一覧取得に失敗しました: {detail or f'exit {res.returncode}'}")

        try:
            items = json.loads(res.stdout or "[]")
        except json.JSONDecodeError as exc:
            raise GDriveError(f"Google Drive のファイル一覧 JSON を解析できませんでした: {exc}") from exc

        known = known_durations or {}
        entries: list[RecordingEntry] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rel = str(item.get("Path", ""))
            if not rel or Path(rel).suffix.lower() not in AUDIO_EXTENSIONS:
                continue
            size = int(item.get("Size", 0) or 0)
            mtime = _parse_rclone_modtime(str(item.get("ModTime", "")))
            dur: float | None = known.get(rel)
            if dur is None and probe_durations and Path(rel).suffix.lower() == ".m4a":
                dur = self._probe_remote_m4a_duration(f"{self.remote_name}:{folder}/{rel}", size)
            entries.append(
                parse_recording_entry(rel, size, fallback_mtime=mtime, duration_sec=dur)
            )
        return entries

    def update_catalog(
        self,
        *,
        folder_name: str = "AirCheck",
        known_durations: dict[str, float] | None = None,
    ) -> str:
        """Google Drive の指定フォルダ配下に Google スプレッドシート形式の録音一覧と GAS マクロを作成・更新する。"""
        entries = self.list_recordings(
            folder_name=folder_name,
            known_durations=known_durations,
            probe_durations=True,
        )
        with tempfile.TemporaryDirectory(prefix="aircheck-gdrive-cat-") as tmp_dir:
            tmp_root = Path(tmp_dir)
            xlsx_path = tmp_root / GSHEET_CATALOG_FILENAME
            write_catalog_workbook_xlsx(entries, xlsx_path)
            sheet_dest = self.upload_file(
                xlsx_path,
                folder_name=folder_name,
                import_format="xlsx",
            )

            gas_path = tmp_root / GSHEET_MACRO_FILENAME
            gas_path.write_text(get_gsheet_macro_source(), encoding="utf-8")
            self.upload_file(gas_path, folder_name=folder_name)
            return sheet_dest


def _parse_rclone_modtime(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
    except ValueError:
        return None
