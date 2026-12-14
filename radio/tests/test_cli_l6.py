"""レビュー L6（cli.py）の回帰テスト。"""

import importlib.util
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from nhk_radio import cli
from nhk_radio.types import Episode, Program

PROGRAM = Program(title="P", display_title="P", display_date="", site_id="S", corner_id="01", url="U")


def _episode(episode_id: str) -> Episode:
    """テスト用の Episode を作る。"""
    return Episode(
        id=episode_id, title=episode_id, display_title=episode_id, date="20240415",
        display_date="2024-04-15", broadcast_time="", duration_str="", url=f"https://example.com/{episode_id}",
    )


# ── tkinter が無い環境 ─────────────────────────────


def test_cli_imports_without_tkinter() -> None:
    """tkinter が無くても cli を import でき、URL モードを使える。"""
    code = (
        "import sys\n"
        "sys.modules['tkinter'] = None\n"
        "import nhk_radio.cli as cli\n"
        "print(cli.browse_programs is None)\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "True"


def test_cli_module_sets_browse_programs_none_when_gui_import_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """GUI を import できないときは browse_programs を None にする。

    上の別プロセスのテストはカバレッジに数えられないため、同じプロセスで cli.py を
    別名のモジュールとして読み込み直して確かめる (本物の nhk_radio.cli は差し替えない)。
    """
    spec = importlib.util.spec_from_file_location("nhk_radio._cli_without_gui", cli.__file__)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    original_browse_programs = cli.browse_programs
    monkeypatch.setitem(sys.modules, "nhk_radio.gui", None)

    spec.loader.exec_module(module)

    assert module.browse_programs is None
    assert cli.browse_programs is original_browse_programs


def test_interactive_mode_without_gui_uses_cli_fallback(tmp_path: Path) -> None:
    """GUI を import できなかった環境では、対話モードは CLI のフォールバックで動く。"""
    with (
        patch.object(cli, "browse_programs", None),
        patch.object(cli, "fetch_program_list", return_value=[PROGRAM]),
        patch.object(cli, "_interactive_cli_fallback", return_value=0) as fallback_mock,
    ):
        assert cli.interactive_mode(tmp_path) == 0

    fallback_mock.assert_called_once()


# ── -n の検証 ───────────────────────────────────


@pytest.mark.parametrize("value", ["0", "-1", "abc"])
def test_max_items_rejects_non_positive(value: str, capsys: pytest.CaptureFixture[str]) -> None:
    """-n に 0 以下や整数でない値を渡すとエラーで終了する。"""
    parser = cli.create_parser()
    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(["https://example.com", "-n", value])

    assert exc_info.value.code == 2
    assert "1 以上の整数" in capsys.readouterr().err


def test_max_items_accepts_positive() -> None:
    """-n に 1 以上を渡すとそのまま使う。"""
    args = cli.create_parser().parse_args(["https://example.com", "-n", "3"])
    assert args.max_items == 3


# ── 対話モードの終了コード ──────────────────────────


def test_download_selected_episodes_counts_failures(tmp_path: Path) -> None:
    """完了件数と失敗件数を返す。保存済みでスキップした回はどちらにも数えない。"""
    episodes = [_episode("ok"), _episode("ng"), _episode("skip")]

    def is_downloaded(_output_dir, _program, episode, *, audio_only):
        return episode.id == "skip"

    with (
        patch.object(cli, "is_episode_downloaded", side_effect=is_downloaded),
        patch.object(cli, "download_episode", side_effect=lambda url, *_a, **_k: url.endswith("ok")),
        patch.object(cli, "sync_episode_download_history", return_value=tmp_path / "ok.mp3"),
    ):
        assert cli._download_selected_episodes(PROGRAM, episodes, tmp_path, audio_only=True) == (1, 1)


@pytest.mark.parametrize(("failed", "expected_code"), [(0, 0), (2, 1)])
def test_interactive_mode_returns_exit_code(tmp_path: Path, failed: int, expected_code: int) -> None:
    """GUI で選んだ回のダウンロードに失敗があれば、終了コード 1 を返す。"""
    with (
        patch.object(cli, "browse_programs", return_value=(PROGRAM, [_episode("e1")])),
        patch.object(cli, "_download_selected_episodes", return_value=(1, failed)),
    ):
        assert cli.interactive_mode(tmp_path) == expected_code


@pytest.mark.parametrize(("failed", "expected_code"), [(0, 0), (1, 1)])
def test_interactive_cli_fallback_returns_exit_code(tmp_path: Path, failed: int, expected_code: int) -> None:
    """CLI のフォールバックでも、失敗があれば終了コード 1 を返す。"""
    with (
        patch.object(cli, "select_program", return_value=PROGRAM),
        patch.object(cli, "get_episode_list", return_value=([_episode("e1")], "network")),
        patch.object(cli, "select_episodes", return_value=[_episode("e1")]),
        patch.object(cli, "_download_selected_episodes", return_value=(0, failed)),
    ):
        assert cli._interactive_cli_fallback([PROGRAM], tmp_path, audio_only=True) == expected_code


def test_run_cli_returns_interactive_exit_code(tmp_path: Path) -> None:
    """run_cli は対話モードの終了コードをそのまま返す。"""
    args = cli.create_parser().parse_args(["-o", str(tmp_path)])
    with patch.object(cli, "interactive_mode", return_value=1):
        assert cli.run_cli(args) == 1


# ── main を通した終了コード ─────────────────────────

VALID_URL = "https://www.nhk.or.jp/radio/ondemand/detail.html?p=S_01"


@pytest.mark.parametrize(("returncode", "expected_code"), [(0, 0), (3, 3)])
def test_main_exits_with_yt_dlp_code_in_url_mode(tmp_path: Path, returncode: int, expected_code: int) -> None:
    """URL モードでは、yt-dlp の終了コードがそのままプロセスの終了コードになる。"""
    completed: subprocess.CompletedProcess[bytes] = subprocess.CompletedProcess(args=[], returncode=returncode)
    with (
        patch.object(sys, "argv", ["nhk_radio_dl.py", VALID_URL, "-o", str(tmp_path)]),
        patch.object(cli, "resolve_program_from_url", return_value=PROGRAM),
        patch.object(cli.subprocess, "run", return_value=completed),
        pytest.raises(SystemExit) as exc_info,
    ):
        cli.main()
    assert exc_info.value.code == expected_code


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("yt-dlp", 1), FileNotFoundError("yt-dlp")])
def test_main_exits_with_1_when_yt_dlp_cannot_finish(tmp_path: Path, error: Exception) -> None:
    """yt-dlp がタイムアウトしたり見つからなかったりしたら、終了コード 1 で終わる。"""
    with (
        patch.object(sys, "argv", ["nhk_radio_dl.py", VALID_URL, "-o", str(tmp_path)]),
        patch.object(cli, "resolve_program_from_url", return_value=PROGRAM),
        patch.object(cli.subprocess, "run", side_effect=error),
        pytest.raises(SystemExit) as exc_info,
    ):
        cli.main()
    assert exc_info.value.code == 1


