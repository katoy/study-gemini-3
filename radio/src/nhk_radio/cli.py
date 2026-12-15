"""Command-line entrypoint for the NHK radio downloader."""

import argparse
import logging
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from .cache import clear_all_cache
from .core import (
    NHK_GENRES,
    fetch_program_list,
    get_episode_list,
    resolve_program_from_url,
    url_to_program,
)
from .downloads import (
    cleanup_partial_episode_files,
    download_episode_command,
    is_episode_downloaded,
    mark_episode_downloaded,
    output_template,
    program_download_command,
    program_filename_template,
    program_output_dir,
    run_yt_dlp_subprocess,
    sync_episode_download_history,
)
from .logging_config import setup_logging
from .text import _format_program_broadcast

try:
    from .gui import browse_programs
except ImportError:
    # tkinter が無い環境でも URL モードと CLI の対話モードは使えるようにする (L6)
    browse_programs = None  # type: ignore[assignment]
from .types import Episode, Program

logger = logging.getLogger(__name__)

# 一覧の区切り線の幅 (文字数)
LIST_RULE_WIDTH = 70
# URL 指定のダウンロードで、1 件あたりに許す時間 (秒)
DOWNLOAD_TIMEOUT_PER_ITEM_SECONDS = 3600


def _format_summary(completed: int, failed: int) -> str:
    """ダウンロードの集計の文言を作る。

    Args:
        completed: 完了した件数。
        failed: 失敗した件数。

    Returns:
        「完了: N 件」。失敗があれば「 / 失敗: M 件」を続ける。
    """
    return f"完了: {completed} 件" + (f" / 失敗: {failed} 件" if failed else "")


def _parse_episode_selection(raw: str, count: int) -> list[int]:
    """カンマ区切りの番号の入力を、0 始まりの位置の一覧に変える。

    Args:
        raw: 入力された文字列 (例: "1,3,5")。
        count: 選べるエピソードの数。

    Returns:
        入力の順に並べた、0 始まりの位置の一覧。

    Raises:
        ValueError: 数字でない部分があるとき。
        IndexError: 1〜count の範囲外の番号があるとき。メッセージは利用者に見せる文言。
    """
    indices: list[int] = []
    for part in raw.split(","):
        number = int(part.strip())
        if not 1 <= number <= count:
            raise IndexError(f"{number} は範囲外です (1〜{count})。")
        indices.append(number - 1)
    return indices


def select_program(programs: list[Program]) -> Program | None:
    """番組一覧を表示してユーザーに選択させる"""
    print()
    print("=" * LIST_RULE_WIDTH)
    print(f"  NHK ラジオ 聞き逃し番組一覧  ({len(programs)} 番組)")
    print("=" * LIST_RULE_WIDTH)
    for i, p in enumerate(programs, 1):
        date = _format_program_broadcast(p)
        title = p.display_title or p.title
        print(f"  {i:3}. [{date}] {title}")
    print("=" * LIST_RULE_WIDTH)
    print("  0. キャンセル / URL を直接入力: u")
    print()

    while True:
        try:
            raw = input("番号を入力してください: ").strip()
            if raw == "0":
                return None
            if raw.lower() == "u":
                url = input("番組 URL を入力してください: ").strip()
                program = url_to_program(url)
                if program is None:
                    print(f"  URL の形式が正しくありません: {url}")
                    continue
                return program
            n = int(raw)
            if 1 <= n <= len(programs):
                return programs[n - 1]
            print(f"  1〜{len(programs)} または 0 / u を入力してください。")
        except EOFError:
            return None
        except ValueError:
            print("  数字を入力してください。")


def select_episodes(episodes: list[Episode]) -> list[Episode] | None:
    """エピソード一覧を表示して選択させる"""
    if not episodes:
        print("  利用可能なエピソードがありません。")
        return None

    print()
    print("-" * LIST_RULE_WIDTH)
    for i, ep in enumerate(episodes, 1):
        date_text = ep.display_date or (ep.date[:10] if ep.date else "----")
        btime = ep.broadcast_time or ""
        dur = ep.duration_str or ""
        meta = date_text
        if btime:
            meta = f"{meta} {btime}"
        if dur:
            meta = f"{meta} [{dur}]"
        print(f"  {i:3}. [{meta}] {ep.title}")
    print("-" * LIST_RULE_WIDTH)
    print(f"  a. 全件 ({len(episodes)} 件)")
    print("  0. 戻る")
    print()

    while True:
        try:
            raw = input("番号を入力 (複数はカンマ区切り, 例: 1,3,5): ").strip()
            if raw == "0":
                return None
            if raw.lower() == "a":
                return episodes
            return [episodes[i] for i in _parse_episode_selection(raw, len(episodes))]
        except EOFError:
            return None
        except IndexError as e:
            print(f"  {e}")
        except ValueError:
            print("  数字を入力してください。")


