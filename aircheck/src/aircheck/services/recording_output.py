"""Apply the configured destination and catalog policy after a recording."""

from __future__ import annotations

from pathlib import Path

from aircheck.core.catalog import probe_audio_duration, update_local_catalog
from aircheck.core.config import AppSettings, ConfigStore
from aircheck.core.filename import station_subfolder_rel
from aircheck.core.models import SaveTarget
from aircheck.services.gdrive import GDriveError, GoogleDriveClient


def gdrive_client(settings: AppSettings, store: ConfigStore) -> GoogleDriveClient:
    return GoogleDriveClient(config_path=store.rclone_config_file, rclone_path=settings.rclone_path)


def require_recording_destination(settings: AppSettings, store: ConfigStore) -> None:
    """Fail before recording when the selected remote destination is unavailable."""
    if settings.save_target_enum == SaveTarget.GDRIVE and not gdrive_client(settings, store).is_connected():
        raise GDriveError("Google Drive に接続されていません。設定タブから接続してください。")


def _local_catalog_root(file_path: Path, settings: AppSettings) -> Path:
    save_root = settings.save_path.resolve()
    return save_root if file_path.resolve().is_relative_to(save_root) else file_path.parent


def postprocess_recording(
    file_path: Path,
    *,
    station_name: str,
    settings: AppSettings,
    store: ConfigStore,
    client: GoogleDriveClient | None = None,
) -> None:
    """Update the local catalog or upload and index a completed recording."""
    if settings.save_target_enum == SaveTarget.LOCAL:
        update_local_catalog(_local_catalog_root(file_path, settings))
        return

    remote = client or gdrive_client(settings, store)
    subfolder = station_subfolder_rel(station_name) if station_name else ""
    duration = probe_audio_duration(file_path)
    remote.upload_file(file_path, folder_name=settings.gdrive_folder_name, subfolder=subfolder)
    if duration is not None:
        rel_key = f"{subfolder}/{file_path.name}" if subfolder else file_path.name
        remote.update_catalog(
            folder_name=settings.gdrive_folder_name,
            known_durations={rel_key: duration},
        )
    else:
        remote.update_catalog(folder_name=settings.gdrive_folder_name)
    if settings.gdrive_keep_local:
        update_local_catalog(_local_catalog_root(file_path, settings))
    else:
        file_path.unlink(missing_ok=True)
