"""テスト用の Program と Episode を作る関数。

pytest 形式のテストと unittest.TestCase のどちらからも使えるよう、フィクスチャではなく普通の関数にする。
"""

import json
import os
from pathlib import Path
from typing import Any

from nhk_radio import downloads
from nhk_radio.types import Episode, Program


def make_program(index: int = 1, **overrides: Any) -> Program:
    """index 番目のテスト用 Program を作る。

    既定値は、タイトル「番組{index}」、表示日付 2024-04-15、site_id「S{index}」、corner_id「01」、url「U{index}」。
    display_title を指定しないときは title と同じにする。テストが頼る値は overrides で明示する。

    Args:
        index: 番組の番号。既定のタイトル、site_id、url に使う。
        **overrides: Program の各フィールドの上書き。

    Returns:
        作った Program。
    """
    title = overrides.pop("title", f"番組{index}")
    fields: dict[str, Any] = {
        "title": title,
        "display_title": title,
        "display_date": "2024-04-15",
        "site_id": f"S{index}",
        "corner_id": "01",
        "url": f"U{index}",
        "started_at": "2024-04-15T05:00:00+09:00",
    }
    fields.update(overrides)
    return Program(**fields)


def make_episode(episode_id: str = "ep1", **overrides: Any) -> Episode:
    """テスト用の Episode を作る。

    既定値は、タイトル episode_id、日付 20240415 (表示は 2024-04-15)、放送時刻・長さ・url は空。
    display_title を指定しないときは title と同じにする。テストが頼る値は overrides で明示する。

    Args:
        episode_id: エピソードの ID。既定のタイトルにも使う。
        **overrides: Episode の各フィールドの上書き。

    Returns:
        作った Episode。
    """
    title = overrides.pop("title", episode_id)
    fields: dict[str, Any] = {
        "id": episode_id,
        "title": title,
        "display_title": title,
        "date": "20240415",
        "display_date": "2024-04-15",
        "broadcast_time": "",
        "duration_str": "",
        "url": "",
    }
    fields.update(overrides)
    return Episode(**fields)


# GUI のテストで使う 2 番組 (音楽の番組A と語学の番組B)。Program は変更できないので共有してよい
SAMPLE_PROGRAMS: tuple[Program, ...] = (
    make_program(1, title="番組A", genre="music"),
    make_program(2, title="番組B", display_date="2024-04-16", corner_id="02", genre="language"),
)

# 保存先とマニフェストのテストで使う番組と回。ジャンルがあるので、旧形式 (ジャンル名のフォルダ) の保存先も探す
DOWNLOAD_PROGRAM = make_program(
    title="番組A",
    display_date="2024-04-15(月)",
    site_id="SITE",
    url="https://example.com/SITE_01",
    genre="language",
    genre_label="語学",
)
DOWNLOAD_EPISODE = make_episode("ep-1", title="第1回", url="https://example.com/ep1")


def make_symlinked_output_dir(tmp_path: Path, program: Program, episode: Episode) -> tuple[Path, Path]:
    """番組フォルダの中に保存先の外を指すフォルダのリンクを作り、マニフェストからリンクの先のファイルを指す。

    Args:
        tmp_path: 作業用の一時フォルダ。
        program: 番組フォルダを決める番組。
        episode: マニフェストに記録する回。

    Returns:
        保存先フォルダと、保存先の外にある守るべきファイル (中身は "important")。
    """
    output_dir = tmp_path / "out"
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "victim.mp3"
    victim.write_text("important", encoding="utf-8")
    program_dir = downloads.program_output_dir(output_dir, program)
    program_dir.mkdir(parents=True)
    os.symlink(outside, program_dir / "sub")
    (program_dir / ".downloaded.json").write_text(
        json.dumps({"paths": {downloads.episode_key(episode): "sub/victim.mp3"}}), encoding="utf-8"
    )
    return output_dir, victim


def write_download_manifest(output_dir: Path, saved_path: str) -> None:
    """DOWNLOAD_PROGRAM の番組フォルダに、DOWNLOAD_EPISODE の保存先を saved_path とするマニフェストを書く。"""
    program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
    program_dir.mkdir(parents=True, exist_ok=True)
    (program_dir / ".downloaded.json").write_text(
        json.dumps({"paths": {downloads.episode_key(DOWNLOAD_EPISODE): saved_path}}), encoding="utf-8"
    )
