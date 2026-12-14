"""セキュリティ (パストラバーサル、シンボリックリンク、yt-dlp の引数とテンプレート、URL の検証) のテスト。

レビュー L4 と 2026-11-17 セキュリティレビューの回帰テストを含む。GUI の操作に関わるものは tests/gui/test_operations.py にある。
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yt_dlp

from nhk_radio import cache, cli, core, downloads
from nhk_radio.downloads import filesystem
from nhk_radio.types import Episode, Program
from tests.factories import (
    DOWNLOAD_EPISODE,
    DOWNLOAD_PROGRAM,
    make_program,
    make_symlinked_output_dir,
    write_download_manifest,
)


def _render(template: str) -> str:
    """yt-dlp に出力テンプレートを展開させた結果を返す。"""
    with yt_dlp.YoutubeDL({"outtmpl": template, "quiet": True}) as ydl:
        return ydl.prepare_filename({"title": "T", "ext": "mp3", "id": "x", "upload_date": "20240415"})


# ── マニフェストのパス検証 ─────────────────────────────


def test_find_episode_downloaded_path_rejects_parent_traversal(tmp_path: Path) -> None:
    """マニフェストの `../` で保存先の外を指すパスは返さない。"""
    output_dir = tmp_path / "out"
    outside = tmp_path / "victim.mp3"
    outside.write_text("x", encoding="utf-8")
    write_download_manifest(output_dir, "../../victim.mp3")

    assert downloads.find_episode_downloaded_path(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE) is None


def test_find_episode_downloaded_path_rejects_absolute_outside(tmp_path: Path) -> None:
    """マニフェストの絶対パスが保存先の外なら返さない。"""
    output_dir = tmp_path / "out"
    outside = tmp_path / "victim.mp3"
    outside.write_text("x", encoding="utf-8")
    write_download_manifest(output_dir, str(outside))

    assert downloads.find_episode_downloaded_path(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE) is None


def test_find_episode_downloaded_path_accepts_absolute_inside(tmp_path: Path) -> None:
    """保存先の下にある絶対パス（旧ディレクトリの記録）は従来どおり返す。"""
    output_dir = tmp_path / "out"
    legacy = output_dir / "語学" / "別名" / "saved.mp3"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("x", encoding="utf-8")
    write_download_manifest(output_dir, str(legacy))

    assert downloads.find_episode_downloaded_path(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE) == legacy


def test_check_downloaded_episodes_ignores_outside_path(tmp_path: Path) -> None:
    """保存済み判定でも、保存先の外を指すマニフェストの記録は数えない。"""
    output_dir = tmp_path / "out"
    (tmp_path / "victim.mp3").write_text("x", encoding="utf-8")
    write_download_manifest(output_dir, "../../victim.mp3")

    assert downloads.get_downloaded_episode_keys(output_dir, DOWNLOAD_PROGRAM, [DOWNLOAD_EPISODE]) == set()


# ── yt-dlp コマンドの `--` ─────────────────────────────


def test_yt_dlp_command_puts_double_dash_before_url() -> None:
    """URL の直前に `--` を置き、`-` で始まる URL をオプションと解釈させない。"""
    cmd = downloads.program_download_command("--exec=evil", "x", audio_only=True, max_items=None)

    assert cmd[-2:] == ["--", "--exec=evil"]


def test_download_episode_command_puts_double_dash_before_url() -> None:
    """エピソード用のコマンドでも URL の直前に `--` を置く。"""
    cmd = downloads.download_episode_command("https://e", Path("/tmp"), "%(title)s.%(ext)s")

    assert cmd[-2:] == ["--", "https://e"]


# ── 出力テンプレートの `%` エスケープ ─────────────────────


def test_program_filename_template_escapes_percent() -> None:
    """番組名の `%` は `%%` にエスケープし、yt-dlp が番組名をそのまま出力する。"""
    template = downloads.program_filename_template(make_program(title="100%(新)"))

    title_bytes = downloads.filesystem._episode_title_max_bytes("100%(新)")
    date_field = downloads.filesystem.FILENAME_DATE_FIELD
    assert template == f"{date_field}_100%%(新)_%(title).{title_bytes}B.%(ext)s"
    assert _render(template) == "20240415_100%(新)_T.mp3"


def test_download_episode_command_escapes_percent_in_output_dir() -> None:
    """保存先ディレクトリ名の `%` もエスケープする。"""
    cmd = downloads.download_episode_command("https://e", Path("/tmp/50%(dir)"), "%(title)s.%(ext)s")
    template = cmd[cmd.index("-o") + 1]

    assert template == str(Path("/tmp/50%%(dir)") / "%(title)s.%(ext)s")
    assert _render(template) == str(Path("/tmp/50%(dir)") / "T.mp3")


def test_output_template_without_percent_is_unchanged() -> None:
    """`%` を含まない保存先はそのまま連結する。"""
    assert downloads.output_template(Path("/tmp/out"), "a.mp3") == str(Path("/tmp/out") / "a.mp3")


# ── site_id / corner_id の無害化 ─────────────────────────


def test_program_storage_id_sanitizes_ids() -> None:
    """site_id / corner_id のパス区切りを置き換え、保存先の外へ出ないようにする。"""
    storage_id = filesystem._program_storage_id(make_program(site_id="../../etc", corner_id="a/b"))

    assert "/" not in storage_id
    assert "\\" not in storage_id
    assert storage_id == ".._.._etc_a_b"


def test_program_storage_id_keeps_normal_ids() -> None:
    """通常の英数字の ID は変わらない（既存の保存先を保つ）。"""
    assert filesystem._program_storage_id(make_program(site_id="SITE", corner_id="01")) == "SITE_01"


# ── S1: _play_episode_file のメディア拡張子と境界検証 ────────────────


# ── S2: open_downloaded_folder のディレクトリ検証と絶対パス化 ──────────


def test_open_downloaded_folder_rejects_regular_file(tmp_path: Path) -> None:
    """ディレクトリではない通常ファイルを渡された場合は開かずに False を返す。"""
    regular_file = tmp_path / "payload.sh"
    regular_file.write_text("#!/bin/sh\n", encoding="utf-8")

    with patch("subprocess.run") as run_mock:
        assert downloads.open_downloaded_folder(regular_file) is False

    run_mock.assert_not_called()


def test_open_downloaded_folder_resolves_dash_prefixed_relative_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`-` で始まる相対パスでも絶対パスに解決し、コマンドオプションと誤認させない。"""
    dash_dir = tmp_path / "-a"
    dash_dir.mkdir()
    monkeypatch.chdir(tmp_path)

    with patch("sys.platform", "darwin"), patch("subprocess.run") as run_mock:
        assert downloads.open_downloaded_folder(Path("-a")) is True

    expected = os.path.abspath(dash_dir)
    assert not expected.startswith("-")
    run_mock.assert_called_once_with(["open", expected], check=True)


