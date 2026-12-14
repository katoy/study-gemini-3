"""gui/download_manager.py (ダウンロードの実行、取り消し、退避ファイル) のテスト。"""

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import pytest

from nhk_radio import downloads
from nhk_radio.gui.download_manager import DownloadManager
from nhk_radio.types import Episode, Program
from tests.factories import DOWNLOAD_EPISODE, DOWNLOAD_PROGRAM, make_symlinked_output_dir

PROGRAM = Program(site_id="S1", corner_id="01", title="Prog", display_title="Prog", display_date="----", url="U")
EPISODE = Episode(
    id="E1", title="Ep", display_title="Ep", date="20240415", display_date="2024-04-15",
    broadcast_time="", duration_str="", url="https://example.com/e1",
)


def _run_worker(tmp_path: Path, *, cancelled: bool) -> tuple[MagicMock, list[str]]:
    """yt-dlp が失敗した (または中断された) ときのワーカーを動かし、片付けの呼び出しと結果の種類を返す。"""
    events: list[str] = []
    manager = DownloadManager(tmp_path, True, lambda kind, *_args: events.append(kind))
    cancel_event = threading.Event()
    if cancelled:
        cancel_event.set()
    with (
        patch("nhk_radio.gui.download_manager.download_episode_command", return_value=["yt-dlp"]),
        patch("nhk_radio.gui.download_manager.program_output_dir", return_value=tmp_path),
        patch("nhk_radio.gui.download_manager.run_yt_dlp_subprocess", return_value=False),
        patch("nhk_radio.gui.download_manager.cleanup_partial_episode_files") as cleanup_mock,
    ):
        manager._download_worker(PROGRAM, EPISODE, "E1", cancel_event)
    return cleanup_mock, events


@pytest.mark.parametrize(("cancelled", "expected_event"), [(True, "cancelled_one"), (False, "failed_one")])
def test_download_worker_cleans_partial_files(tmp_path: Path, cancelled: bool, expected_event: str) -> None:
    """キャンセルしても失敗しても、一時ファイル (.part など) を片付ける。

    GUI は --force-overwrites で yt-dlp を動かし、これは --no-continue を含む。
    残した .part から再開されることは無いため、キャンセル時も残さない。
    """
    cleanup_mock, events = _run_worker(tmp_path, cancelled=cancelled)

    cleanup_mock.assert_called_once_with(tmp_path, PROGRAM, EPISODE)
    assert expected_event in events


def test_download_manager_has_no_unused_counters() -> None:
    """読まれていない started_count / finished_count を持たない。"""
    manager = DownloadManager(output_dir=Path("/tmp"), audio_only=True, on_result=MagicMock())

    assert not hasattr(manager, "started_count")
    assert not hasattr(manager, "finished_count")


class DownloadManagerTest(unittest.TestCase):
    def setUp(self):
        self.program = Program(site_id="S1", corner_id="01", title="Prog", display_title="Prog", display_date="----", url="U")
        self.episode = Episode(
            id="E1",
            title="Ep",
            display_title="Ep",
            date="2024",
            display_date="2024",
            broadcast_time="",
            duration_str="",
            url="http://example.com",
        )

    def test_terminal_event_is_emitted_before_manager_becomes_inactive(self):
        observed_active_states = []

        with TemporaryDirectory() as tmp_dir:
            manager: DownloadManager | None = None

            def on_result(kind, key, program, episode, data):
                if kind == "done_one":
                    observed_active_states.append(manager.is_active())

            manager = DownloadManager(Path(tmp_dir), True, on_result)
            process = MagicMock()
            process.stdout = []
            process.wait.return_value = 0

            with (
                patch("nhk_radio.gui.download_manager.download_episode_command", return_value=["yt-dlp"]),
                patch("nhk_radio.gui.download_manager.subprocess.Popen", return_value=process),
                patch("nhk_radio.gui.download_manager.program_output_dir", return_value=Path(tmp_dir)),
                patch("nhk_radio.gui.download_manager.sync_episode_download_history", return_value=Path(tmp_dir) / "done.mp3"),
            ):
                manager._download_worker(self.program, self.episode, "E1", threading.Event())

        self.assertEqual(observed_active_states, [True])
        self.assertFalse(manager.is_active())

    def test_cancelled_worker_terminates_even_before_output(self):
        events = []

        with TemporaryDirectory() as tmp_dir:
            manager = DownloadManager(
                Path(tmp_dir),
                True,
                lambda kind, key, program, episode, data: events.append(kind),
            )
            cancel_event = threading.Event()
            cancel_event.set()

            def mock_run_yt_dlp(cmd, on_progress=None, cancel_event=None):
                # キャンセルイベントが set されているので False を返す
                return False

            with (
                patch("nhk_radio.gui.download_manager.download_episode_command", return_value=["yt-dlp"]),
                patch("nhk_radio.gui.download_manager.program_output_dir", return_value=Path(tmp_dir)),
                patch("nhk_radio.gui.download_manager.run_yt_dlp_subprocess", side_effect=mock_run_yt_dlp),
            ):
                manager._download_worker(self.program, self.episode, "E1", cancel_event)

        self.assertIn("cancelled_one", events)


