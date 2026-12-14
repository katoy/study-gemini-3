"""Download tracking and output helpers."""

from .cleanup import (
    cleanup_partial_episode_files,
    cleanup_residual_backup_files,
    open_downloaded_folder,
)
from .filesystem import (
    BACKUP_SUFFIX,
    MEDIA_EXTENSIONS,
    episode_key,
    is_dir_within_output_dir,
    is_within_output_dir,
    program_filename_template,
    program_output_dir,
    program_search_dirs,
)
from .manifest import (
    find_episode_downloaded_path,
    get_downloaded_episode_keys,
    is_episode_downloaded,
    mark_episode_downloaded,
    remove_episode_from_manifest,
    sync_episode_download_history,
)
from .runner import (
    download_episode_command,
    format_download_eta,
    format_download_percent,
    output_template,
    program_download_command,
    run_yt_dlp_subprocess,
    terminate_process,
)

__all__ = [
    "BACKUP_SUFFIX",
    "MEDIA_EXTENSIONS",
    "cleanup_partial_episode_files",
    "cleanup_residual_backup_files",
    "download_episode_command",
    "episode_key",
    "find_episode_downloaded_path",
    "format_download_eta",
    "format_download_percent",
    "get_downloaded_episode_keys",
    "is_dir_within_output_dir",
    "is_episode_downloaded",
    "is_within_output_dir",
    "mark_episode_downloaded",
    "open_downloaded_folder",
    "output_template",
    "program_download_command",
    "program_filename_template",
    "program_output_dir",
    "program_search_dirs",
    "remove_episode_from_manifest",
    "run_yt_dlp_subprocess",
    "sync_episode_download_history",
    "terminate_process",
]
