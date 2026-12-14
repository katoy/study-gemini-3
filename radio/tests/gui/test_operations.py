"""番組・エピソード一覧の操作 (gui/listing/operations.py) が、保存先の外や危険な URL を扱わないことのテスト。"""

import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from nhk_radio import downloads
from nhk_radio.types import Program
from tests.factories import DOWNLOAD_EPISODE, DOWNLOAD_PROGRAM, make_symlinked_output_dir, write_download_manifest


def _operations_host(**attrs: Any) -> Any:
    """GuiOperationsMixin のメソッドを、必要な属性だけを持つ self で呼ぶための入れ物を作る。

    型検査では mixin が抽象クラスになるため、Any として作る (実行時の基底は object)。
    """
    from nhk_radio.gui.listing.operations import GuiOperationsMixin

    mixin_class: Any = GuiOperationsMixin
    host = mixin_class()
    vars(host).update(attrs)
    return host


def test_play_episode_file_rejects_non_media_extension(tmp_path: Path) -> None:
    """--keep-video 時でもメディア拡張子以外のファイル（スクリプト等）は再生・起動しない。"""
    pytest.importorskip("tkinter")

    output_dir = tmp_path / "out"
    program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
    program_dir.mkdir(parents=True)
    payload = program_dir / "payload.sh"
    payload.write_text("#!/bin/sh\necho evil\n", encoding="utf-8")
    write_download_manifest(output_dir, "payload.sh")

    status = MagicMock()
    fake_self = _operations_host(
        episode_view=SimpleNamespace(episodes_by_item={"item": DOWNLOAD_EPISODE}),
        displayed_program=DOWNLOAD_PROGRAM,
        output_dir=output_dir,
        audio_only=False,
        status_var=status,
    )
    with patch("subprocess.Popen") as popen_mock:
        fake_self._play_episode_file("item")

    popen_mock.assert_not_called()
    assert "再生できないファイル形式" in status.set.call_args.args[0]


def test_play_episode_file_rejects_outside_symlink_parent(tmp_path: Path) -> None:
    """親ディレクトリのシンボリックリンクが保存先の外を指していれば再生しない。"""
    if sys.platform == "win32":  # pragma: no cover
        pytest.skip("シンボリックリンクの作成に権限が要る")
    pytest.importorskip("tkinter")

    output_dir = tmp_path / "out"
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "victim.mp3"
    victim.write_text("x", encoding="utf-8")
    program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
    program_dir.mkdir(parents=True)
    os.symlink(outside, program_dir / "sub")
    write_download_manifest(output_dir, "sub/victim.mp3")

    status = MagicMock()
    fake_self = _operations_host(
        episode_view=SimpleNamespace(episodes_by_item={"item": DOWNLOAD_EPISODE}),
        displayed_program=DOWNLOAD_PROGRAM,
        output_dir=output_dir,
        audio_only=True,
        status_var=status,
    )
    with patch("subprocess.Popen") as popen_mock:
        fake_self._play_episode_file("item")

    popen_mock.assert_not_called()
    assert "保存先の外" in status.set.call_args.args[0]


def test_play_episode_file_rejects_file_symlink_pointing_outside(tmp_path: Path) -> None:
    """ファイル自体のシンボリックリンクが保存先の外を指している場合も再生しない。"""
    if sys.platform == "win32":  # pragma: no cover
        pytest.skip("シンボリックリンクの作成に権限が要る")
    pytest.importorskip("tkinter")

    output_dir = tmp_path / "out"
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "victim.mp3"
    victim.write_text("x", encoding="utf-8")
    program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
    program_dir.mkdir(parents=True)
    os.symlink(victim, program_dir / "link.mp3")
    write_download_manifest(output_dir, "link.mp3")

    status = MagicMock()
    fake_self = _operations_host(
        episode_view=SimpleNamespace(episodes_by_item={"item": DOWNLOAD_EPISODE}),
        displayed_program=DOWNLOAD_PROGRAM,
        output_dir=output_dir,
        audio_only=True,
        status_var=status,
    )
    with patch("subprocess.Popen") as popen_mock:
        fake_self._play_episode_file("item")

    popen_mock.assert_not_called()
    assert "保存先の外" in status.set.call_args.args[0]


