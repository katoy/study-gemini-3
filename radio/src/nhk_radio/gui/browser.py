"""Tkinter GUI browser for NHK radio programs."""

from __future__ import annotations

import contextlib
import logging
import queue
import threading
import time
from pathlib import Path

from ..config import (
    DEFAULT_UI_FONT_SIZE_PT,
    DEFAULT_UI_THEME,
    HELP_CONTENT_VERSION,
    save_help_seen_version,
)
from ..types import Episode, Program
from .build import AppShell, UiVars
from .cell_selection import CellSelection
from .data_manager import DataManager
from .download_manager import DownloadManager
from .downloads_mixin import GuiDownloadsMixin
from .fetching import GuiFetchMixin
from .help_dialog import HelpDialog
from .keyboard import KeyRouter
from .list_queries import ALL_GENRES_LABEL
from .listing import GuiListingMixin
from .saved_keys import SavedKeysTracker
from .styling import GuiStylingMixin
from .toolkit import messagebox, tk, ttk
from .tooltip import Tooltip
from .wiring import build_key_actions, build_shell_callbacks

logger = logging.getLogger(__name__)

# 終了時に中止した DL の後始末を待つ上限秒数とポーリング間隔
_QUIT_WAIT_SECONDS = 5.0
_QUIT_POLL_INTERVAL_MS = 100
# 初回起動時にヘルプを開くまでの遅延 (ms)。メインウィンドウの描画を先に済ませる
_FIRST_HELP_DELAY_MS = 600
# 起動後に番組一覧の取得を始めるまでの遅延 (ms)
_INITIAL_FETCH_DELAY_MS = 100
# メインウィンドウの初期サイズ・デモモードでの位置・最小サイズ
_ROOT_WINDOW_SIZE = "1360x840"
_ROOT_WINDOW_DEMO_POSITION = "+0+0"
_ROOT_WINDOW_MIN_SIZE = (1040, 680)