def download_episode(
    url: str,
    output_dir: Path,
    filename_template: str,
    *,
    audio_only: bool = True,
    on_output_path: Callable[[Path], None] | None = None,
) -> bool:
    """yt-dlp で1エピソードをダウンロードし、進捗を表示する

    on_output_path には、yt-dlp が出力した実際の保存先が渡される。
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    cmd = download_episode_command(
        url, output_dir, filename_template, audio_only=audio_only
    )

    logger.debug(f"ダウンロード開始: {url}")

    last_percent = -1.0

    def on_progress(
        percent: float | None, _eta: str | None, _status: str | None
    ) -> None:
        nonlocal last_percent
        if percent is not None and abs(percent - last_percent) >= 1.0:
            sys.stdout.write(f"\r  進捗: {percent:5.1f}%")
            sys.stdout.flush()
            last_percent = percent

    try:
        success = run_yt_dlp_subprocess(
            cmd, on_progress=on_progress, on_output_path=on_output_path
        )
        if last_percent >= 0:
            sys.stdout.write("\n")
            sys.stdout.flush()
        return success
    except KeyboardInterrupt:
        print("\n  中断されました。")
        raise


def download_url_direct(
    url: str,
    output_dir: Path,
    max_items: int | None,
    audio_only: bool,
    genre: str | None = None,
) -> int:
    """URL を直接指定してダウンロードする (非対話モード)。

    Returns:
        終了コード。成功なら 0、yt-dlp が失敗したらその終了コード、それ以外の失敗は 1。
    """
    program = resolve_program_from_url(url, genre=genre)
    if program is None:
        logger.error(f"URL の形式が正しくありません: {url}")
        return 1

    target_dir = program_output_dir(output_dir, program)
    target_dir.mkdir(parents=True, exist_ok=True)

    tmpl = output_template(
        target_dir, program_filename_template(program, max_items=bool(max_items))
    )

    cmd = program_download_command(
        program.url, tmpl, audio_only=audio_only, max_items=max_items
    )

    logger.info(f"番組: {program.display_title}")
    logger.info(f"保存先: {target_dir}")
    timeout = (
        DOWNLOAD_TIMEOUT_PER_ITEM_SECONDS
        if not max_items
        else max_items * DOWNLOAD_TIMEOUT_PER_ITEM_SECONDS
    )
    try:
        result = subprocess.run(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        logger.error(f"ダウンロードがタイムアウトしました ({timeout}秒)。")
        return 1
    except FileNotFoundError:
        logger.error(
            "yt-dlp コマンドが見つかりません。yt-dlp がインストールされているか確認してください。"
        )
        return 1
    if result.returncode != 0:
        logger.error(f"エラー (終了コード: {result.returncode})")
        return result.returncode
    logger.info("ダウンロード完了!")
    return 0


def _download_selected_episodes(
    program: Program, episodes: list[Episode], output_dir: Path, *, audio_only: bool
) -> tuple[int, int]:
    """選んだエピソードを順にダウンロードする。

    Args:
        program: 対象の番組。
        episodes: ダウンロードするエピソード。
        output_dir: 保存先のルートディレクトリ。
        audio_only: 音声だけを保存するか。

    Returns:
        (完了件数, 失敗件数)。保存済みでスキップした回はどちらにも数えない。
    """
    target_dir = program_output_dir(output_dir, program)
    filename_template = program_filename_template(program)
    downloaded_count = 0
    failed_count = 0
    for episode in episodes:
        title = episode.display_title or episode.title
        if is_episode_downloaded(output_dir, program, episode, audio_only=audio_only):
            logger.info(f"スキップ: {title} (保存済み)")
            continue
        output_paths: list[Path] = []
        try:
            success = download_episode(
                episode.url,
                target_dir,
                filename_template,
                audio_only=audio_only,
                on_output_path=output_paths.append,
            )
        except KeyboardInterrupt:
            cleanup_partial_episode_files(output_dir, program, episode)
            logger.info("ダウンロードが中断されました。")
            raise
        if not success:
            logger.error(f"失敗: {title}")
            failed_count += 1
            continue
        if output_paths and output_paths[-1].exists():
            # 実際の保存先が分かれば記録する。名前を詰めた回 (L5) は名前のパターン照合では見つからないため
            mark_episode_downloaded(output_dir, program, episode, output_paths[-1])
            downloaded_count += 1
            continue
        downloaded_path = sync_episode_download_history(
            output_dir, program, episode, audio_only=audio_only
        )
        if downloaded_path is None:
            logger.warning(f"ダウンロード履歴の記録に失敗: {title}")
        downloaded_count += 1
    return downloaded_count, failed_count


def _interactive_cli_fallback(
    programs: list[Program], output_dir: Path, *, audio_only: bool
) -> int:
    """GUI を使わない対話モード。終了コード (失敗があれば 1) を返す。"""
    program = select_program(programs)
    if program is None:
        print("終了します。")
        return 0

    try:
        episodes, _source = get_episode_list(program)
    except Exception as e:
        logger.error(f"エピソード一覧を取得できませんでした: {e}")
        return 1

    selected = select_episodes(episodes)
    if not selected:
        print("終了します。")
        return 0

    completed, failed = _download_selected_episodes(
        program, selected, output_dir, audio_only=audio_only
    )
    print(_format_summary(completed, failed))
    # 失敗があれば終了コードで呼び出し元に知らせる (L6)
    return 1 if failed else 0


def interactive_mode(
    output_dir: Path, genre: str | None = None, *, audio_only: bool = True
) -> int:
    """GUI (使えなければ CLI) の対話モード。終了コード (失敗があれば 1) を返す。"""
    # macOS における GUI 起動時の Mach port エラー出力を抑制するための試み
    if sys.platform == "darwin" and "TK_SILENCE_DEPRECATION" not in os.environ:
        os.environ["TK_SILENCE_DEPRECATION"] = "1"

    try:
        if browse_programs is None:
            raise RuntimeError("tkinter が利用できません")
        # programs=None を渡して、GUI 内部で非同期取得を開始させる
        program, episodes = browse_programs(
            None, output_dir, audio_only=audio_only, genre=genre
        )
    except RuntimeError as e:
        logger.warning(f"GUI を起動できませんでした: {e}")
        # GUI が使えない場合はフォールバック（ここでは従来通り同期取得が必要）
        programs = fetch_program_list(genre)
        if not programs:
            logger.error("番組が見つかりませんでした。")
            return 1
        return _interactive_cli_fallback(programs, output_dir, audio_only=audio_only)

    failed = 0
    if program and episodes:
        completed, failed = _download_selected_episodes(
            program, episodes, output_dir, audio_only=audio_only
        )
        logger.info(_format_summary(completed, failed))
    logger.info("終了します。")
    # 失敗があれば終了コードで呼び出し元に知らせる (L6)
    return 1 if failed else 0


def run_cli(args: argparse.Namespace) -> int:
    """コマンドライン引数に従って動き、終了コードを返す。"""
    # ロギングの設定
    setup_logging(debug=args.verbose)

    output_dir = Path(args.output_dir).expanduser()

    if args.clear_cache:
        removed = clear_all_cache()
        logger.info(f"キャッシュを削除しました: {removed} 件")
        return 0

    if args.url:
        return download_url_direct(
            args.url,
            output_dir,
            args.max_items,
            audio_only=not args.keep_video,
            genre=args.genre,
        )
    return interactive_mode(
        output_dir, genre=args.genre, audio_only=not args.keep_video
    )


def _positive_int(value: str) -> int:
    """argparse 用: 1 以上の整数だけを受け付ける (L6)。

    Args:
        value: コマンドラインで渡された文字列。

    Returns:
        1 以上の整数。

    Raises:
        argparse.ArgumentTypeError: 整数でない、または 1 未満のとき。
    """
    try:
        number = int(value)
    except ValueError as e:
        raise argparse.ArgumentTypeError(
            f"1 以上の整数を指定してください: {value}"
        ) from e
    if number < 1:
        raise argparse.ArgumentTypeError(f"1 以上の整数を指定してください: {value}")
    return number


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="NHK ラジオ 聞き逃し番組ダウンローダー (個人学習用)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使い方例:
  # 番組一覧から選択 (GUI 専用モード)
  python nhk_radio_dl.py
  # GUI 操作: 上段をクリックしてキャッシュ表示 / ダブルクリックで一覧取得 / 下段で複数選択してダウンロード

  # URL を直接指定してダウンロード
  python nhk_radio_dl.py "https://www.nhk.or.jp/radio/ondemand/detail.html?p=XXXX_01"

  # 直近5件をダウンロード
  python nhk_radio_dl.py <URL> -n 5

  # 番組一覧・エピソード一覧のキャッシュを削除
  python nhk_radio_dl.py --clear-cache

  # 保存先ディレクトリを指定
  python nhk_radio_dl.py -o ~/Downloads/nhk

  # 保存先は downloads/<site_id>_<corner_id>/YYYYMMDD_<番組名>_<回タイトル>.mp3
        """,
    )
    parser.add_argument("url", nargs="?", help="番組 URL (省略すると GUI モード)")
    parser.add_argument(
        "--output-dir",
        "-o",
        default="./downloads",
        help="保存先ディレクトリ (デフォルト: ./downloads)",
    )
    parser.add_argument(
        "--max-items",
        "-n",
        type=_positive_int,
        default=None,
        help="最大ダウンロード件数 (1 以上)",
    )
    parser.add_argument(
        "--keep-video", action="store_true", help="音声変換せず元ファイルを保持する"
    )
    parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="番組一覧・エピソード一覧のキャッシュを削除して終了する",
    )
    parser.add_argument(
        "--genre",
        "-g",
        choices=NHK_GENRES,
        default=None,
        metavar=f"{{{','.join(NHK_GENRES)}}}",
        help="番組ジャンルで絞り込む (省略すると全番組)",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true", help="詳細なログを出力する"
    )
    return parser


def main() -> None:
    parser = create_parser()
    args = parser.parse_args()
    sys.exit(run_cli(args))
