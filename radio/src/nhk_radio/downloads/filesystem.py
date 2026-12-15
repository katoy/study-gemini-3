"""ダウンロード関連のパス計算とファイルスキャン。"""

import functools
import glob
import logging
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from ..text import _program_genre_labels, _safe_name
from ..types import Episode, Program

logger = logging.getLogger(__name__)

# 音声ファイルの拡張子。audio_only のときは、これ以外を保存済みとみなさない (M4)
AUDIO_EXTENSIONS: frozenset[str] = frozenset({".mp3", ".m4a", ".aac", ".wav"})
# メディアファイル (音声と動画) の拡張子
MEDIA_EXTENSIONS: frozenset[str] = AUDIO_EXTENSIONS | {".mp4"}
# 保存済みの候補が複数あるときに優先する拡張子の順位 (小さいほど優先)
AUDIO_SUFFIX_PRIORITY: dict[str, int] = {
    ".mp3": 0,
    ".m4a": 1,
    ".aac": 2,
    ".wav": 3,
    ".mp4": 4,
}
# AUDIO_SUFFIX_PRIORITY に無い拡張子の順位
_UNKNOWN_SUFFIX_PRIORITY = 99
# ダウンロードし直す前に、既存のファイルを退避するときの接尾辞
BACKUP_SUFFIX = ".nhkradio-bak"
# ダウンロード履歴 (マニフェスト) のファイル名
MANIFEST_FILENAME = ".downloaded.json"

# ファイル走査キャッシュの最大エントリ数の既定値
_DEFAULT_FILE_SCAN_CACHE_SIZE = 100
# yt-dlp で無害化したタイトルを覚えておく件数
_SANITIZED_TITLE_CACHE_SIZE = 1024

# 同一セッション内でのファイル走査結果キャッシュ。
# mtime ベースの自動無効化により古いエントリは再スキャン時に上書きされる。
# メモリリーク防止のため、最大エントリ数を制限する。
# 環境変数 NHK_RADIO_FILE_SCAN_CACHE_SIZE で上書き可能（既定は _DEFAULT_FILE_SCAN_CACHE_SIZE）
try:
    _FILE_SCAN_CACHE_MAX_SIZE = int(
        os.environ.get(
            "NHK_RADIO_FILE_SCAN_CACHE_SIZE", str(_DEFAULT_FILE_SCAN_CACHE_SIZE)
        )
    )
except ValueError as e:
    logger.debug(f"NHK_RADIO_FILE_SCAN_CACHE_SIZE の環境変数解析失敗: {e}")
    _FILE_SCAN_CACHE_MAX_SIZE = _DEFAULT_FILE_SCAN_CACHE_SIZE

_FILE_SCAN_CACHE: OrderedDict[Path, tuple[float, tuple[Path, ...]]] = OrderedDict()
_FILE_SCAN_CACHE_LOCK = threading.Lock()


def program_output_dir(output_dir: Path, program: Program) -> Path:
    return output_dir / _program_storage_id(program)


def _program_storage_id(program: Program) -> str:
    site_id = (program.site_id or "").strip()
    corner_id = (program.corner_id or "").strip()
    if site_id and corner_id:
        # ID にパス区切りなどが含まれても保存先の外へ出ないよう無害化する (L4)
        return f"{_safe_name(site_id)}_{_safe_name(corner_id)}"
    return _safe_name(_program_storage_title(program))


def _program_storage_title(program: Program) -> str:
    return str(program.title or program.display_title or "unknown")


def _program_storage_titles(program: Program) -> list[str]:
    titles: list[str] = []
    for value in (
        program.title,
        program.display_title,
        f"{program.site_id or ''}_{program.corner_id or ''}".strip("_"),
    ):
        normalized = _safe_name(str(value or ""))
        if normalized and normalized not in titles:
            titles.append(normalized)
    return titles or ["unknown"]


