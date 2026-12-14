import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from nhk_radio.gui.browser import EpisodeGuiBrowser
from nhk_radio.gui.episode_view import SAVED_CELL_TEXT
from nhk_radio.gui.ui_settings import UiSettingsModel
from tests.gui.helpers import create_tk_root, destroy_tk_root, wait_until


class GuiConsistencyTest(unittest.TestCase):
    """GUIクラスとそのMixin間の属性・メソッドの整合性を検証するテスト。"""

    def setUp(self):
        # 1) 本物の root window を作る (表示はしない)。Tk が無ければ飛ばす
        self.root = create_tk_root()
        self.addCleanup(destroy_tk_root, self.root)

        # 2) 依存マネージャーをモックし、必要な属性値を設定
        self.tm_mock = MagicMock()
        self.tm_mock.ui_settings = UiSettingsModel(theme="light", font_size=11)
        self.tm_mock.settings = {"program_search_history": []}
        # 実行時に期待される全パレットキー
        self.tm_mock.palette = {
            "bg": "white", "text": "black", "row_odd": "gray",
            "accent": "blue", "accent_soft": "lightblue", "accent_dark": "darkblue",
            "primary": "blue", "border": "gray", "border_strong": "darkgray",
            "surface": "white", "surface_alt": "gray", "text_sub": "gray",
            "selected_bg": "blue", "selected_fg": "white", "on_accent": "white",
            "dl_even": "green", "dl_odd": "green", "input_bg": "white", "head_bg": "gray"
        }

        self.patchers = [
            patch("nhk_radio.gui.browser.tk.Tk", return_value=self.root),
            patch("nhk_radio.gui.styling.ThemeManager", return_value=self.tm_mock),
            # 起動時の後片付けスレッドが出力先を走査しないよう止める
            patch("nhk_radio.gui.browser.EpisodeGuiBrowser._start_residual_backup_cleanup"),
            patch("nhk_radio.gui.toolkit.ttk.Style"),
        ]
        for p in self.patchers:
            p.start()
            self.addCleanup(p.stop)

        # 3) EpisodeGuiBrowser を作成 (初期化時のクラッシュはここで setUp の失敗になる)
        output_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(output_tmp.cleanup)
        self.browser = EpisodeGuiBrowser([], Path(output_tmp.name))

    def test_component_references_match_browser_state(self):
        browser = self.browser
        self.assertIs(browser.program_view.tree, browser.program_tree)
        self.assertIs(browser.episode_view.tree, browser.episode_tree)
        self.assertIs(browser.settings_view.settings_screen, browser.shell.settings_view.settings_screen)

    def test_shell_layout_and_screen_switching(self):
        browser = self.browser
        self.root.deiconify()
        for size in ("1360x840", "1040x680"):
            with self.subTest(size=size):
                self.root.geometry(size)
                self.root.update_idletasks()
                self.assertGreater(browser.program_view.frame.winfo_width(), 0)
                self.assertGreater(browser.episode_view.frame.winfo_width(), 0)
                self.assertGreater(browser.activity_view.frame.winfo_height(), 0)
        # 表示設定はダイアログで開き、番組ブラウザ画面は表示されたまま (L3)
        browser._show_screen("settings")
        self.assertEqual(browser.shell.settings_dialog.state(), "normal")
        self.assertTrue(browser.shell.browser_screen.grid_info())
        browser._show_screen("browser")
        self.assertEqual(browser.shell.settings_dialog.state(), "withdrawn")
        self.assertTrue(browser.shell.browser_screen.grid_info())
        browser.ui_settings.set_theme("dark")
        browser.ui_settings.set_font_size(18)
        browser._apply_current_theme()
        self.assertEqual(browser.settings_view.theme_var.get(), "dark")
        self.assertEqual(browser.settings_view.font_size_var.get(), 18)

    def test_set_loading_and_save_ui_settings(self):
        """過去にエラーが発生した _set_loading と _save_ui_settings_from_screen が、状態と表示を更新する。"""
        b = self.browser
        # 1. 取得中の表示と、取得後の表示
        b._set_loading(True)
        self.assertTrue(b.loading)
        self.assertEqual(b.fetch_button_var.get(), "取得中...")
        b._set_loading(False)
        self.assertFalse(b.loading)
        self.assertEqual(b.fetch_button_var.get(), "一覧を取得")
        # 2. 設定の保存は ThemeManager に検索履歴を渡す
        b._save_ui_settings_from_screen()
        self.tm_mock.save_settings.assert_called_once_with(b.program_search_history)
        self.assertEqual(b.status_var.get(), "表示設定を保存しました。")

    def test_method_argument_arity(self):
        """
        ast 解析を使用して、self.method() 呼び出しの引数の数（Arity）が
        定義と一致しているかチェックする。
        """
        import ast
        import inspect

        # 1) 実装されているメソッドの引数情報を収集
        signatures = {}
        for name in dir(self.browser):
            attr = getattr(self.browser, name)
            if callable(attr) and not name.startswith("__"):
                try:
                    signatures[name] = inspect.signature(attr)
                except (ValueError, TypeError):
                    continue

        # 2) 検査するのは EpisodeGuiBrowser と、その mixin を定義したファイル。
        #    ファイルを名前で並べると、分割や改名で検査対象が消えても気付けないため、MRO からたどる
        paths = sorted(
            {Path(inspect.getfile(cls)) for cls in type(self.browser).__mro__ if cls.__module__.startswith("nhk_radio.gui")}
        )
        self.assertIn("browser.py", [path.name for path in paths])

        errors = []
        checked_calls = 0
        for path in paths:
            filename = path.name
            tree = ast.parse(path.read_text(encoding="utf-8"))

            for node in ast.walk(tree):
                # self.method(...) 呼び出し
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "self"
                ):
                    method_name = node.func.attr

                    if method_name in signatures:
                        sig = signatures[method_name]
                        params = list(sig.parameters.values())

                        # スター付き引数 (*args, **kwargs) がある呼び出しは静的判定が難しいため除外
                        if any(isinstance(a, ast.Starred) for a in node.args):
                            continue

                        # 呼び出し側の引数カウント
                        checked_calls += 1
                        call_arg_count = len(node.args) + len(node.keywords)

                        # 定義側の期待範囲
                        min_args = sum(
                            1 for p in params if p.default is p.empty and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
                        )
                        has_varargs = any(p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) for p in params)
                        max_args = len(params) if not has_varargs else float("inf")

                        if call_arg_count < min_args or (call_arg_count > max_args and not has_varargs):
                            errors.append(
                                f"{filename}:{node.lineno} - {method_name} expected {min_args}-{max_args} args, but got {call_arg_count}"
                            )

        self.assertGreater(checked_calls, 0, "self.method() の呼び出しを 1 つも検査していない")
        if errors:
            self.fail("Method arity mismatch found:\n" + "\n".join(errors))

    def test_keep_video_gui_consistency(self):
        """--keep-video (audio_only=False) で起動した際、保存済み判定が一貫して audio_only=False で動くことを検証 (2-1)。"""
        import tempfile

        from nhk_radio.types import Episode, Program

        program = Program(title="動画番組", display_title="動画番組", display_date="2024-04-15", site_id="S", corner_id="C", url="U")
        episode = Episode(id="ep1", title="第1回", display_title="第1回", date="2024-04-15", display_date="2024-04-15", broadcast_time="", duration_str="10:00", url="")

        with tempfile.TemporaryDirectory() as td:
            output_dir = Path(td)
            p_dir = output_dir / "S_C"
            p_dir.mkdir()
            # .mp4 ファイルを配置
            mp4_file = p_dir / "2024-04-15_動画番組_第1回.mp4"
            mp4_file.write_text("mp4-data", encoding="utf-8")

            # audio_only=False で起動
            browser = EpisodeGuiBrowser([program], output_dir, audio_only=False, root=self.root)
            browser.displayed_program = program
            browser.displayed_episodes = [episode]
            browser._render_episode_rows(program, [episode])
            self.assertEqual(len(browser.episode_view.episodes_by_item), 1)
            iid = list(browser.episode_view.episodes_by_item.keys())[0]

            # 1) _refresh_downloaded_column を呼び出し、バックグラウンドの判定結果が届くまで待つ (G13)
            browser._refresh_downloaded_column()
            self._wait_saved_keys(browser)
            # episode_tree.item の値に「保存済」が含まれること
            values = browser.episode_tree.item(iid, "values")
            self.assertTrue(values and SAVED_CELL_TEXT in values[0])

            # 2) _refresh_saved_only_button_state で saved_only_check が有効になること
            browser.episode_view.saved_only_check = MagicMock()
            browser._refresh_saved_only_button_state()
            browser.episode_view.saved_only_check.state.assert_called_with(["!disabled"])

            # 3) _sorted_episodes で saved_only=True の時に .mp4 ファイルを持つエピソードが残ること
            browser.episode_saved_only_var.set(True)
            res = browser._sorted_episodes([episode])
            self.assertEqual(len(res), 1)

            # 4) _update_program_overview で (保存済み 1) と表示されること
            browser._update_program_overview(program, [episode])
            self.assertIn("保存済み 1", browser.selected_program_stats_var.get())

            # 5) operations: find_episode_downloaded_path が .mp4 を取得して再生できること
            with patch("subprocess.Popen"):
                browser._play_episode_file(iid)
                self.assertIn("再生中: 2024-04-15_動画番組_第1回.mp4", browser.status_var.get())

            # 6) operations: パスコピー
            browser.root.clipboard_clear = MagicMock()
            browser.root.clipboard_append = MagicMock()
            browser._copy_episode_path(iid)
            browser.root.clipboard_append.assert_called_with(str(mp4_file))

            # 7) operations: ファイル名コピー
            browser._copy_episode_filename(iid)
            browser.root.clipboard_append.assert_called_with(mp4_file.name)

            # 8) downloads_mixin: 上書き確認で既存 .mp4 が検知されること
            browser.episode_tree.selection = MagicMock(return_value=[iid])
            with patch("tkinter.messagebox.askyesno", return_value=False) as mock_ask:
                res = browser._start_download_selected()
                self.assertEqual(res, "break")
                mock_ask.assert_called_once()
                self.assertIn("既に保存済みです", mock_ask.call_args[0][1])

    def test_clear_episode_search_cancels_timer(self):
        """検索欄クリア時に trace でスケジュールされたタイマーをキャンセルし、二重描画を防ぐこと (2-3)"""
        from nhk_radio.types import Program

        program = Program(title="P", display_title="P", display_date="D", site_id="S", corner_id="C", url="U")
        browser = EpisodeGuiBrowser([program], Path("/dummy"), audio_only=True, root=self.root)
        browser.displayed_program = program
        browser.displayed_episodes = []
        browser.episode_search_var.set("keyword")

        filter_calls = 0

        def fake_apply():
            nonlocal filter_calls
            filter_calls += 1

        browser._apply_episode_filter = fake_apply  # type: ignore[method-assign]
        browser._clear_episode_search()

        # 即座に 1 回呼ばれること
        self.assertEqual(filter_calls, 1)
        # タイマーは None になっていること
        self.assertIsNone(getattr(browser, "_episode_search_timer", None))

    def _wait_saved_keys(self, browser) -> None:
        """保存状態の判定結果がキューに届くまで待ち、UI に反映する。"""
        wait_until(lambda: not browser.saved_episodes.queue.empty())
        browser.saved_episodes.poll()

    def test_async_download_check_queue_and_poll(self):
        """保存状態はワーカースレッドで判定してキューで渡し、UI スレッドがポーリングで反映すること (G3, G13)"""
        from nhk_radio.types import Episode, Program

        program = Program(title="P", display_title="P", display_date="D", site_id="S", corner_id="C", url="U")
        ep = Episode(id="1", title="E1", display_title="E1", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        browser = EpisodeGuiBrowser([program], Path("/dummy"), audio_only=True, root=self.root)
        browser.displayed_program = program
        browser.displayed_episodes = [ep]
        browser._render_episode_rows(program, [ep])

        # ワーカーを直接動かし、キューに結果を入れる
        browser.saved_episodes.generation = 1
        with patch("nhk_radio.gui.listing.episodes.get_downloaded_episode_keys", return_value={"1"}):
            browser.saved_episodes._work(program, [ep], 1)

        # キューからポーリングで反映
        browser.saved_episodes.poll()
        self.assertEqual(browser.saved_episodes.keys, {"1"})
        self.assertEqual(browser.saved_episodes.program_key, browser._program_key(program))

    def test_poll_saved_keys_ignores_stale_generation(self):
        """古い判定の結果は反映せず、最新の結果を待ち続ける (G13)"""
        from nhk_radio.types import Episode, Program

        program = Program(title="P", display_title="P", display_date="D", site_id="S", corner_id="C", url="U")
        ep = Episode(id="1", title="E1", display_title="E1", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        browser = EpisodeGuiBrowser([program], Path("/dummy"), audio_only=True, root=self.root)
        browser.displayed_program = program
        browser.displayed_episodes = [ep]
        browser.saved_episodes.generation = 2
        browser.saved_episodes.queue.put((program, 1, {"1"}))

        browser.saved_episodes.poll()

        # 古い結果は捨て、最新の結果を待つポーリングを続ける
        self.assertEqual(browser.saved_episodes.keys, set())
        self.assertIsNotNone(browser.saved_episodes.poll_id)

    def test_saved_keys_worker_reports_failure_as_none(self):
        """判定に失敗したら警告を出し、None を渡して反映しない (G13)"""
        from nhk_radio.types import Episode, Program

        program = Program(title="P", display_title="P", display_date="D", site_id="S", corner_id="C", url="U")
        ep = Episode(id="1", title="E1", display_title="E1", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        browser = EpisodeGuiBrowser([program], Path("/dummy"), audio_only=True, root=self.root)
        browser.displayed_program = program
        browser.saved_episodes.generation = 1
        with patch("nhk_radio.gui.listing.episodes.get_downloaded_episode_keys", side_effect=OSError("nas down")):
            browser.saved_episodes._work(program, [ep], 1)
        browser.saved_episodes.poll()

        self.assertEqual(browser.saved_episodes.keys, set())
        self.assertIsNone(browser.saved_episodes.program_key)

if __name__ == "__main__":
    unittest.main()