def test_play_episode_file_allows_valid_media_inside_output_dir(tmp_path: Path) -> None:
    """保存先内の許可されたメディアファイル（.mp4 等）は絶対パスで再生できる。"""
    pytest.importorskip("tkinter")

    output_dir = tmp_path / "out"
    program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
    program_dir.mkdir(parents=True)
    media = program_dir / "valid.mp4"
    media.write_text("x", encoding="utf-8")
    write_download_manifest(output_dir, "valid.mp4")

    status = MagicMock()
    fake_self = _operations_host(
        episode_view=SimpleNamespace(episodes_by_item={"item": DOWNLOAD_EPISODE}),
        displayed_program=DOWNLOAD_PROGRAM,
        output_dir=output_dir,
        audio_only=False,
        status_var=status,
    )
    with patch("sys.platform", "darwin"), patch("subprocess.Popen") as popen_mock:
        fake_self._play_episode_file("item")

    popen_mock.assert_called_once_with(["open", os.path.abspath(media)])
    assert "再生中: valid.mp4" in status.set.call_args.args[0]


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "javascript:alert(1)",
        "file:///etc/passwd",
        "https://evil.example.com/radio/ondemand/detail.html?p=SITE_01",
    ],
)
def test_open_nhk_program_page_rejects_unsafe_url(unsafe_url: str) -> None:
    """www.nhk.or.jp 以外や http/https 以外の URL は webbrowser.open に渡さない。"""
    pytest.importorskip("tkinter")
    from nhk_radio.gui.listing.programs import GuiProgramsMixin

    prog = Program(
        title="番組A",
        display_title="番組A",
        display_date="----",
        site_id="SITE",
        corner_id="01",
        url=unsafe_url,
    )
    status = MagicMock()
    fake_self = SimpleNamespace(displayed_program=prog, status_var=status)
    with patch("nhk_radio.gui.listing.programs.webbrowser.open") as open_mock:
        GuiProgramsMixin._open_nhk_program_page(fake_self)  # type: ignore[arg-type]

    open_mock.assert_not_called()
    assert "無効な番組 URL" in status.set.call_args.args[0]


def test_open_nhk_program_page_allows_valid_nhk_url() -> None:
    """正規の NHK 番組 URL は webbrowser.open で開く。"""
    pytest.importorskip("tkinter")
    from nhk_radio.gui.listing.programs import GuiProgramsMixin

    valid_url = "https://www.nhk.or.jp/radio/ondemand/detail.html?p=SITE_01"
    prog = Program(
        title="番組A",
        display_title="番組A",
        display_date="----",
        site_id="SITE",
        corner_id="01",
        url=valid_url,
    )
    status = MagicMock()
    fake_self = SimpleNamespace(displayed_program=prog, status_var=status)
    with patch("nhk_radio.gui.listing.programs.webbrowser.open") as open_mock:
        GuiProgramsMixin._open_nhk_program_page(fake_self)  # type: ignore[arg-type]

    open_mock.assert_called_once_with(valid_url)


# シンボリックリンクの作成に権限が要るため、Windows では飛ばす
_SKIP_ON_WINDOWS = pytest.mark.skipif(sys.platform == "win32", reason="シンボリックリンクの作成に権限が要る")


@_SKIP_ON_WINDOWS
def test_delete_episode_file_refuses_file_outside_output_dir(tmp_path: Path) -> None:
    """GUI の削除は、リンクをたどると保存先の外を指すファイルを消さない。"""
    from unittest.mock import MagicMock

    output_dir, victim = make_symlinked_output_dir(tmp_path, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)
    status = MagicMock()
    fake_self = _operations_host(
        episode_view=SimpleNamespace(episodes_by_item={"item": DOWNLOAD_EPISODE}),
        displayed_program=DOWNLOAD_PROGRAM,
        output_dir=output_dir,
        audio_only=True,
        status_var=status,
    )
    with patch("nhk_radio.gui.listing.operations.messagebox.askyesno") as ask_mock:
        fake_self._delete_episode_file("item")

    ask_mock.assert_not_called()
    assert victim.read_text(encoding="utf-8") == "important"
    assert "保存先の外" in status.set.call_args.args[0]
