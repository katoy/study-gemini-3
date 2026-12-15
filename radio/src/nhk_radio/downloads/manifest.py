"""ダウンロード履歴マニフェストの I/O とロック管理。"""

import json
import logging
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .. import _io
from ..types import Episode, Program
from . import filesystem
from .filesystem import AUDIO_EXTENSIONS, MANIFEST_FILENAME

logger = logging.getLogger(__name__)

# マニフェストのプロセス間ロックに使うファイル名
_MANIFEST_LOCK_FILENAME = f"{MANIFEST_FILENAME}.lock"

# マニフェストへの同時アクセスを保護するロック。
# 個別番組ごとのロックではなく、マニフェスト全体へのアクセスを保護するため全番組で共有する
_MANIFEST_LOCK = threading.RLock()

# マニフェスト読み込み結果のキャッシュ（短期 TTL）。
# GUI レンダリングで is_episode_downloaded が何度も呼ばれるため、
# 番組単位で manifest の読み込み結果を時間限定で保持する。
_MANIFEST_CACHE_TTL_SECONDS = 10
_MANIFEST_CACHE: dict[Path, tuple[float, float, dict[str, str]]] = {}
_MANIFEST_CACHE_LOCK = threading.Lock()


def _download_manifest_path(program: Program, output_dir: Path) -> Path:
    return filesystem.program_output_dir(output_dir, program) / MANIFEST_FILENAME


@contextmanager
def _manifest_write_lock(program: Program, output_dir: Path) -> Iterator[None]:
    """マニフェストの読み込みから保存までを、スレッド間とプロセス間 (GUI と CLI など) で排他する (L3)。

    ロックを取った直後に読み込みキャッシュを捨てる。キャッシュは mtime で新しさを判定するため、
    別プロセスの書き込みが同じ mtime の刻みで起きると、古い内容を読んで上書きしてしまう。

    Args:
        program: 対象の番組。
        output_dir: 保存先のルートディレクトリ。

    Yields:
        None。ブロックを抜けるとロックを外す。
    """
    manifest_path = _download_manifest_path(program, output_dir)
    with _MANIFEST_LOCK, _io.file_lock(
        manifest_path.with_name(_MANIFEST_LOCK_FILENAME)
    ):
        _clear_manifest_cache(manifest_path)
        yield


def _read_manifest_file(manifest_path: Path) -> dict[Any, Any] | None:
    """マニフェスト 1 つを読み、記録されたパスの辞書 (`paths`) を返す。

    Args:
        manifest_path: 読むマニフェストのパス。

    Returns:
        `paths` の辞書。ファイルが無い、読めない、形式が違うときは None。
    """
    if not os.path.exists(manifest_path):
        return None
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        logger.debug(f"マニフェストの読み込みに失敗: {manifest_path} ({e})")
        return None

    if not isinstance(payload, dict):
        logger.debug(f"マニフェストの形式が辞書ではありません: {manifest_path}")
        return None

    paths = payload.get("paths")
    return paths if isinstance(paths, dict) else None


def _load_download_manifest(program: Program, output_dir: Path) -> dict[str, str]:
    """保存済みエピソードのパス辞書を返す (key: episode_key, value: 相対or絶対パス)

    短期キャッシュにより、同一番組への繰り返しアクセスの I/O 負荷を削減。
    ファイルの mtime 変化を検出してキャッシュを無効化。
    """
    primary_manifest_path = _download_manifest_path(program, output_dir)

    # プライマリマニフェストの mtime を取得 (無ければ -1.0)。存在確認も兼ねて stat は 1 回にする
    try:
        primary_mtime = primary_manifest_path.stat().st_mtime
    except OSError:
        primary_mtime = -1.0

    # キャッシュをチェック: TTL と mtime の両方を確認
    with _MANIFEST_CACHE_LOCK:
        if primary_manifest_path in _MANIFEST_CACHE:
            cached_at, cached_mtime, cached_data = _MANIFEST_CACHE[
                primary_manifest_path
            ]
            if (
                time.time() - cached_at < _MANIFEST_CACHE_TTL_SECONDS
                and cached_mtime == primary_mtime
            ):
                # 呼び出し側が書き換えてもキャッシュが変わらないよう、コピーを返す (L3)
                return dict(cached_data)

    # キャッシュミス: ディスクから読み込み
    saved_paths: dict[str, str] = {}
    manifest_paths = [primary_manifest_path]
    for legacy_dir in filesystem._legacy_program_output_dirs(output_dir, program):
        manifest_path = legacy_dir / MANIFEST_FILENAME
        if manifest_path not in manifest_paths:
            manifest_paths.append(manifest_path)

    for manifest_path in manifest_paths:
        paths = _read_manifest_file(manifest_path)
        if paths is None:
            continue
        for key, value in paths.items():
            path_str = str(value)
            # 旧ディレクトリの相対パスは、そのマニフェストがあるディレクトリを基準に解決する (L3)
            if (
                manifest_path != primary_manifest_path
                and not Path(path_str).is_absolute()
            ):
                path_str = str(manifest_path.parent / path_str)
            saved_paths[str(key)] = path_str

    # キャッシュに格納 (timestamp, mtime, data)
    with _MANIFEST_CACHE_LOCK:
        _MANIFEST_CACHE[primary_manifest_path] = (
            time.time(),
            primary_mtime,
            saved_paths,
        )

    return dict(saved_paths)