def _legacy_program_output_dirs(output_dir: Path, program: Program) -> list[Path]:
    genre_labels = [_safe_name(label) for label in _program_genre_labels(program)]
    candidates = [
        output_dir / genre_dir / title_dir
        for genre_dir in genre_labels
        for title_dir in _program_storage_titles(program)
    ]
    return list(dict.fromkeys(candidates))


def program_search_dirs(output_dir: Path, program: Program) -> list[Path]:
    """番組の保存済みファイルを探すフォルダを、優先する順に返す。

    Args:
        output_dir: 保存先のルートディレクトリ。
        program: 対象の番組。

    Returns:
        いまの保存先フォルダと、旧形式 (ジャンル/番組名) のフォルダ。
    """
    primary = program_output_dir(output_dir, program)
    dirs = [primary]
    for candidate in _legacy_program_output_dirs(output_dir, program):
        if candidate not in dirs:
            dirs.append(candidate)
    return dirs


def is_dir_within_output_dir(directory: Path, output_dir: Path) -> bool:
    """directory が保存先の下 (保存先そのものを含む) にあるかを、シンボリックリンクを解決して判定する。

    Args:
        directory: 確かめるディレクトリのパス。
        output_dir: 保存先のルートディレクトリ。

    Returns:
        保存先の下にあれば True。パスを解決できないときは False。
    """
    try:
        return directory.resolve().is_relative_to(output_dir.resolve())
    except OSError as e:
        logger.debug(f"ディレクトリパスの解決失敗: {directory} ({e})")
        return False


def is_within_output_dir(path: Path, output_dir: Path) -> bool:
    """path が保存先の下にあるかを、親ディレクトリのシンボリックリンクを解決して判定する。

    manifest._resolve_manifest_path の字句的な検証では、保存先の中のディレクトリが外を指す
    シンボリックリンクだと見抜けない。削除や退避などファイルを壊す操作の直前に使う。
    ファイル自体のリンクは、削除してもリンクが消えるだけなので、親ディレクトリだけを解決する。

    Args:
        path: 確かめるファイルのパス。
        output_dir: 保存先のルートディレクトリ。

    Returns:
        保存先の下にあれば True。
    """
    return is_dir_within_output_dir(path.parent, output_dir)


def _episode_storage_title(episode: Episode) -> str:
    return str(episode.title or episode.display_title or "unknown")


# ファイル名 1 要素の上限 (多くのファイルシステムで 255 バイト)
FILENAME_MAX_BYTES = 255
# 拡張子と、一時ファイル (.part-Frag9999) や退避 (.nhkradio-bak) の接尾辞のために残すバイト数
FILENAME_SUFFIX_RESERVE_BYTES = 32
# 件数指定のときに先頭に付く playlist_index と区切りのために残すバイト数
FILENAME_INDEX_RESERVE_BYTES = 8
# upload_date (YYYYMMDD) のバイト数
UPLOAD_DATE_BYTES = 8
# JST と UTC の差 (秒)
JST_OFFSET_SECONDS = 9 * 60 * 60
# ファイル名の日付。yt-dlp の upload_date は UTC の日付で、JST 0〜9 時の放送は前日になるため、
# 放送時刻があれば JST の日付にする。無ければ従来どおり upload_date を使う (L1)
FILENAME_DATE_FIELD = (
    f"%(release_timestamp+{JST_OFFSET_SECONDS}>%Y%m%d,"
    f"timestamp+{JST_OFFSET_SECONDS}>%Y%m%d,"
    "upload_date)s"
)
# 番組名が極端に長くても、エピソード名に残す最小のバイト数
EPISODE_TITLE_MIN_BYTES = 30


def _episode_title_max_bytes(program_title: str) -> int:
    """ファイル名が上限に収まるよう、エピソード名に使えるバイト数を返す。

    Args:
        program_title: ファイル名に入れる番組名 (エスケープ前)。

    Returns:
        エピソード名に使えるバイト数。EPISODE_TITLE_MIN_BYTES を下回らない。
    """
    used = (
        FILENAME_INDEX_RESERVE_BYTES
        + UPLOAD_DATE_BYTES
        + len("__")
        + len(program_title.encode("utf-8"))
        + FILENAME_SUFFIX_RESERVE_BYTES
    )
    return max(FILENAME_MAX_BYTES - used, EPISODE_TITLE_MIN_BYTES)