# ── S3: URL のスキーム/ホスト検証と正規化 URL 引き渡し ────────────────


def test_url_to_program_rejects_untrusted_scheme_and_host() -> None:
    """www.nhk.or.jp 以外のホストや http/https 以外のスキームを拒否する。"""
    assert core.url_to_program("https://evil.example.com/detail.html?p=SITE_01") is None
    assert core.url_to_program("file:///etc/passwd?p=SITE_01") is None
    assert core.url_to_program("https://www.nhk.or.jp/radio/ondemand/") is None
    parsed = core.url_to_program("https://www.nhk.or.jp/radio/ondemand/detail.html?p=SITE_01")
    assert parsed is not None
    assert parsed.url == "https://www.nhk.or.jp/radio/ondemand/detail.html?p=SITE_01"


def test_download_url_direct_passes_canonical_program_url(tmp_path: Path) -> None:
    """download_url_direct は生入力 URL ではなく正規化済みの program.url を yt-dlp へ渡す。"""
    raw_url = "https://www.nhk.or.jp/radio/player/ondemand.html?p=SITE_01&extra=1"
    canonical_program = Program(
        title="SITE_01",
        display_title="SITE_01",
        display_date="----",
        site_id="SITE",
        corner_id="01",
        url="https://www.nhk.or.jp/radio/ondemand/detail.html?p=SITE_01",
    )
    with (
        patch.object(cli, "resolve_program_from_url", return_value=canonical_program),
        patch.object(cli, "program_download_command", wraps=cli.program_download_command) as cmd_spy,
        patch.object(cli.subprocess, "run", return_value=subprocess.CompletedProcess(args=[], returncode=0)),
    ):
        cli.download_url_direct(raw_url, tmp_path, None, True)

    assert cmd_spy.call_args.args[0] == canonical_program.url


# ── S4: _open_nhk_program_page の URL スキーム/ホスト検証 ─────────────


# ── S5: キャッシュパスのサニタイズ ────────────────────────────────────