def _resolve_manifest_path(
    saved_path_str: str, output_dir: Path, program: Program
) -> Path | None:
    """マニフェストに記録されたパスを解決する。保存先の外を指す場合は None を返す。

    マニフェストが改ざんされても、GUI の削除などで保存先の外のファイルを触らないようにする (L4)。

    Args:
        saved_path_str: マニフェストに記録されたパス (番組ディレクトリ基準の相対パスか絶対パス)。
        output_dir: 保存先のルートディレクトリ。
        program: 対象の番組。

    Returns:
        保存先の下にある正規化したパス。保存先の外なら None。
    """
    resolved = Path(saved_path_str)
    if not resolved.is_absolute():
        resolved = filesystem.program_output_dir(output_dir, program) / resolved
    # resolve() はパスの階層ごとに lstat を呼び、NAS では UI が固まるほど遅くなる (G13)。
    # 改ざん対策には絶対パスと `..` を弾けば足りるため、ファイルシステムに触れずに字句的に判定する
    normalized = Path(os.path.normpath(os.path.abspath(resolved)))
    root = Path(os.path.normpath(os.path.abspath(output_dir)))
    if not normalized.is_relative_to(root):
        logger.warning(
            f"保存先の外を指すマニフェストの記録を無視しました: {saved_path_str}"
        )
        return None
    return normalized


def _recorded_path(
    saved_paths: dict[str, str],
    episode_key: str,
    output_dir: Path,
    program: Program,
    *,
    audio_only: bool,
) -> Path | None:
    """マニフェストに記録された、いまも使える保存先を返す。

    Args:
        saved_paths: _load_download_manifest で読んだパスの辞書。
        episode_key: 対象のエピソードのキー。
        output_dir: 保存先のルートディレクトリ。
        program: 対象の番組。
        audio_only: True なら音声ファイルの記録だけを使う。

    Returns:
        記録されたファイルのパス。記録が無い、保存先の外を指す、ファイルが無い、
        audio_only で音声ファイルでないときは None。
    """
    saved_path_str = saved_paths.get(episode_key)
    resolved = (
        _resolve_manifest_path(saved_path_str, output_dir, program)
        if saved_path_str
        else None
    )
    if (
        resolved is not None
        and resolved.exists()
        and (not audio_only or resolved.suffix.lower() in AUDIO_EXTENSIONS)
    ):
        return resolved
    return None


def _save_download_manifest(
    program: Program, output_dir: Path, paths: dict[str, str]
) -> bool:
    """マニフェストをアトミックに保存する。失敗時は warning を出して False を返す。

    一時ファイルへ書き込み後に rename するため、プロセスクラッシュ時も破損しない。
    """
    manifest_path = _download_manifest_path(program, output_dir)
    try:
        _io.atomic_write_json(manifest_path, {"paths": paths}, indent=None)
    except OSError as e:
        logger.warning(f"ダウンロード履歴の保存に失敗: {manifest_path} ({e})")
        return False
    return True


def _commit_manifest(program: Program, output_dir: Path, paths: dict[str, str]) -> bool:
    """マニフェストを保存し、番組フォルダの走査キャッシュとマニフェストのキャッシュを捨てる。

    Args:
        program: 対象の番組。
        output_dir: 保存先のルートディレクトリ。
        paths: 保存するパスの辞書。

    Returns:
        保存に成功したら True。
    """
    saved = _save_download_manifest(program, output_dir, paths)
    filesystem._clear_file_scan_cache(
        filesystem.program_output_dir(output_dir, program)
    )
    # マニフェストが更新されたので、キャッシュも無効化
    _clear_manifest_cache(_download_manifest_path(program, output_dir))
    return saved