def program_filename_template(program: Program, max_items: bool = False) -> str:
    safe_title = _safe_name(_program_storage_title(program))
    # 番組名の `%` は yt-dlp のテンプレート記法と衝突するため `%%` にエスケープする (L4)
    title = safe_title.replace("%", "%%")
    # エピソード名が長くてもファイル名が上限を超えないよう、yt-dlp にバイト数で詰めさせる (L5)。
    # 普通の長さの名前は変わらない
    episode_title = f"%(title).{_episode_title_max_bytes(safe_title)}B"
    if max_items:
        return (
            f"%(playlist_index)s_{FILENAME_DATE_FIELD}_{title}_{episode_title}.%(ext)s"
        )
    return f"{FILENAME_DATE_FIELD}_{title}_{episode_title}.%(ext)s"


def _episode_dates(episode: Episode) -> list[str]:
    """保存済みの照合に使う日付 (YYYYMMDD) を返す。

    yt-dlp の upload_date (episode.date) は UTC の日付で、JST 0〜9 時の放送は前日になる。
    新しいファイル名は JST の日付 (表示日付と同じ) で保存するため、同じ放送の 2 つの日付を両方受け付ける。
    隣の日の回と取り違えないよう、前後の日を広く受け付けることはしない (L1)。

    Args:
        episode: 対象のエピソード。

    Returns:
        [UTC の日付, JST の日付]。同じなら 1 つ。分からなければ空。
    """
    dates: list[str] = []
    utc_date = (episode.date or "").strip()
    if utc_date:
        dates.append(utc_date)
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", episode.display_date or "")
    if match:
        jst_date = "".join(match.groups())
        if jst_date not in dates:
            dates.append(jst_date)
    return dates


def episode_key(episode: Episode) -> str:
    """ダウンロード履歴や画面の状態で、エピソードを見分けるキーを返す。

    Args:
        episode: 対象のエピソード。

    Returns:
        エピソード ID。無ければ「日付:タイトル」。
    """
    episode_id = (episode.id or "").strip()
    if episode_id:
        return episode_id
    return f"{episode.date or ''}:{episode.title or ''}"


def _truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    return (
        encoded[:max_bytes].decode("utf-8", errors="ignore")
        if len(encoded) > max_bytes
        else text
    )


@functools.lru_cache(maxsize=_SANITIZED_TITLE_CACHE_SIZE)
def _yt_dlp_sanitized_title(raw: str) -> str:
    """yt-dlp がファイル名を作るときと同じ方法で無害化したタイトルを返す。

    Args:
        raw: エピソードの元のタイトル。

    Returns:
        無害化したタイトル。無害化に失敗したときは debug ログを出して空文字を返す。
    """
    try:
        import yt_dlp.utils

        return yt_dlp.utils.sanitize_filename(raw)
    except Exception as e:
        logger.debug(f"yt-dlp によるタイトルの無害化に失敗: {raw!r} ({e})")
        return ""


@dataclass(frozen=True)
class _EpisodeIdentity:
    """保存済みファイルとの照合に使う、エピソードの名前と日付。

    エピソードごとに 1 回だけ作り、フォルダ内の各ファイルとの照合で使い回す。

    Attributes:
        program_titles: 番組名の候補 (無害化済み)。
        episode_title: 保存に使うエピソード名 (無害化済み)。
        episode_date: yt-dlp の upload_date (UTC の日付)。無ければ空文字。
        episode_dates: 照合に使う日付 (UTC と JST)。分からなければ空。
        raw_title: エピソードの元のタイトル。無ければ空文字。
        match_title_variants: 保存済みの照合で、ファイル名の末尾として受け付けるエピソード名。
    """

    program_titles: tuple[str, ...]
    episode_title: str
    episode_date: str
    episode_dates: tuple[str, ...]
    raw_title: str
    match_title_variants: frozenset[str]


