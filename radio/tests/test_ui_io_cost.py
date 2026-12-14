"""レビュー G13（UI スレッドでのファイル I/O）の回帰テスト。"""

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from nhk_radio.downloads import filesystem, manifest
from nhk_radio.types import Episode, Program

PROGRAM = Program(title="番組A", display_title="番組A", display_date="", site_id="SITE", corner_id="01", url="U")
# 一括判定の I/O を測るときのエピソード数と、どの回にも合わないファイルの数
EPISODE_COUNT = 10
UNRELATED_FILE_COUNT = 30


def _count_fs_calls(func) -> int:
    """func を実行し、その間の os.stat / os.lstat の呼び出し回数を返す。"""
    calls = 0
    real_stat, real_lstat = os.stat, os.lstat

    def counting_stat(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_stat(*args, **kwargs)

    def counting_lstat(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_lstat(*args, **kwargs)

    with patch("os.stat", counting_stat), patch("os.lstat", counting_lstat):
        func()
    return calls


def test_resolve_manifest_path_does_not_touch_filesystem(tmp_path: Path) -> None:
    """パス検証は字句的に行い、ファイルシステムに問い合わせない (NAS で UI が固まらないように)。"""
    calls = _count_fs_calls(lambda: manifest._resolve_manifest_path("a/b/c.mp3", tmp_path, PROGRAM))
    assert calls == 0


@pytest.mark.parametrize("saved", ["../../victim.mp3", "sub/../../../victim.mp3", "/etc/passwd"])
def test_resolve_manifest_path_rejects_outside(tmp_path: Path, saved: str) -> None:
    """字句的な検証でも、`..` や保存先の外の絶対パスは弾く。"""
    assert manifest._resolve_manifest_path(saved, tmp_path / "out", PROGRAM) is None


def test_resolve_manifest_path_accepts_inside_with_dotdot(tmp_path: Path) -> None:
    """`..` を含んでも、正規化して保存先の下に収まるパスは受け付ける。"""
    output_dir = tmp_path / "out"
    resolved = manifest._resolve_manifest_path("sub/../a.mp3", output_dir, PROGRAM)
    assert resolved == output_dir / "SITE_01" / "a.mp3"


def test_resolve_manifest_path_with_relative_output_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """保存先が相対パス (既定の ./downloads など) でも正しく判定する。"""
    monkeypatch.chdir(tmp_path)
    assert manifest._resolve_manifest_path("a.mp3", Path("downloads"), PROGRAM) is not None
    assert manifest._resolve_manifest_path("../../../x.mp3", Path("downloads"), PROGRAM) is None


def _episodes(count: int) -> list[Episode]:
    """同じ日に放送された、タイトルだけが違うエピソードを count 件作る。"""
    return [
        Episode(
            id=f"ep{i}", title=f"第{i}回", display_title=f"第{i}回", date="20240415",
            display_date="2024-04-15", broadcast_time="", duration_str="", url="",
        )
        for i in range(count)
    ]


def _make_saved_files(output_dir: Path) -> None:
    """各エピソードの保存済みファイルと、どの回にも合わないファイルを作る。"""
    program_dir = filesystem.program_output_dir(output_dir, PROGRAM)
    program_dir.mkdir(parents=True)
    for episode in _episodes(EPISODE_COUNT):
        (program_dir / f"20240415_番組A_{episode.title}.mp3").write_text("x", encoding="utf-8")
    for i in range(UNRELATED_FILE_COUNT):
        (program_dir / f"20240501_番組A_別の回{i}.mp3").write_text("x", encoding="utf-8")


def test_get_downloaded_episode_keys_stats_only_matched_files(tmp_path: Path) -> None:
    """保存済みの一括判定で、エピソード数 × ファイル数の stat をしない。

    名前が合ったファイルだけを stat するため、エピソードを増やしても増える stat は合ったファイルの数だけ。
    """
    _make_saved_files(tmp_path)
    one, many = _episodes(1), _episodes(EPISODE_COUNT)
    # マニフェストとフォルダ走査のキャッシュを温めてから測る
    manifest.get_downloaded_episode_keys(tmp_path, PROGRAM, many)

    keys: set[str] = set()
    calls_one = _count_fs_calls(lambda: manifest.get_downloaded_episode_keys(tmp_path, PROGRAM, one))
    calls_many = _count_fs_calls(lambda: keys.update(manifest.get_downloaded_episode_keys(tmp_path, PROGRAM, many)))

    assert keys == {episode.id for episode in many}
    assert calls_many - calls_one == EPISODE_COUNT - 1


def test_get_downloaded_episode_keys_sanitizes_each_title_once(tmp_path: Path) -> None:
    """タイトルの無害化 (yt-dlp) は、ファイルごとではなくエピソードごとに 1 回だけ行う。"""
    import yt_dlp.utils

    _make_saved_files(tmp_path)
    with patch("yt_dlp.utils.sanitize_filename", wraps=yt_dlp.utils.sanitize_filename) as sanitize_mock:
        manifest.get_downloaded_episode_keys(tmp_path, PROGRAM, _episodes(EPISODE_COUNT))

    assert sanitize_mock.call_count == EPISODE_COUNT