class EpisodeGuiBrowser(
    GuiStylingMixin, GuiListingMixin, GuiFetchMixin, GuiDownloadsMixin
):
    key_router: KeyRouter

    def __init__(
        self,
        programs: list[Program] | None,
        output_dir: Path,
        *,
        audio_only: bool = True,
        genre: str | None = None,
        root: tk.Tk | None = None,
    ):
        if tk is None or ttk is None:
            raise RuntimeError("tkinter が利用できません")

        # 放送日時が読める番組だけを保持する
        from .list_queries import filter_programs

        raw_programs = programs or []
        self.programs = filter_programs(
            raw_programs, search_text="", genre_label="", favorite_keys=()
        )
        self.output_dir = output_dir
        self.audio_only = audio_only
        self.genre = genre

        self._initialize_runtime_state(self.programs)
        if root is not None:
            self.root = root
        else:
            self._initialize_root_window()
        # ThemeManager の初期化 (Mixin経由)
        self._initialize_theme()
        # ヘルプの Esc もメインウィンドウと同じ順で処理する。KeyRouter はウィジェットを作った後にできる
        self.help_dialog = HelpDialog(
            self.root,
            self.theme_manager,
            lambda: self.programs,
            lambda event: self.key_router.handle_escape(event),
        )
        self.tooltip = Tooltip(self.root, self.theme_manager)
        self.saved_episodes = SavedKeysTracker(
            self._find_saved_keys,
            self.root.after,
            lambda: self.displayed_program,
            self._on_saved_keys_ready,
        )

        self._initialize_ui_state(self.programs)
        self.cell_selection = CellSelection(
            self.root, self.status_var, self._tree_label
        )

        self._build_widgets()
        self._populate_programs()

        seen_ver = int(self.theme_manager.settings.get("help_seen_version", 0))
        if seen_ver < HELP_CONTENT_VERSION:
            save_help_seen_version(HELP_CONTENT_VERSION)
            self.root.after(_FIRST_HELP_DELAY_MS, self.help_dialog.show)

        if programs is None:
            # 起動後に非同期取得を開始
            self.root.after(
                _INITIAL_FETCH_DELAY_MS, lambda: self._start_fetch_programs(genre)
            )

    def _build_widgets(self) -> None:
        self.shell = AppShell(
            self.root,
            build_shell_callbacks(self),
            self._palette,
            UiVars(
                status=self.status_var,
                settings_button=self.settings_button_var,
                program_search=self.program_search_var,
                program_genre=self.program_genre_filter_var,
                program_summary=self.program_list_summary_var,
                program_title=self.selected_program_title_var,
                program_meta=self.selected_program_meta_var,
                program_stats=self.selected_program_stats_var,
                fetch_button=self.fetch_button_var,
                episode_message=self.episode_message_var,
                episode_search=self.episode_search_var,
                episode_saved_only=self.episode_saved_only_var,
                episode_filter_summary=self.episode_filter_summary_var,
                episode_selection_summary=self.episode_selection_summary_var,
                progress=self.progress_text_var,
                theme=self.theme_var,
                font_size=self.font_size_var,
                font_size_display=self.font_size_display_var,
                settings_save_button=self.settings_save_button_var,
                settings_summary=self.settings_summary_var,
                favorite_button=self.favorite_button_var,
            ),
            self.program_search_history,
            self._program_genre_filter_values,
            self.cell_selection,
        )
        shell = self.shell
        self.program_view = shell.program_view
        self.episode_view = shell.episode_view
        self.activity_view = shell.activity_view
        self.settings_view = shell.settings_view

        self.key_router = KeyRouter(
            self.root,
            build_key_actions(self),
            self.help_dialog,
            self.tooltip,
            self.program_view,
            self.episode_view,
            self.cell_selection,
        )
        self.key_router.install()

        self._update_program_tree_headings()
        self._update_episode_tree_headings()
        self.episode_view.download_button.state(["disabled"])
        self._refresh_treeview_theme()
        self._update_settings_ui()
        self._show_screen("browser", announce=False)

    @property
    def program_tree(self) -> ttk.Treeview:
        """番組一覧の Treeview (program_view が持つもの)。"""
        return self.program_view.tree

    @property
    def episode_tree(self) -> ttk.Treeview:
        """エピソード一覧の Treeview (episode_view が持つもの)。"""
        return self.episode_view.tree

    def _initialize_runtime_state(self, programs: list[Program]) -> None:
        self.result: tuple[Program, list[Episode]] | tuple[None, None] = (None, None)
        self.loading = False
        self._search_timer = None
        self._episode_search_timer = None

        self.current_screen = "browser"
        self.program_search_history: list[str] = []
        self.favorite_programs: list[str] = []

        # データ管理 (Composition)
        self.data_manager = DataManager(
            on_program_result=self._on_data_manager_programs,
            on_episode_result=self._on_data_manager_episodes,
        )

        # UI同期用キュー
        self.fetch_result_queue: queue.Queue | None = queue.Queue()
        self.program_fetch_queue: queue.Queue = queue.Queue()
        self.download_result_queue: queue.Queue = queue.Queue()

        # ダウンロード管理 (Composition)
        self.download_manager = DownloadManager(
            output_dir=self.output_dir,
            audio_only=self.audio_only,
            on_result=self._on_download_manager_result,
        )

        # 起動時に前回のクラッシュ等で残ったバックアップファイルを非同期に復元・整理 (G4, 2-2, 2-3)
        self._start_residual_backup_cleanup()

        self.download_polling = False

        # 番組リストはブラウザが持つ。filtered_programs は絞り込み結果で、programs とは別のリストにする。
        # episodes_cache は DataManager が持つキャッシュそのものを参照する (G16)。
        self.filtered_programs = list(self.programs)
        self.episodes_cache = self.data_manager.episodes_cache

        self.selected_program_key: str | None = None
        self.displayed_program: Program | None = None
        self.displayed_episodes: list[Episode] = []
        self.selected_episode_keys: tuple[str, ...] = ()
        self.program_sort_state = ("no", False)
        self.episode_sort_state = ("date", True)
        self.saved_button_refresh_pending = False
        self.episode_context_menu: tk.Menu | None = None
        self.program_overview_state: (
            tuple[Program, list[Episode] | None, str] | None
        ) = None
        self.program_order_map = {
            self._program_key(program): index
            for index, program in enumerate(programs, 1)
        }

    def _on_download_manager_result(self, res_type, key, program, episode, data):
        """Bridge result from DownloadManager to UI queue."""
        self.download_result_queue.put((res_type, key, program, episode, data))

    def _toggle_settings_screen(self):
        """表示設定ダイアログを開く。開いていれば (未保存の確認をして) 閉じる。"""
        if self.current_screen == "browser":
            self._show_screen("settings")
        else:
            self._show_screen("browser")

    def _show_screen(self, screen_name: str, announce: bool = True):
        """指定したスクリーンを表示する。"""
        if (
            screen_name != "settings"
            and self.current_screen == "settings"
            and not self._confirm_leave_settings()
        ):
            return
        if screen_name == "settings":
            self.shell.show_screen("settings")
            self.current_screen = "settings"
            if announce:
                self.status_var.set("表示設定を開きました")
        else:
            self.shell.show_screen("browser")
            self.current_screen = "browser"
            if announce:
                self.status_var.set("表示設定を閉じました")
        self._update_settings_ui()

    def _settings_dialog_parent(self) -> tk.Misc:
        """設定ダイアログが開いていれば設定ダイアログ、そうでなければ root を返す (B5)。"""
        dialog = self.shell.settings_dialog
        with contextlib.suppress(tk.TclError):
            if dialog.winfo_exists() and dialog.state() == "normal":
                return dialog
        return self.root

    def _reset_ui_settings(self):
        """UI設定をデフォルトに戻す。"""
        if messagebox.askyesno(
            "設定リセット",
            "表示設定を初期値に戻しますか？",
            parent=self._settings_dialog_parent(),
        ):
            self._apply_theme(DEFAULT_UI_THEME)
            self._apply_font_size_preset(DEFAULT_UI_FONT_SIZE_PT)
            self.status_var.set("設定をリセットしました")

    def _discard_unsaved_settings(self):
        """保存されていない設定を破棄して現在の状態に戻す。"""
        self.ui_settings.discard()
        self._apply_current_theme()

    def _initialize_root_window(self) -> None:
        self.root = tk.Tk()
        self.root.title("NHK ラジオ 聞き逃しブラウザ")

        # macOS でのイベントループ初期化エラーを抑制するためのヒント
        with contextlib.suppress(tk.TclError):
            self.root.update_idletasks()

        # デモモード時は録画しやすいように位置を固定
        import os

        if os.environ.get("NHK_RADIO_DEMO_MODE"):
            self.root.geometry(_ROOT_WINDOW_SIZE + _ROOT_WINDOW_DEMO_POSITION)
        else:
            self.root.geometry(_ROOT_WINDOW_SIZE)
        self.root.minsize(*_ROOT_WINDOW_MIN_SIZE)
        self.root.protocol("WM_DELETE_WINDOW", self._cancel)

    def _initialize_ui_state(self, programs: list[Program]) -> None:
        # ThemeManager が読み込んだ実際の値と同期 (StylingMixin で既に行われているが念のため一貫性を維持)
        tm = self.theme_manager
        self.program_search_history = list(
            tm.settings.get("program_search_history", [])
        )
        self.favorite_programs = list(tm.settings.get("favorite_programs", []))

        self.status_var = tk.StringVar(value="番組を選択してください。")
        self.program_list_summary_var = tk.StringVar(value=f"{len(programs)} 番組")
        self.program_search_var = tk.StringVar()
        self.program_genre_filter_var = tk.StringVar(value=ALL_GENRES_LABEL)
        self.selected_program_title_var = tk.StringVar(value="")
        self.selected_program_meta_var = tk.StringVar(value="")
        self.selected_program_stats_var = tk.StringVar(value="")
        self.episode_message_var = tk.StringVar(value="")
        self.episode_filter_summary_var = tk.StringVar(value="表示中 0 件")
        self.episode_selection_summary_var = tk.StringVar(value="選択 0 件")
        self.episode_search_var = tk.StringVar()
        self.episode_saved_only_var = tk.BooleanVar(value=False)
        self.fetch_button_var = tk.StringVar(value="一覧を取得")
        self.favorite_button_var = tk.StringVar(value="☆ お気に入り")
        self.progress_text_var = tk.StringVar(value="")

        self.settings_button_var = tk.StringVar()
        self.settings_summary_var = tk.StringVar()
        self.font_size_display_var = tk.StringVar()
        self.settings_save_button_var = tk.StringVar()
        self.theme_var = tk.StringVar(value=self.ui_settings.theme)
        self.font_size_var = tk.IntVar(value=self.ui_settings.font_size)
        self.program_search_var.trace_add("write", self._on_program_search_change)
        self.episode_search_var.trace_add("write", self._on_episode_filter_change)
        self.episode_saved_only_var.trace_add("write", self._on_episode_filter_change)

    def _persist_search_history(self):
        """検索履歴のみを永続化する (G8)。"""
        self.theme_manager.save_search_history(self.program_search_history)

    def _persist_favorite_programs(self) -> None:
        """お気に入り番組キー一覧のみを永続化する。"""
        self.theme_manager.save_favorite_programs(self.favorite_programs)

    def _reset_ui_state_after_cache_clear(self):
        """キャッシュクリア後にUI表示を初期化する。"""
        self.episodes_cache.clear()
        # 削除済みキャッシュの内容を表示し続けないよう、エピソード一覧と概要もリセットする (M6)
        self.displayed_program = None
        self.displayed_episodes = []
        self.selected_episode_keys = ()
        self.episode_view.clear()
        self.episode_message_var.set("")
        self._update_program_overview(None)
        self._populate_programs()
        self._refresh_fetch_button_label()
        self.status_var.set("キャッシュをクリアしました")
        # 番組一覧は表示したまま取り直す。取り直しに失敗しても一覧が空のまま残らない
        self._start_fetch_programs()

    def _start_residual_backup_cleanup(self) -> None:
        """起動時にバックグラウンドスレッドで残存バックアップファイルを復元・整理する (2-2, 2-3)。"""

        def _worker() -> None:
            try:
                from ..downloads.cleanup import (
                    BACKUP_MIN_AGE_SECONDS,
                    cleanup_residual_backup_files,
                )

                active_dirs = self.download_manager.get_active_program_dirs()
                cleanup_residual_backup_files(
                    self.output_dir,
                    active_program_dirs=active_dirs,
                    min_age_seconds=BACKUP_MIN_AGE_SECONDS,
                )
            except Exception as e:
                logger.debug(f"残存バックアップの非同期整理で例外: {e}")

        threading.Thread(
            target=_worker, daemon=True, name="ResidualBackupCleanup"
        ).start()

    def run(self) -> tuple[Program, list[Episode]] | tuple[None, None]:
        # ウィンドウを前面に表示する (Windows/macOS対応)
        import os
        import platform

        # ウィンドウを描画
        self.root.update()

        if platform.system() == "Darwin":
            # macOS: Pythonプロセス自体をフォアグラウンドに持ってくる
            try:
                import subprocess

                pid = os.getpid()
                script = f"""
tell application "System Events"
    set frontmost of (every process whose unix id is {pid}) to true
end tell
"""
                subprocess.run(["osascript", "-e", script], check=False)
            except Exception as e:
                logger.debug(f"macOS のウィンドウ前面化に失敗: {e}")
        elif platform.system() == "Windows":
            # Windows: ウィンドウタイトルからハンドルを取得して前面に表示
            try:
                import ctypes

                window_title = self.root.title()

                # ウィンドウタイトルからハンドルを検索（複数回試行）
                for _ in range(5):
                    hwnd = ctypes.windll.user32.FindWindowW(None, window_title)  # type: ignore[attr-defined]
                    if hwnd:
                        # ウィンドウを前面に表示
                        ctypes.windll.user32.SetForegroundWindow(hwnd)  # type: ignore[attr-defined]
                        ctypes.windll.user32.ShowWindow(hwnd, 5)  # type: ignore[attr-defined]  # SW_SHOW
                        break
                    self.root.update()
                    sleep_time = 0.1
                    __import__("time").sleep(sleep_time)
            except Exception as e:
                logger.debug(f"Windows のウィンドウ前面化に失敗: {e}")

        # クロスプラットフォーム: Tkinterの標準メソッド
        self.root.lift()
        self.root.focus_set()
        self.root.attributes("-topmost", True)
        self.root.after(1000, lambda: self.root.attributes("-topmost", False))

        self.root.mainloop()
        return self.result

    def _cancel(self):
        # 補助ウィンドウが開いていても 1 回の操作で終了できるようにする (M3)
        self.help_dialog.close()
        # 未保存の表示設定は表示中の画面に関係なく確認する (M1)
        if self.ui_settings.dirty:
            if messagebox is None or not messagebox.askyesno(
                "未保存の表示設定",
                "未保存の表示設定を破棄して終了しますか？",
                parent=self.root,
            ):
                return
            self._discard_unsaved_settings()
        if self.activity_view.has_running():
            # DL 中でも「すべて中止して終了」を選べるようにする (M4)
            if messagebox is None or not messagebox.askyesno(
                "ダウンロード処理中です",
                "ダウンロード処理が実行中です。すべて中止して終了しますか？",
                parent=self.root,
            ):
                return
            self.download_manager.cancel_all()
            self.status_var.set("ダウンロードを中止して終了します...")
            self._destroy_after_downloads_stop(time.monotonic() + _QUIT_WAIT_SECONDS)
            return
        if (
            self.loading
            and messagebox is not None
            and not messagebox.askyesno(
                "一覧取得中",
                "一覧を取得中ですが、終了しますか？",
                parent=self.root,
            )
        ):
            return
        self._destroy_root()

    def _destroy_after_downloads_stop(self, deadline: float) -> None:
        """中止した DL ワーカーが退避ファイルの復元を終えるまで待ってから終了する (M4)。"""
        if self.download_manager.is_active() and time.monotonic() < deadline:
            self.root.after(
                _QUIT_POLL_INTERVAL_MS,
                lambda: self._destroy_after_downloads_stop(deadline),
            )
            return
        self._destroy_root()

    def _destroy_root(self) -> None:
        self.result = (None, None)
        self.root.destroy()

    def _confirm_leave_settings(self) -> bool:
        """未保存の表示設定があれば保存 / 破棄 / キャンセルを確認する。離脱してよければ True (M1)。"""
        if not self.ui_settings.dirty or messagebox is None:
            return True
        answer = messagebox.askyesnocancel(
            "未保存の表示設定",
            "表示設定が保存されていません。保存しますか？",
            parent=self._settings_dialog_parent(),
        )
        if answer is None:
            return False
        if answer:
            self._save_ui_settings_from_screen()
        else:
            self._discard_unsaved_settings()
        return True


def browse_programs(
    programs: list[Program] | None,
    output_dir: Path,
    *,
    audio_only: bool = True,
    genre: str | None = None,
) -> tuple[Program, list[Episode]] | tuple[None, None]:

    try:
        return EpisodeGuiBrowser(
            programs, output_dir, audio_only=audio_only, genre=genre
        ).run()
    except tk.TclError as e:
        raise RuntimeError(str(e)) from e
