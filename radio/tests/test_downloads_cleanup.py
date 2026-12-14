"""downloads/cleanup.py (途中のファイルと退避ファイルの後片付け、保存先フォルダを開く) のテスト。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nhk_radio import downloads
from nhk_radio.types import Program
from tests.factories import DOWNLOAD_EPISODE, DOWNLOAD_PROGRAM


class CleanupTest(unittest.TestCase):
    """中断したダウンロードの後片付けと、保存先フォルダを開く処理。"""

    def test_cleanup_partial_episode_files_swallows_iterdir_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
            program_dir.mkdir(parents=True, exist_ok=True)
            # 例外が発生しても呼び出し元に伝播しないことを確認
            with patch.object(Path, "iterdir", side_effect=OSError("denied")):
                # OSError が伝播しないことを確認
                downloads.cleanup_partial_episode_files(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)

    def test_cleanup_partial_episode_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
            program_dir.mkdir(parents=True, exist_ok=True)
            partial = program_dir / "20240415_番組A_第1回.mp3.part"
            ytdl = program_dir / "20240415_番組A_第1回.mp3.ytdl"
            partial.write_text("partial", encoding="utf-8")
            ytdl.write_text("partial", encoding="utf-8")

            downloads.cleanup_partial_episode_files(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)

            self.assertFalse(partial.exists())
            self.assertFalse(ytdl.exists())

    def test_open_downloaded_folder_success_macos(self):
        """open_downloaded_folder() が macOS で正常に動作することをテスト。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder_path = Path(tmp)
            with patch("sys.platform", "darwin"), patch("subprocess.run") as run_mock:
                result = downloads.open_downloaded_folder(folder_path)
                self.assertTrue(result)
                run_mock.assert_called_once_with(["open", str(folder_path)], check=True)

    def test_open_downloaded_folder_success_windows(self):
        """open_downloaded_folder() が Windows で正常に動作することをテスト。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder_path = Path(tmp)
            with patch("sys.platform", "win32"), patch("subprocess.run") as run_mock:
                result = downloads.open_downloaded_folder(folder_path)
                self.assertTrue(result)
                run_mock.assert_called_once_with(["explorer", str(folder_path)], check=True)

    def test_open_downloaded_folder_success_linux(self):
        """open_downloaded_folder() が Linux で正常に動作することをテスト。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder_path = Path(tmp)
            with patch("sys.platform", "linux"), patch("subprocess.run") as run_mock:
                result = downloads.open_downloaded_folder(folder_path)
                self.assertTrue(result)
                run_mock.assert_called_once_with(["xdg-open", str(folder_path)], check=True)

    def test_open_downloaded_folder_nonexistent(self):
        """open_downloaded_folder() が存在しないフォルダで False を返すことをテスト。"""
        nonexistent = Path("/nonexistent/path/12345")
        result = downloads.open_downloaded_folder(nonexistent)
        self.assertFalse(result)

    def test_open_downloaded_folder_command_error(self):
        """open_downloaded_folder() がコマンド失敗時に False を返すことをテスト。"""
        import subprocess
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("sys.platform", "darwin"),
            patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "open")),
        ):
            folder_path = Path(tmp)
            result = downloads.open_downloaded_folder(folder_path)
            self.assertFalse(result)

    def test_cleanup_partial_episode_files_oserror_logged(self):
        # downloads.py: 320-321 (unlink OSError path)
        from nhk_radio.types import Episode, Program
        program = Program(
            title="番組A", display_title="番組A", display_date="----",
            site_id="S", corner_id="01", url="U",
        )
        episode = Episode(
            id="ep1", title="第1回", display_title="第1回",
            date="20240415", display_date="2024-04-15",
            broadcast_time="", duration_str="", url="",
        )
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            part = d / "20240415_番組A_第1回.mp3.part"
            part.write_text("x", encoding="utf-8")
            with (
                patch("nhk_radio.downloads.filesystem.program_search_dirs", return_value=[d]),
                patch.object(Path, "unlink", side_effect=OSError("denied")),
                patch("nhk_radio.downloads.cleanup.logger") as log_mock,
            ):
                downloads.cleanup_partial_episode_files(d, program, episode)
                log_mock.warning.assert_called()

    def test_cleanup_partial_episode_files_no_pattern_match(self):
        # cleanup.py: 27-30 (no pattern match on .part/.ytdl file)
        import tempfile
        from pathlib import Path

        from nhk_radio.downloads import cleanup
        from nhk_radio.types import Episode, Program

        program = Program(title="P", display_title="P", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="E", title="ET", display_title="EDT", date="2024-01-01", display_date="D", broadcast_time="00:00", duration_str="30m", url="U")

        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            # Create a .part file that doesn't match episode pattern
            part_file = output_dir / "unrelated.part"
            part_file.touch()

            with (
                patch("nhk_radio.downloads.filesystem.program_search_dirs", return_value=[output_dir]),
                patch("nhk_radio.downloads.filesystem._clear_file_scan_cache"),
                patch("nhk_radio.downloads.filesystem._episode_output_patterns", return_value=[]),
            ):
                # Should not crash, just skip the non-matching file
                cleanup.cleanup_partial_episode_files(output_dir, program, episode)
                self.assertTrue(part_file.exists())  # File should still exist

    def test_cleanup_partial_episode_files_restores_bak_when_orig_missing(self):
        from nhk_radio.downloads import cleanup
        from nhk_radio.types import Episode
        program = Program(title="テスト番組", display_title="テスト番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="ep1", title="回1", display_title="回1", date="2024-04-15", display_date="2024-04-15", broadcast_time="", duration_str="", url="")
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            p_dir = tmp_path / "S_C"
            p_dir.mkdir()
            bak_file = p_dir / ("2024-04-15_テスト番組_回1.m4a" + cleanup.BACKUP_SUFFIX)
            orig_file = p_dir / "2024-04-15_テスト番組_回1.m4a"
            # 別のエピソードの .nhkradio-bak も配置 (2-2 指摘の検証: 巻き込まれて復元・削除されないこと)
            other_bak = p_dir / ("2024-04-16_テスト番組_回2.m4a" + cleanup.BACKUP_SUFFIX)
            bak_file.write_text("backup-content", encoding="utf-8")
            other_bak.write_text("other-backup", encoding="utf-8")

            cleanup.cleanup_partial_episode_files(tmp_path, program, episode)

            self.assertFalse(bak_file.exists())
            self.assertTrue(orig_file.exists())
            self.assertEqual(orig_file.read_text(encoding="utf-8"), "backup-content")
            # 別のエピソードのバックアップはそのまま残っていること
            self.assertTrue(other_bak.exists())

    def test_cleanup_partial_episode_files_removes_bak_when_orig_exists(self):
        from nhk_radio.downloads import cleanup
        from nhk_radio.types import Episode
        program = Program(title="テスト番組", display_title="テスト番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="ep1", title="回1", display_title="回1", date="2024-04-15", display_date="2024-04-15", broadcast_time="", duration_str="", url="")
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            p_dir = tmp_path / "S_C"
            p_dir.mkdir()
            orig_file = p_dir / "2024-04-15_テスト番組_回1.m4a"
            bak_file = p_dir / ("2024-04-15_テスト番組_回1.m4a" + cleanup.BACKUP_SUFFIX)
            other_bak = p_dir / ("2024-04-16_テスト番組_回2.m4a" + cleanup.BACKUP_SUFFIX)
            orig_file.write_text("orig-content", encoding="utf-8")
            bak_file.write_text("backup-content", encoding="utf-8")
            other_bak.write_text("other-backup", encoding="utf-8")

            cleanup.cleanup_partial_episode_files(tmp_path, program, episode)

            self.assertTrue(orig_file.exists())
            self.assertFalse(bak_file.exists())
            # 別のエピソードのバックアップはそのまま残っていること
            self.assertTrue(other_bak.exists())

    def test_cleanup_partial_episode_files_logs_backup_restore_error(self):
        """退避ファイルを元に戻せなくても、記録だけして処理を続ける。"""
        from nhk_radio.downloads import cleanup
        from nhk_radio.types import Episode
        program = Program(title="テスト番組", display_title="テスト番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="ep1", title="回1", display_title="回1", date="2024-04-15", display_date="2024-04-15", broadcast_time="", duration_str="", url="")
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            p_dir = tmp_path / "S_C"
            p_dir.mkdir()
            bak_file = p_dir / ("2024-04-15_テスト番組_回1.m4a" + cleanup.BACKUP_SUFFIX)
            bak_file.write_text("backup-content", encoding="utf-8")

            with (
                patch.object(Path, "replace", side_effect=OSError("busy")),
                patch("nhk_radio.downloads.cleanup.logger") as log_mock,
            ):
                cleanup.cleanup_partial_episode_files(tmp_path, program, episode)

            self.assertTrue(bak_file.exists())
            log_mock.debug.assert_called_once()
            self.assertIn("バックアップファイルの整理に失敗", log_mock.debug.call_args.args[0])

    def test_cleanup_residual_backup_files_skips_unreadable_program_dir(self):
        """読めない番組フォルダは飛ばし、ほかのフォルダの退避ファイルは整理する。"""
        from nhk_radio.downloads import cleanup
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            readable_dir = tmp_path / "prog1"
            unreadable_dir = tmp_path / "prog2"
            readable_dir.mkdir()
            unreadable_dir.mkdir()
            (readable_dir / ("file1.m4a" + cleanup.BACKUP_SUFFIX)).write_text("c1", encoding="utf-8")
            skipped_bak = unreadable_dir / ("file2.m4a" + cleanup.BACKUP_SUFFIX)
            skipped_bak.write_text("c2", encoding="utf-8")
            real_iterdir = Path.iterdir

            def _iterdir(path: Path):
                if path == unreadable_dir:
                    raise PermissionError("denied")
                return real_iterdir(path)

            with patch.object(Path, "iterdir", _iterdir):
                cleaned = cleanup.cleanup_residual_backup_files(tmp_path)

            self.assertEqual(cleaned, 1)
            self.assertTrue((readable_dir / "file1.m4a").exists())
            self.assertTrue(skipped_bak.exists())

    def test_cleanup_residual_backup_files(self):
        from nhk_radio.downloads import cleanup
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            p_dir1 = tmp_path / "prog1"
            p_dir2 = tmp_path / "prog2"
            p_dir1.mkdir()
            p_dir2.mkdir()

            # prog1: .nhkradio-bak のみ -> 復元される (2-1)
            bak1 = p_dir1 / "file1.m4a.nhkradio-bak"
            bak1.write_text("c1", encoding="utf-8")

            # prog1: ユーザーが作成した .bak (file2.m4a.bak) と orig -> 勝手に削除されない (2-3)
            bak2 = p_dir1 / "file2.m4a.bak"
            orig2 = p_dir1 / "file2.m4a"
            bak2.write_text("c2-bak", encoding="utf-8")
            orig2.write_text("c2-orig", encoding="utf-8")

            # prog1: 既存ファイルがある場合の .nhkradio-bak -> .nhkradio-bak が削除される
            bak1_dup = p_dir1 / "file4.m4a.nhkradio-bak"
            orig4 = p_dir1 / "file4.m4a"
            bak1_dup.write_text("c4-bak", encoding="utf-8")
            orig4.write_text("c4-orig", encoding="utf-8")

            # 2-1 検証: 一般ファイル (memo.txt.bak, memo.txt.nhkradio-bak) は変更・削除されないこと
            memo_root_bak = tmp_path / "memo.txt.bak"
            memo_root_bak.write_text("memo-bak-content", encoding="utf-8")
            memo_prog_bak = p_dir1 / "memo.txt.bak"
            memo_prog = p_dir1 / "memo.txt"
            memo_prog_bak.write_text("prog-memo-bak", encoding="utf-8")
            memo_prog.write_text("prog-memo-orig", encoding="utf-8")
            memo_prog_nhkbak = p_dir1 / "memo.txt.nhkradio-bak"
            memo_prog_nhkbak.write_text("prog-memo-nhkbak", encoding="utf-8")

            # prog2: active_program_dirs に指定 -> スキップされる (2-2)
            bak3 = p_dir2 / "file3.m4a.nhkradio-bak"
            bak3.write_text("c3", encoding="utf-8")

            cleaned = cleanup.cleanup_residual_backup_files(tmp_path, active_program_dirs={p_dir2})
            self.assertEqual(cleaned, 2)
            self.assertTrue((p_dir1 / "file1.m4a").exists())
            self.assertFalse(bak1.exists())
            self.assertTrue(orig2.exists())
            # ユーザー作成の .bak は削除されず残る (2-3)
            self.assertTrue(bak2.exists())
            self.assertTrue(orig4.exists())
            self.assertFalse(bak1_dup.exists())
            self.assertTrue(bak3.exists())

            # 一般ファイルは一切影響を受けていないこと (2-1)
            self.assertTrue(memo_root_bak.exists())
            self.assertEqual(memo_root_bak.read_text(encoding="utf-8"), "memo-bak-content")
            self.assertFalse((tmp_path / "memo.txt").exists())
            self.assertTrue(memo_prog_bak.exists())
            self.assertEqual(memo_prog_bak.read_text(encoding="utf-8"), "prog-memo-bak")
            self.assertTrue(memo_prog.exists())
            self.assertEqual(memo_prog.read_text(encoding="utf-8"), "prog-memo-orig")
            self.assertTrue(memo_prog_nhkbak.exists())
            self.assertEqual(memo_prog_nhkbak.read_text(encoding="utf-8"), "prog-memo-nhkbak")

            # min_age_seconds のテスト (2-2)
            recent_bak = p_dir1 / "recent.mp3.nhkradio-bak"
            recent_bak.write_text("recent", encoding="utf-8")
            # min_age_seconds=10.0 のとき、直近作成ファイルはスキップされる
            cleaned_recent = cleanup.cleanup_residual_backup_files(tmp_path, active_program_dirs={p_dir2}, min_age_seconds=10.0)
            self.assertEqual(cleaned_recent, 0)
            self.assertTrue(recent_bak.exists())

            # stat で OSError が発生した場合も安全にスキップ
            with patch.object(Path, "stat", side_effect=OSError("stat fail")):
                self.assertEqual(cleanup.cleanup_residual_backup_files(tmp_path, active_program_dirs={p_dir2}, min_age_seconds=10.0), 0)

            # mtime が過去（30秒前）のファイルは min_age_seconds=10.0 でも処理される (分岐カバレッジ 123->128)
            import os
            import time
            old_time = time.time() - 30.0
            os.utime(recent_bak, (old_time, old_time))
            cleaned_old = cleanup.cleanup_residual_backup_files(tmp_path, active_program_dirs={p_dir2}, min_age_seconds=10.0)
            self.assertEqual(cleaned_old, 1)
            self.assertTrue((p_dir1 / "recent.mp3").exists())
            self.assertFalse(recent_bak.exists())

            # 存在しないディレクトリの場合は 0
            self.assertEqual(cleanup.cleanup_residual_backup_files(tmp_path / "nonexistent"), 0)

            # candidate_dirs の走査で OSError が発生した場合
            with patch.object(Path, "iterdir", side_effect=OSError("disk error")):
                self.assertEqual(cleanup.cleanup_residual_backup_files(tmp_path), 0)

            # 各ディレクトリ内の走査で OSError が発生した場合はスキップされる
            with patch.object(Path, "iterdir", side_effect=OSError("dir read error")):
                self.assertEqual(cleanup.cleanup_residual_backup_files(tmp_path), 0)

            # replace / unlink 時に OSError が発生しても例外をキャッチして継続する
            bak_err = p_dir1 / "err.m4a.bak"
            bak_err.write_text("err", encoding="utf-8")
            with patch.object(Path, "replace", side_effect=OSError("replace error")):
                self.assertEqual(cleanup.cleanup_residual_backup_files(tmp_path), 0)

    def test_cleanup_partial_episode_files_restores_nhkradio_bak_and_ignores_memo_bak(self):
        from nhk_radio.downloads import cleanup
        from nhk_radio.types import Episode
        program = Program(title="テスト番組", display_title="テスト番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="ep1", title="回1", display_title="回1", date="2024-04-15", display_date="2024-04-15", broadcast_time="", duration_str="", url="")
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            p_dir = tmp_path / "S_C"
            p_dir.mkdir()
            bak_file = p_dir / "2024-04-15_テスト番組_回1.m4a.nhkradio-bak"
            bak_file.write_text("backup-content", encoding="utf-8")
            memo_bak = p_dir / "memo.txt.bak"
            memo_bak.write_text("memo-content", encoding="utf-8")

            cleanup.cleanup_partial_episode_files(tmp_path, program, episode)

            self.assertFalse(bak_file.exists())
            self.assertTrue((p_dir / "2024-04-15_テスト番組_回1.m4a").exists())
            # memo.txt.bak は一般ファイルなので一切触れられないこと (2-1)
            self.assertTrue(memo_bak.exists())
            self.assertEqual(memo_bak.read_text(encoding="utf-8"), "memo-content")