def _clear_manifest_cache(manifest_path: Path | None = None) -> None:
    """マニフェストキャッシュをクリアする。

    Args:
        manifest_path: 特定の番組のマニフェストをクリアする場合は指定。
                      None の場合はすべてクリア。
    """
    with _MANIFEST_CACHE_LOCK:
        if manifest_path:
            _MANIFEST_CACHE.pop(manifest_path, None)
        else:
            _MANIFEST_CACHE.clear()


def mark_episode_downloaded(
    output_dir: Path, program: Program, episode: Episode, path: Path
) -> bool:
    """ダウンロード済みエピソードをマニフェストに記録する。保存成功なら True。"""
    with _manifest_write_lock(program, output_dir):
        saved_paths = _load_download_manifest(program, output_dir)
        if path.exists() and filesystem.is_within_output_dir(path, output_dir):
            key = filesystem.episode_key(episode)
            try:
                saved_paths[key] = str(
                    path.relative_to(filesystem.program_output_dir(output_dir, program))
                )
            except ValueError:
                saved_paths[key] = str(path)
        return _commit_manifest(program, output_dir, saved_paths)


def get_downloaded_episode_keys(
    output_dir: Path,
    program: Program,
    episodes: list[Episode],
    *,
    audio_only: bool = True,
) -> set[str]:
    """複数エピソードの保存状態を効率的に判定する（バッチ処理）。

    マニフェスト 1 回読み込みとディレクトリスキャン共有で N+1 問題を解決。
    """
    downloaded_keys: set[str] = set()
    saved_paths = _load_download_manifest(program, output_dir)

    # ステップ 1: マニフェスト確認
    for episode in episodes:
        key = filesystem.episode_key(episode)
        if (
            _recorded_path(saved_paths, key, output_dir, program, audio_only=audio_only)
            is not None
        ):
            downloaded_keys.add(key)

    # ステップ 2: ディレクトリスキャン (マニフェスト未記録のエピソードのみ)。
    # 照合に使う名前と日付は、フォルダやファイルごとではなくエピソードごとに 1 回だけ作る
    pending = [
        (key, filesystem._episode_output_identity(program, episode))
        for episode in episodes
        if (key := filesystem.episode_key(episode)) not in downloaded_keys
    ]
    for program_dir in filesystem.program_search_dirs(output_dir, program):
        files = filesystem._list_cached_files(program_dir)
        for key, identity in pending:
            if key in downloaded_keys:
                continue
            if any(
                filesystem._episode_output_matches(f, identity, audio_only=audio_only)
                for f in files
            ):
                downloaded_keys.add(key)

    return downloaded_keys


def find_episode_downloaded_path(
    output_dir: Path, program: Program, episode: Episode, *, audio_only: bool = True
) -> Path | None:
    """保存済みエピソードのパスを検索して返す (副作用なし)。"""
    saved_paths = _load_download_manifest(program, output_dir)

    # 1) マニフェストに記録されたパスを最優先で確認
    recorded = _recorded_path(
        saved_paths,
        filesystem.episode_key(episode),
        output_dir,
        program,
        audio_only=audio_only,
    )
    if recorded is not None:
        return recorded

    # 2) ディレクトリをスキャンして候補を探す
    for program_dir in filesystem.program_search_dirs(output_dir, program):
        candidates = filesystem._episode_output_candidates(
            program_dir, program, episode, audio_only=audio_only
        )
        if candidates:
            return candidates[0]

    return None


def is_episode_downloaded(
    output_dir: Path, program: Program, episode: Episode, *, audio_only: bool = True
) -> bool:
    return (
        find_episode_downloaded_path(
            output_dir, program, episode, audio_only=audio_only
        )
        is not None
    )


def remove_episode_from_manifest(
    output_dir: Path, program: Program, episode: Episode
) -> bool:
    """マニフェストから指定エピソードを削除する。"""
    with _manifest_write_lock(program, output_dir):
        saved_paths = _load_download_manifest(program, output_dir)
        key = filesystem.episode_key(episode)
        if key not in saved_paths:
            return False
        del saved_paths[key]
        return _commit_manifest(program, output_dir, saved_paths)


def sync_episode_download_history(
    output_dir: Path, program: Program, episode: Episode, *, audio_only: bool = True
) -> Path | None:
    """ディスク上の実ファイルを確認し、必要に応じてマニフェストを更新する (明示的な副作用)。"""
    path = find_episode_downloaded_path(
        output_dir, program, episode, audio_only=audio_only
    )
    if path:
        # 見つかった場合はマニフェストに反映しておく (副作用の明示化)
        mark_episode_downloaded(output_dir, program, episode, path)
    return path