def _match_title_variants(
    program_titles: tuple[str, ...], episode_title: str, raw_title: str
) -> frozenset[str]:
    """保存済みの照合で、ファイル名の末尾として受け付けるエピソード名の表記ゆれを返す。

    Args:
        program_titles: 番組名の候補 (無害化済み)。
        episode_title: 保存に使うエピソード名 (無害化済み)。
        raw_title: エピソードの元のタイトル。

    Returns:
        表記ゆれと、それをファイル名の上限に合わせて詰めたもの (L5)。元のタイトルが空なら空。
    """
    if not raw_title:
        return frozenset()
    title_variants = {episode_title, _safe_name(raw_title), raw_title}
    yt_sanitized = _yt_dlp_sanitized_title(raw_title)
    if yt_sanitized:
        title_variants.add(yt_sanitized)

    expanded_variants = set(title_variants)
    for pt in program_titles:
        max_bytes = _episode_title_max_bytes(pt)
        for tv in title_variants:
            expanded_variants.add(_truncate_utf8(tv, max_bytes))
    return frozenset(expanded_variants)


def _episode_output_identity(program: Program, episode: Episode) -> _EpisodeIdentity:
    """保存済みファイルとの照合に使う値を、エピソードごとに 1 回だけ作る。

    Args:
        program: 対象の番組。
        episode: 対象のエピソード。

    Returns:
        照合に使う番組名・エピソード名・日付。
    """
    program_titles = tuple(_program_storage_titles(program))
    episode_title = _safe_name(_episode_storage_title(episode))
    raw_title = (episode.title or episode.display_title or "").strip()
    return _EpisodeIdentity(
        program_titles=program_titles,
        episode_title=episode_title,
        episode_date=(episode.date or "").strip(),
        episode_dates=tuple(_episode_dates(episode)),
        raw_title=raw_title,
        match_title_variants=_match_title_variants(
            program_titles, episode_title, raw_title
        ),
    )


def _episode_output_patterns(program: Program, episode: Episode) -> list[str]:
    identity = _episode_output_identity(program, episode)
    title_variants = [identity.episode_title]
    yt_sanitized = _yt_dlp_sanitized_title(identity.raw_title)
    if yt_sanitized and yt_sanitized not in title_variants:
        title_variants.append(yt_sanitized)

    patterns: list[str] = []
    for program_title in identity.program_titles:
        esc_prog = glob.escape(program_title)
        max_bytes = _episode_title_max_bytes(program_title)
        per_prog_variants = list(
            dict.fromkeys(
                v
                for base in title_variants
                for v in (base, _truncate_utf8(base, max_bytes))
            )
        )
        for t_var in per_prog_variants:
            esc_ep = glob.escape(t_var)
            if identity.episode_dates:
                for date in identity.episode_dates:
                    patterns.append(f"{date}_{esc_prog}_{esc_ep}.*")
                    patterns.append(f"*_{date}_{esc_prog}_{esc_ep}.*")
            else:
                patterns.append(f"{esc_prog}_{esc_ep}.*")
                patterns.append(f"*_{esc_prog}_{esc_ep}.*")
    return patterns