def test_main_exits_with_1_for_invalid_url(tmp_path: Path) -> None:
    """NHK のものでない URL を渡すと、終了コード 1 で終わる。"""
    with (
        patch.object(sys, "argv", ["nhk_radio_dl.py", "https://example.com/?p=S_01", "-o", str(tmp_path)]),
        pytest.raises(SystemExit) as exc_info,
    ):
        cli.main()
    assert exc_info.value.code == 1


@pytest.mark.parametrize(
    ("programs", "episode_error"),
    [([], None), ([PROGRAM], RuntimeError("network"))],
    ids=["no_programs", "episode_error"],
)
def test_main_exits_with_1_when_cli_fallback_cannot_fetch(
    tmp_path: Path, programs: list[Program], episode_error: Exception | None
) -> None:
    """GUI を起動できず、番組一覧やエピソード一覧を取れなければ、終了コード 1 で終わる。"""
    with (
        patch.object(sys, "argv", ["nhk_radio_dl.py", "-o", str(tmp_path)]),
        patch.object(cli, "browse_programs", side_effect=RuntimeError("GUI なし")),
        patch.object(cli, "fetch_program_list", return_value=programs),
        patch.object(cli, "select_program", return_value=PROGRAM),
        patch.object(cli, "get_episode_list", side_effect=episode_error),
        pytest.raises(SystemExit) as exc_info,
    ):
        cli.main()
    assert exc_info.value.code == 1


# ── 番号入力の解析と集計の文言 ───────────────────────


@pytest.mark.parametrize(("raw", "expected"), [("1", [0]), ("3,1", [2, 0]), (" 2 , 3 ", [1, 2]), ("2,2", [1, 1])])
def test_parse_episode_selection(raw: str, expected: list[int]) -> None:
    """カンマ区切りの番号を、入力の順に 0 始まりの位置へ変える。"""
    assert cli._parse_episode_selection(raw, 3) == expected


@pytest.mark.parametrize(
    ("raw", "message"),
    [("4", "4 は範囲外です (1〜3)。"), ("1,0", "0 は範囲外です (1〜3)。"), ("4,x", "4 は範囲外です (1〜3)。")],
)
def test_parse_episode_selection_rejects_out_of_range(raw: str, message: str) -> None:
    """範囲外の番号があれば、最初の 1 つを示す IndexError にする。"""
    with pytest.raises(IndexError) as exc_info:
        cli._parse_episode_selection(raw, 3)
    assert str(exc_info.value) == message


@pytest.mark.parametrize("raw", ["", "x", "1,x", "1,,2"])
def test_parse_episode_selection_rejects_non_numbers(raw: str) -> None:
    """数字でない部分があれば ValueError にする。"""
    with pytest.raises(ValueError):
        cli._parse_episode_selection(raw, 3)


def test_format_summary() -> None:
    """失敗があるときだけ失敗の件数を続ける。"""
    assert cli._format_summary(2, 0) == "完了: 2 件"
    assert cli._format_summary(1, 3) == "完了: 1 件 / 失敗: 3 件"