# スレッド間の同期で待つ上限 (秒)。通常はすぐに通り、異常時だけテストを失敗させる
_THREAD_SYNC_TIMEOUT_SECONDS = 5.0
# テスト中の退避ファイルのハートビート間隔 (秒)
_HEARTBEAT_INTERVAL_SECONDS = 0.01


class DownloadWorkerTest(unittest.TestCase):
    """ダウンロードの作業スレッドが、退避ファイルと失敗の理由をどう扱うか。"""

    def test_download_worker_backup_and_restore_on_failure(self):
        import tempfile
        import threading

        from nhk_radio.gui.download_manager import DownloadManager
        from nhk_radio.types import Episode
        program = Program(title="番組", display_title="番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="1", title="第1回", display_title="第1回", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            p_dir = out / "S_C"
            p_dir.mkdir(parents=True)
            original_file = p_dir / "20240401_番組_第1回.mp3"
            original_file.write_text("original content")

            dm = DownloadManager(out, True, MagicMock())
            cancel_ev = threading.Event()

            # DL が失敗するようにモック
            with patch("nhk_radio.gui.download_manager.run_yt_dlp_subprocess", return_value=False):
                dm._download_worker(program, episode, "ep_key", cancel_ev)

            # 元ファイルが復元されていること (G4)
            self.assertTrue(original_file.exists())
            self.assertEqual(original_file.read_text(), "original content")
            self.assertFalse((p_dir / "20240401_番組_第1回.mp3.bak").exists())

    def test_download_worker_passes_failure_reason(self):
        """ワーカーは failed_one の data に失敗理由を載せる (F4)。"""
        import tempfile
        import threading

        from nhk_radio.gui.download_manager import DownloadManager
        from nhk_radio.types import Episode
        program = Program(title="番組", display_title="番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="1", title="第1回", display_title="第1回", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")

        def _fail(*_args, on_error=None, **_kwargs):
            on_error("HTTP Error 403")
            return False

        with tempfile.TemporaryDirectory() as tmp:
            on_result = MagicMock()
            dm = DownloadManager(Path(tmp), True, on_result)
            with patch("nhk_radio.gui.download_manager.run_yt_dlp_subprocess", side_effect=_fail):
                dm._download_worker(program, episode, "ep_key", threading.Event())
            self.assertEqual(on_result.call_args.args[0], "failed_one")
            self.assertEqual(on_result.call_args.args[4], "HTTP Error 403")

            on_result.reset_mock()
            with patch("nhk_radio.gui.download_manager.run_yt_dlp_subprocess", side_effect=RuntimeError("boom")):
                dm._download_worker(program, episode, "ep_key", threading.Event())
            self.assertEqual(on_result.call_args.args[4], "boom")

            on_result.reset_mock()
            with patch("nhk_radio.gui.download_manager.run_yt_dlp_subprocess", return_value=False):
                dm._download_worker(program, episode, "ep_key", threading.Event())
            self.assertIsNone(on_result.call_args.args[4])

    def test_download_manager_active_program_dirs(self):
        from nhk_radio.gui.download_manager import DownloadManager
        from nhk_radio.types import Episode
        program = Program(title="番組", display_title="番組", display_date="D", site_id="S", corner_id="C", url="U")
        ep = Episode(id="ep1", title="回1", display_title="回1", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        dm = DownloadManager(Path("/tmp/test_out"), True, MagicMock())
        self.assertEqual(dm.get_active_program_dirs(), set())
        with patch("threading.Thread"):
            dm.start_download(program, ep)
            self.assertEqual(len(dm.get_active_program_dirs()), 1)
            self.assertIn(Path("/tmp/test_out/S_C"), dm.get_active_program_dirs())

    def test_download_worker_backup_mtime_is_refreshed(self):
        import os
        import threading
        import time

        from nhk_radio.gui.download_manager import DownloadManager
        from nhk_radio.types import Episode
        program = Program(title="番組", display_title="番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="1", title="第1回", display_title="第1回", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            p_dir = out / "S_C"
            p_dir.mkdir(parents=True)
            original_file = p_dir / "20240401_番組_第1回.mp3"
            original_file.write_text("original content")
            # 元ファイルの mtime を過去にしておく
            os.utime(original_file, (1_000_000_000, 1_000_000_000))
            backup_file = p_dir / ("20240401_番組_第1回.mp3" + downloads.BACKUP_SUFFIX)
            observed: dict[str, float] = {}

            def fake_run(*_args, **_kwargs):
                # DL 実行中に、退避ファイルの mtime が現在時刻に更新されていること (followup-3 2-2)
                observed["age"] = time.time() - backup_file.stat().st_mtime
                # 別プロセスの起動時整理が走っても、直近の退避ファイルは復元されないこと
                observed["cleaned"] = downloads.cleanup_residual_backup_files(out, min_age_seconds=10.0)
                return False

            dm = DownloadManager(out, True, MagicMock())
            with patch("nhk_radio.gui.download_manager.run_yt_dlp_subprocess", side_effect=fake_run):
                dm._download_worker(program, episode, "ep_key", threading.Event())

            self.assertLess(observed["age"], 10.0)
            self.assertEqual(observed["cleaned"], 0)
            # 失敗時は元ファイルに復元されること
            self.assertEqual(original_file.read_text(), "original content")

    def test_download_worker_backup_heartbeat_during_long_download(self):
        import os
        import threading
        from types import SimpleNamespace

        from nhk_radio.gui import download_manager
        from nhk_radio.gui.download_manager import DownloadManager
        from nhk_radio.types import Episode
        program = Program(title="番組", display_title="番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="1", title="第1回", display_title="第1回", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            p_dir = out / "S_C"
            p_dir.mkdir(parents=True)
            original_file = p_dir / "20240401_番組_第1回.mp3"
            original_file.write_text("original content")
            backup_file = p_dir / ("20240401_番組_第1回.mp3" + downloads.BACKUP_SUFFIX)
            observed: dict[str, int] = {}
            worker_thread = threading.current_thread()
            heartbeat_touched = threading.Event()

            def _utime_and_notify(path, *args, **kwargs):
                # download_manager の os.utime だけを差し替え、ハートビートのスレッドからの更新を知らせる
                os.utime(path, *args, **kwargs)
                if threading.current_thread() is not worker_thread:
                    heartbeat_touched.set()

            def fake_run(*_args, **_kwargs):
                # 長時間 DL を模擬: 退避ファイルの mtime を古くした後、ハートビートで更新されること
                os.utime(backup_file, (1_000_000_000, 1_000_000_000))
                # 古くした後のハートビートによる更新を待つ (時間待ちに頼らない)
                heartbeat_touched.clear()
                self.assertTrue(heartbeat_touched.wait(_THREAD_SYNC_TIMEOUT_SECONDS))
                observed["cleaned"] = downloads.cleanup_residual_backup_files(out, min_age_seconds=1.0)
                return False

            dm = DownloadManager(out, True, MagicMock())
            with (
                patch.object(download_manager, "os", SimpleNamespace(utime=_utime_and_notify)),
                patch("nhk_radio.gui.download_manager.BACKUP_HEARTBEAT_INTERVAL_SECONDS", _HEARTBEAT_INTERVAL_SECONDS),
                patch("nhk_radio.gui.download_manager.run_yt_dlp_subprocess", side_effect=fake_run),
            ):
                dm._download_worker(program, episode, "ep_key", threading.Event())

            # DL 継続中の退避ファイルは、別プロセスの整理で復元されないこと (followup-3 2-2)
            self.assertEqual(observed["cleaned"], 0)
            self.assertEqual(original_file.read_text(), "original content")
            self.assertFalse(backup_file.exists())


# シンボリックリンクの作成に権限が要るため、Windows では飛ばす
_SKIP_ON_WINDOWS = pytest.mark.skipif(sys.platform == "win32", reason="シンボリックリンクの作成に権限が要る")


@_SKIP_ON_WINDOWS
def test_download_worker_does_not_move_file_outside_output_dir(tmp_path: Path) -> None:
    """再ダウンロード時の退避で、リンクの先 (保存先の外) のファイルを動かしたり消したりしない。"""
    output_dir, victim = make_symlinked_output_dir(tmp_path, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)
    manager = DownloadManager(output_dir, True, lambda *_args: None)
    with (
        patch("nhk_radio.gui.download_manager.download_episode_command", return_value=["yt-dlp"]),
        patch("nhk_radio.gui.download_manager.run_yt_dlp_subprocess", return_value=True),
        patch("nhk_radio.gui.download_manager.sync_episode_download_history", return_value=None),
    ):
        manager._download_worker(DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE, "ep1", threading.Event())

    assert victim.read_text(encoding="utf-8") == "important"
    assert not list(victim.parent.glob("*.nhkradio-bak"))