def _episode_output_matches(
    path: Path, identity: _EpisodeIdentity, *, audio_only: bool = True
) -> bool:
    """path が identity のエピソードを保存したファイルかを返す。

    名前の照合を先に済ませ、名前が合ったものだけ実在するファイルかを確かめる (stat を減らす)。

    Args:
        path: 確かめるファイルのパス。
        identity: _episode_output_identity で作った照合用の値。
        audio_only: True なら音声ファイルだけを保存済みとみなす。

    Returns:
        保存済みのファイルなら True。
    """
    name = path.name
    # 一時ファイル、不完全ファイル、バックアップファイルを除外 (M4, G4, 2-1)
    if (
        name == MANIFEST_FILENAME
        or ".part" in name
        or name.endswith(".ytdl")
        or name.endswith(".bak")
        or name.endswith(BACKUP_SUFFIX)
    ):
        return False

    # audio_only の場合、音声ファイル以外（例: 変換失敗で残った .mp4）は保存済みとみなさない (M4)
    if audio_only and path.suffix.lower() not in AUDIO_EXTENSIONS:
        return False

    # 1) 日付による絞り込み (最も強力な指標)。UTC と JST の日付のどちらかを含めばよい (L1)
    if identity.episode_dates and not any(
        date in name for date in identity.episode_dates
    ):
        return False

    # 2) 番組タイトルが含まれているか (少なくとも1つ)
    if not any(title in _safe_name(name) for title in identity.program_titles):
        return False

    # 3) エピソードタイトルとの照合 (M5: 完全一致で「第1回」が「第1回 解説」に誤マッチするのを防止)
    if identity.raw_title:
        stem = path.stem
        if not any(
            tv and (stem.endswith(f"_{tv}") or stem == tv or f"_{tv}." in name)
            for tv in identity.match_title_variants
        ):
            return False

    return path.is_file()


def _list_cached_files(directory: Path) -> tuple[Path, ...]:
    """directory 直下のファイルを返す。フォルダの mtime が変わらない間は前回の結果を使う。

    走査はロックの外で行い、遅いフォルダ (NAS など) でもほかのスレッドを待たせない。

    Args:
        directory: 走査するフォルダ。

    Returns:
        直下のファイルのパス。フォルダが無いときや読めないときは空。
    """
    if not directory.is_dir():
        return ()

    try:
        current_mtime = directory.stat().st_mtime
    except OSError as e:
        logger.debug(f"ディレクトリのステータス取得失敗: {directory} ({e})")
        return ()

    with _FILE_SCAN_CACHE_LOCK:
        entry = _FILE_SCAN_CACHE.get(directory)
        if entry is not None and entry[0] == current_mtime:
            # ヒットした場合は末尾に移動 (LRU)
            _FILE_SCAN_CACHE.move_to_end(directory)
            return entry[1]

    try:
        files = tuple(p for p in directory.iterdir() if p.is_file())
    except OSError as e:
        logger.debug(f"ディレクトリ走査に失敗: {directory} ({e})")
        return ()

    with _FILE_SCAN_CACHE_LOCK:
        _FILE_SCAN_CACHE[directory] = (current_mtime, files)
        # 容量制限（超過時は最古エントリを削除）
        if len(_FILE_SCAN_CACHE) > _FILE_SCAN_CACHE_MAX_SIZE:
            removed_path, _ = _FILE_SCAN_CACHE.popitem(last=False)
            logger.debug(f"ファイルスキャンキャッシュ超過。削除: {removed_path}")
    return files


def _clear_file_scan_cache(directory: Path | None = None) -> None:
    with _FILE_SCAN_CACHE_LOCK:
        if directory:
            _FILE_SCAN_CACHE.pop(directory, None)
        else:
            _FILE_SCAN_CACHE.clear()


def _episode_output_candidates(
    program_dir: Path, program: Program, episode: Episode, *, audio_only: bool = True
) -> list[Path]:
    identity = _episode_output_identity(program, episode)

    files = _list_cached_files(program_dir)
    candidates = [
        path
        for path in files
        if _episode_output_matches(path, identity, audio_only=audio_only)
    ]

    def _safe_mtime(p: Path) -> float:
        try:
            return -p.stat().st_mtime
        except OSError as e:
            logger.debug(f"ファイルのステータス取得失敗: {p} ({e})")
            return 0.0

    candidates.sort(
        key=lambda path: (
            (
                0
                if identity.episode_date
                and any(
                    path.name.startswith(f"{identity.episode_date}_{program_title}_")
                    for program_title in identity.program_titles
                )
                else 1
            ),
            (
                0
                if identity.episode_title and f"_{identity.episode_title}." in path.name
                else 1
            ),
            AUDIO_SUFFIX_PRIORITY.get(path.suffix.lower(), _UNKNOWN_SUFFIX_PRIORITY),
            _safe_mtime(path),
        )
    )
    return candidates