def test_cache_paths_sanitize_traversal_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """番組・エピソードキャッシュのパス生成時にパストラバーサルを防ぐ。"""
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("NHK_RADIO_CACHE_DIR", str(cache_root))

    malicious = make_program(site_id="../../etc", corner_id="a/b")
    ep_path = cache._episode_cache_path(malicious)
    prog_path = cache._program_cache_path("../../secret")

    assert ep_path.parent == cache_root / "episodes"
    assert ep_path.resolve().is_relative_to((cache_root / "episodes").resolve())
    assert "/" not in ep_path.name
    assert "\\" not in ep_path.name

    assert prog_path.parent == cache_root / "programs"
    assert prog_path.resolve().is_relative_to((cache_root / "programs").resolve())
    assert "/" not in prog_path.name
    assert "\\" not in prog_path.name


# ── S6: エピソード URL とキャッシュ復元 URL の検証 ──────────────────────


def test_parse_episode_info_rejects_unsafe_id_and_fallback_url() -> None:
    """不正な ep_id や信頼できないフォールバック URL を受け入れない。"""
    ep_bad_id = core._parse_episode_info(
        {"id": "ep1&extra=1", "title": "T", "webpage_url": "https://evil.example.com/x"}
    )
    assert ep_bad_id.id == ""
    assert ep_bad_id.url == ""

    ep_bad_fallback = core._parse_episode_info({"title": "T", "url": "file:///etc/passwd"})
    assert ep_bad_fallback.url == ""

    ep_stream = core._parse_episode_info(
        {"title": "T", "url": "https://vod-stream.nhk.jp/radioondemand/x.m3u8"}
    )
    assert ep_stream.url == "https://vod-stream.nhk.jp/radioondemand/x.m3u8"

    ep_valid = core._parse_episode_info({"id": "M65G6QLKMY_01_123", "title": "T"})
    assert ep_valid.url == "https://www.nhk.or.jp/radio/player/ondemand.html?p=M65G6QLKMY_01_123"


def test_resolve_program_from_url_enforces_canonical_url_on_cached_program() -> None:
    """キャッシュ内の番組情報に別 URL が入っていても、正規化済み URL で上書きして返す。"""
    tampered = Program(
        title="番組A",
        display_title="番組A",
        display_date="----",
        site_id="SITE",
        corner_id="01",
        url="https://evil.example.com/hijack",
    )
    with patch.object(core, "load_program_cache", return_value=[tampered]):
        resolved = core.resolve_program_from_url("https://www.nhk.or.jp/radio/ondemand/detail.html?p=SITE_01")

    assert resolved is not None
    assert resolved.url == "https://www.nhk.or.jp/radio/ondemand/detail.html?p=SITE_01"


# ── S7: macOS .app バンドル拒否とクリーンアップのシンボリックリンク検証 ──


def test_open_downloaded_folder_rejects_macos_app_bundle(tmp_path: Path) -> None:
    """macOS の .app バンドルはディレクトリであっても開かない。"""
    app_dir = tmp_path / "Evil.app"
    app_dir.mkdir()
    alias_dir = tmp_path / "normal_folder"
    if sys.platform != "win32":
        os.symlink(app_dir, alias_dir)

    with patch("subprocess.run") as run_mock:
        assert downloads.open_downloaded_folder(app_dir) is False
        if sys.platform != "win32":
            assert downloads.open_downloaded_folder(alias_dir) is False

    run_mock.assert_not_called()


def test_cleanup_partial_and_residual_skip_symlinked_program_dir(tmp_path: Path) -> None:
    """保存先外のディレクトリを指すシンボリックリンク先ではクリーンアップを行わない。"""
    if sys.platform == "win32":  # pragma: no cover
        pytest.skip("シンボリックリンクの作成に権限が要る")

    output_dir = tmp_path / "out"
    output_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    victim_part = outside / "20240415_番組A_第1回.mp3.part"
    victim_bak = outside / "20240415_番組A_第1回.mp3.nhkradio-bak"
    victim_part.write_text("keep", encoding="utf-8")
    victim_bak.write_text("keep", encoding="utf-8")

    program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
    os.symlink(outside, program_dir)

    downloads.cleanup_partial_episode_files(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)
    assert victim_part.exists()
    assert victim_bak.exists()

    cleaned = downloads.cleanup_residual_backup_files(output_dir)
    assert cleaned == 0
    assert victim_bak.exists()


# ── S8: mark_episode_downloaded の境界チェックと .aac/.wav 検出 ────────


def test_mark_episode_downloaded_ignores_outside_path(tmp_path: Path) -> None:
    """保存先ディレクトリ外のパスはマニフェストに記録しない。"""
    output_dir = tmp_path / "out"
    outside_file = tmp_path / "outside.mp3"
    outside_file.write_text("x", encoding="utf-8")
    program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
    program_dir.mkdir(parents=True)

    assert downloads.mark_episode_downloaded(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE, outside_file) is True
    manifest = json.loads((program_dir / ".downloaded.json").read_text(encoding="utf-8"))
    assert manifest["paths"] == {}


def test_runner_captures_aac_and_wav_output_paths(tmp_path: Path) -> None:
    """run_yt_dlp_subprocess の on_output_path は .aac / .wav も検出する。"""
    aac_path = tmp_path / "ep1.aac"
    wav_path = tmp_path / "ep2.wav"
    proc = MagicMock()
    proc.stdout = [f"{aac_path}\n", f"{wav_path}\n"]
    proc.wait.return_value = 0

    captured: list[Path] = []
    with patch("subprocess.Popen", return_value=proc):
        assert downloads.run_yt_dlp_subprocess(["yt-dlp"], on_output_path=captured.append) is True

    assert captured == [aac_path, wav_path]


# ── B3: 長いタイトルで切り詰められたファイル名の照合・クリーンアップ ────


def test_truncated_episode_title_matches_and_cleans_up_without_manifest(tmp_path: Path) -> None:
    """%(title).NB で切り詰められた長いエピソード名も、マニフェスト無しで照合・掃除できる。"""
    long_title = "あ" * 200
    ep = Episode(
        id="ep-long",
        title=long_title,
        display_title=long_title,
        date="20240415",
        display_date="2024-04-15(月)",
        broadcast_time="",
        duration_str="",
        url="https://www.nhk.or.jp/radio/player/ondemand.html?p=SITE_01_1",
    )
    template = downloads.program_filename_template(DOWNLOAD_PROGRAM)
    with yt_dlp.YoutubeDL({"outtmpl": f"/tmp/dir/{template}", "quiet": True}) as ydl:
        rendered_name = Path(
            ydl.prepare_filename({"title": long_title, "ext": "mp3", "id": "ep-long", "upload_date": "20240415"})
        ).name

    program_dir = downloads.program_output_dir(tmp_path, DOWNLOAD_PROGRAM)
    program_dir.mkdir(parents=True)
    saved_file = program_dir / rendered_name
    saved_file.write_text("audio", encoding="utf-8")

    assert downloads.find_episode_downloaded_path(tmp_path, DOWNLOAD_PROGRAM, ep) == saved_file
    assert downloads.is_episode_downloaded(tmp_path, DOWNLOAD_PROGRAM, ep) is True

    part_file = program_dir / f"{rendered_name}.part"
    part_file.write_text("partial", encoding="utf-8")
    downloads.cleanup_partial_episode_files(tmp_path, DOWNLOAD_PROGRAM, ep)
    assert not part_file.exists()


# ── シンボリックリンクを解決して保存先の外を触らない ─────────────────

# シンボリックリンクの作成に権限が要るため、Windows では飛ばす
_SKIP_ON_WINDOWS = pytest.mark.skipif(sys.platform == "win32", reason="シンボリックリンクの作成に権限が要る")


@_SKIP_ON_WINDOWS
def test_is_within_output_dir_rejects_symlinked_parent(tmp_path: Path) -> None:
    """親ディレクトリのリンクが保存先の外を指していれば、外と判定する。"""
    output_dir, victim = make_symlinked_output_dir(tmp_path, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)
    path = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM) / "sub" / "victim.mp3"

    assert downloads.is_within_output_dir(path, output_dir) is False
    assert downloads.is_within_output_dir(victim, output_dir) is False


@_SKIP_ON_WINDOWS
def test_is_within_output_dir_accepts_regular_and_file_symlink(tmp_path: Path) -> None:
    """保存先の下の普通のファイルと、保存先の下に置いたファイルのリンクは中と判定する。

    ファイル自体のリンクは、削除してもリンクが消えるだけなので問題ない。
    """
    output_dir = tmp_path / "out"
    program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
    program_dir.mkdir(parents=True)
    regular = program_dir / "a.mp3"
    regular.write_text("x", encoding="utf-8")
    link = program_dir / "link.mp3"
    os.symlink(tmp_path, link)

    assert downloads.is_within_output_dir(regular, output_dir) is True
    assert downloads.is_within_output_dir(link, output_dir) is True


@_SKIP_ON_WINDOWS
def test_is_within_output_dir_returns_false_on_os_error(tmp_path: Path) -> None:
    """パスを解決できないときは、安全側に倒して外と判定する。"""
    with patch.object(Path, "resolve", side_effect=OSError("loop")):
        assert downloads.is_within_output_dir(tmp_path / "a.mp3", tmp_path) is False
