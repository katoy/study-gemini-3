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
from .accessibility import set_accessible_name
from .build import AppShell, UiVars
from .data_manager import DataManager
from .download_manager import DownloadManager
from .download_panel import GuiDownloadsMixin
from .help_markdown import (
    HelpSection,
    apply_help_search_highlights,
    build_help_markdown,
    find_help_matches,
    render_help_markdown,
)
from .list_queries import ALL_GENRES_LABEL
from .listing import GuiListingMixin
from .styling import GuiStylingMixin
from .toolkit import messagebox, tk, ttk

logger = logging.getLogger(__name__)

# 終了時に中止した DL の後始末を待つ上限秒数とポーリング間隔
_QUIT_WAIT_SECONDS = 5.0
_QUIT_POLL_INTERVAL_MS = 100
# 初回起動時にヘルプを開くまでの遅延 (ms)。メインウィンドウの描画を先に済ませる
_FIRST_HELP_DELAY_MS = 600
# 起動後に番組一覧の取得を始めるまでの遅延 (ms)
_INITIAL_FETCH_DELAY_MS = 100
# 番組一覧の取得結果を待つポーリング間隔 (ms)
_PROGRAM_FETCH_POLL_INTERVAL_MS = 100
# メインウィンドウの初期サイズ・デモモードでの位置・最小サイズ
_ROOT_WINDOW_SIZE = "1360x840"
_ROOT_WINDOW_DEMO_POSITION = "+0+0"
_ROOT_WINDOW_MIN_SIZE = (1040, 680)
# ヘルプダイアログの初期サイズと最小サイズ
_HELP_DIALOG_SIZE = "980x680"
_HELP_DIALOG_MIN_SIZE = (760, 520)
# キーイベントの state のうち、1 文字ショートカットを無効にする修飾キーのビット
# 0x4: Control, 0x8: Mod1/Alt, 0x100000: Command (macOS)
_CONTROL_MASK = 0x4
_MOD1_MASK = 0x8
_MAC_COMMAND_MASK = 0x100000
_SHORTCUT_BLOCKING_MODIFIERS = _CONTROL_MASK | _MOD1_MASK | _MAC_COMMAND_MASK
# Shift のビット。「?」の入力判定に使う
_SHIFT_MASK = 0x1


class EpisodeGuiBrowser(GuiStylingMixin, GuiListingMixin, GuiDownloadsMixin):
    def __init__(self, programs: list[Program] | None, output_dir: Path, *, audio_only: bool = True, genre: str | None = None, root: tk.Tk | None = None):
        if tk is None or ttk is None:
            raise RuntimeError("tkinter が利用できません")

        self.programs = programs or []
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

        self._initialize_ui_state(self.programs)

        self._build_widgets()
        self._populate_programs()

        seen_ver = int(self.theme_manager.settings.get("help_seen_version", 0))
        if seen_ver < HELP_CONTENT_VERSION:
            save_help_seen_version(HELP_CONTENT_VERSION)
            self.root.after(_FIRST_HELP_DELAY_MS, self._show_help_dialog)

        if programs is None:
            # 起動後に非同期取得を開始
            self.root.after(_INITIAL_FETCH_DELAY_MS, lambda: self._start_fetch_programs(genre))

    def _build_widgets(self) -> None:
        self.shell = AppShell(
            self.root,
            self,
            self._palette,
            UiVars(
                status=self.status_var,
                selected_cell_meta=self.selected_cell_meta_var,
                selected_cell_value=self.selected_cell_value_var,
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
        )
        shell = self.shell
        self.program_view = shell.program_view
        self.episode_view = shell.episode_view
        self.activity_view = shell.activity_view
        self.settings_view = shell.settings_view
        self.program_tree = shell.program_view.tree
        self.program_tree_programs = shell.program_view.programs_by_item
        self.program_genre_filter_combo = shell.program_view.genre_combo
        self.program_search_entry = shell.program_view.search_entry
        self.episode_tree = shell.episode_view.tree
        self.displayed_episode_map = shell.episode_view.episodes_by_item
        self.episode_title_var = shell.episode_view.episode_title_var
        self.episode_search_entry = shell.episode_view.search_entry
        self.episode_saved_only_check = shell.episode_view.saved_only_check
        self.favorite_button = shell.episode_view.favorite_button
        self.open_folder_button = shell.episode_view.open_folder_button
        self.fetch_button = shell.episode_view.fetch_button
        self.download_button = shell.episode_view.download_button
        self.select_unsaved_button = shell.episode_view.select_unsaved_button
        self.active_download_rows = shell.activity_view.rows
        self.selected_cell_entry = shell.selected_cell_entry
        self.selected_cell_area = shell.selected_cell_area
        self.copy_cell_button = shell.copy_cell_button

        self._update_program_tree_headings()
        self._update_episode_tree_headings()
        self.download_button.state(["disabled"])
        self._refresh_treeview_theme()
        self._update_settings_ui()
        self._show_screen("browser", announce=False)

    def _initialize_runtime_state(self, programs: list[Program]) -> None:
        self.result: tuple[Program, list[Episode]] | tuple[None, None] = (None, None)
        self.loading = False
        self._search_timer = None

        # UI 状態 (ThemeManager 初期化前にプレースホルダを設定)
        self.current_theme = DEFAULT_UI_THEME
        self.current_font_size = DEFAULT_UI_FONT_SIZE_PT
        self.current_screen = "browser"
        self.settings_dirty = False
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
        self.active_download_rows = {}

        # 番組リストはブラウザが持つ。filtered_programs は絞り込み結果で、programs とは別のリストにする。
        # episodes_cache は DataManager が持つキャッシュそのものを参照する (G16)。
        self.filtered_programs = list(self.programs)
        self.episodes_cache = self.data_manager.episodes_cache

        self.program_tree_programs = {}
        self.selected_program_key: str | None = None
        self.displayed_program: Program | None = None
        self.displayed_episodes: list[Episode] = []
        self.displayed_episode_map = {}
        self.selected_episode_keys: tuple[str, ...] = ()
        self.program_sort_state = ("no", False)
        self.episode_sort_state = ("date", True)
        self.saved_button_refresh_pending = False
        self.help_popup: tk.Toplevel | None = None
        self.help_text: tk.Text | None = None
        self.help_markdown_content: str | None = None
        self.help_sections: list[HelpSection] = []
        self.help_toc_tree: ttk.Treeview | None = None
        self.help_toc_section_map: dict[str, str] = {}
        self.help_search_var: tk.StringVar | None = None
        self.help_search_count_var: tk.StringVar | None = None
        self.help_search_entry: ttk.Entry | None = None
        self.help_search_matches: list[tuple[str, str]] = []
        self.help_search_index: int = -1
        self.tooltip_window: tk.Toplevel | None = None
        self.tooltip_label: tk.Label | None = None
        self.episode_context_menu: tk.Menu | None = None
        # 選択セル欄に出している一覧と列 (一覧のパス名, 列番号)。←→ キーと行の移動で使う (アクセシビリティレビュー C1)
        self.selected_tree_cell: tuple[str, int] | None = None
        # 表示中の番組の保存状態 (保存済みのエピソードのキー)。UI スレッドではこれを使い、
        # 判定はバックグラウンドで行う (G13)
        self.displayed_saved_keys: set[str] = set()
        self.saved_keys_program_key: str | None = None
        self.saved_keys_generation = 0
        self.saved_keys_queue: queue.Queue[tuple[Program, int, set[str] | None]] = queue.Queue()
        self.saved_keys_poll_id: str | None = None
        self.program_overview_state: tuple[Program, list[Episode] | None, str] | None = None
        self.program_order_map = {self._program_key(program): index for index, program in enumerate(programs, 1)}

    def _on_download_manager_result(self, res_type, key, program, episode, data):
        """Bridge result from DownloadManager to UI queue."""
        self.download_result_queue.put((res_type, key, program, episode, data))

    def _on_data_manager_programs(self, programs, error):
        """Bridge programs result from DataManager to UI queue."""
        self.program_fetch_queue.put((programs, error))

    def _on_data_manager_episodes(self, program, episodes, source, error):
        """Bridge episodes result from DataManager to UI queue."""
        if self.fetch_result_queue:
            self.fetch_result_queue.put((program, episodes, source, error))

    def _toggle_settings_screen(self):
        """表示設定ダイアログを開く。開いていれば (未保存の確認をして) 閉じる。"""
        if self.current_screen == "browser":
            self._show_screen("settings")
        else:
            self._show_screen("browser")

    def _show_screen(self, screen_name: str, announce: bool = True):
        """指定したスクリーンを表示する。"""
        if screen_name != "settings" and self.current_screen == "settings" and not self._confirm_leave_settings():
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
        shell = getattr(self, "shell", None)
        dialog = getattr(shell, "settings_dialog", None)
        if dialog is not None:
            with contextlib.suppress(tk.TclError):
                if dialog.winfo_exists() and dialog.state() == "normal":
                    return dialog
        return self.root

    def _reset_ui_settings(self):
        """UI設定をデフォルトに戻す。"""
        if messagebox.askyesno("設定リセット", "表示設定を初期値に戻しますか？", parent=self._settings_dialog_parent()):
            from ..config import DEFAULT_UI_FONT_SIZE_PT, DEFAULT_UI_THEME
            self._apply_theme(DEFAULT_UI_THEME)
            self._apply_font_size_preset(DEFAULT_UI_FONT_SIZE_PT)
            self.status_var.set("設定をリセットしました")

    def _discard_unsaved_settings(self):
        """保存されていない設定を破棄して現在の状態に戻す。"""
        self.current_theme = self.saved_theme
        self.current_font_size = self.saved_font_size
        self._apply_current_theme()
        self.settings_dirty = False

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
        self.program_search_history = list(tm.settings.get("program_search_history", []))
        self.favorite_programs = list(tm.settings.get("favorite_programs", []))

        self.saved_theme = self.current_theme
        self.saved_font_size = self.current_font_size

        self.status_var = tk.StringVar(value="番組を選択してください。")
        self.selected_cell_meta_var = tk.StringVar(value="")
        self.selected_cell_value_var = tk.StringVar(value="")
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
        self.theme_var = tk.StringVar(value=self.current_theme)
        self.font_size_var = tk.IntVar(value=self.current_font_size)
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
                from ..downloads.cleanup import BACKUP_MIN_AGE_SECONDS, cleanup_residual_backup_files

                active_dirs = self.download_manager.get_active_program_dirs()
                cleanup_residual_backup_files(
                    self.output_dir,
                    active_program_dirs=active_dirs,
                    min_age_seconds=BACKUP_MIN_AGE_SECONDS,
                )
            except Exception as e:
                logger.debug(f"残存バックアップの非同期整理で例外: {e}")

        threading.Thread(target=_worker, daemon=True, name="ResidualBackupCleanup").start()

    def _start_fetch_programs(self, genre: str | None = None):
        """Initial background fetch of all programs."""
        if self.loading:
            return

        self.program_fetch_queue = queue.Queue()
        self.status_var.set("番組一覧を読み込み中...")
        self._set_loading(True)
        self.data_manager.start_fetch_programs(genre)
        self.root.after(_PROGRAM_FETCH_POLL_INTERVAL_MS, self._poll_fetch_programs)

    def _poll_fetch_programs(self):
        try:
            res = self.program_fetch_queue.get_nowait()
            self._finish_fetch_programs(*res)
        except queue.Empty:
            if self.loading:
                self.root.after(_PROGRAM_FETCH_POLL_INTERVAL_MS, self._poll_fetch_programs)

    def _finish_fetch_programs(self, programs: list[Program], error: str | None):
        self._set_loading(False)
        if error:
            self.status_var.set(f"取得失敗: {error}")
        else:
            self.programs = programs
            self.filtered_programs = list(programs)
            # program_order_map は後で GuiListingMixin 等で使われる可能性があるため更新
            self.program_order_map = {self._program_key(p): i for i, p in enumerate(programs, 1)}
            self._apply_program_filters()
            self.status_var.set("読み込み完了")

    def run(self) -> tuple[Program, list[Episode]] | tuple[None, None]:
        self.root.mainloop()
        return self.result

    def _cancel(self):
        # 補助ウィンドウが開いていても 1 回の操作で終了できるようにする (M3)
        if self.help_popup is not None and self.help_popup.winfo_exists():
            self.help_popup.destroy()
        # 未保存の表示設定は表示中の画面に関係なく確認する (M1)
        if self.settings_dirty:
            if messagebox is None or not messagebox.askyesno(
                "未保存の表示設定", "未保存の表示設定を破棄して終了しますか？", parent=self.root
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
        if self.loading and messagebox is not None and not messagebox.askyesno(
            "一覧取得中",
            "一覧を取得中ですが、終了しますか？",
            parent=self.root,
        ):
            return
        self._destroy_root()

    def _destroy_after_downloads_stop(self, deadline: float) -> None:
        """中止した DL ワーカーが退避ファイルの復元を終えるまで待ってから終了する (M4)。"""
        if self.download_manager.is_active() and time.monotonic() < deadline:
            self.root.after(_QUIT_POLL_INTERVAL_MS, lambda: self._destroy_after_downloads_stop(deadline))
            return
        self._destroy_root()

    def _destroy_root(self) -> None:
        self.result = (None, None)
        self.root.destroy()

    def _confirm_leave_settings(self) -> bool:
        """未保存の表示設定があれば保存 / 破棄 / キャンセルを確認する。離脱してよければ True (M1)。"""
        if not self.settings_dirty or messagebox is None:
            return True
        answer = messagebox.askyesnocancel(
            "未保存の表示設定", "表示設定が保存されていません。保存しますか？", parent=self._settings_dialog_parent()
        )
        if answer is None:
            return False
        if answer:
            self._save_ui_settings_from_screen()
        else:
            self._discard_unsaved_settings()
        return True

    def _is_text_input_focus(self) -> bool:
        widget = self.root.focus_get()
        if widget is None:
            return False
        return widget in {
            getattr(self, "program_search_entry", None),
            getattr(self, "episode_search_entry", None),
            getattr(self, "selected_cell_entry", None),
            # ジャンル選択中の文字入力で F / D が発火しないようにする (F5)
            getattr(self, "program_genre_filter_combo", None),
        }

    def _show_help_dialog(self, _event=None):
        if self.help_popup is not None and self.help_popup.winfo_exists():
            self.help_popup.lift()
            self.help_popup.focus_force()
            if self.help_search_entry is not None:
                with contextlib.suppress(tk.TclError):
                    self.help_search_entry.focus_set()
            return "break"

        popup = tk.Toplevel(self.root)
        popup.title("使い方説明書 / ヘルプ")
        popup.geometry(_HELP_DIALOG_SIZE)
        popup.minsize(*_HELP_DIALOG_MIN_SIZE)
        popup.transient(self.root)
        popup.configure(background=self._palette["surface"])
        popup.bind("<Escape>", self._handle_escape)
        popup.protocol("WM_DELETE_WINDOW", popup.destroy)

        main = ttk.Frame(popup, padding=16)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(0, weight=0)
        main.rowconfigure(1, weight=1)
        main.rowconfigure(2, weight=0)

        search_bar = ttk.Frame(main, style="Card.TFrame", padding=(12, 8))
        search_bar.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        search_bar.columnconfigure(1, weight=1)

        ttk.Label(search_bar, text="説明書を検索:", style="CardTitle.TLabel").grid(row=0, column=0, padx=(0, 10))
        self.help_search_var = tk.StringVar(popup, value="")
        self.help_search_count_var = tk.StringVar(popup, value="")
        self.help_search_entry = ttk.Entry(search_bar, textvariable=self.help_search_var)
        self.help_search_entry.grid(row=0, column=1, sticky="ew", padx=(0, 8))
        set_accessible_name(self.help_search_entry, "説明書を検索")
        ttk.Label(search_bar, textvariable=self.help_search_count_var, style="Status.TLabel", width=12, anchor="e").grid(
            row=0, column=2, padx=(0, 8)
        )
        ttk.Button(search_bar, text="▲ 前へ", command=self._help_search_prev, style="Quiet.TButton").grid(
            row=0, column=3, padx=(0, 4)
        )
        ttk.Button(search_bar, text="▼ 次へ", command=self._help_search_next, style="Quiet.TButton").grid(
            row=0, column=4, padx=(0, 4)
        )
        ttk.Button(search_bar, text="クリア", command=self._clear_help_search, style="Quiet.TButton").grid(
            row=0, column=5
        )

        body = ttk.Frame(main)
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=0)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        toc_card = ttk.Frame(body, style="Card.TFrame", padding=10)
        toc_card.grid(row=0, column=0, sticky="ns", padx=(0, 12))
        toc_card.columnconfigure(0, weight=1)
        toc_card.rowconfigure(1, weight=1)
        ttk.Label(toc_card, text="目次", style="CardTitle.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6)
        )
        self.help_toc_tree = ttk.Treeview(toc_card, show="tree", selectmode="browse")
        self.help_toc_tree.column("#0", width=230, minwidth=180, stretch=True)
        self.help_toc_tree.grid(row=1, column=0, sticky="ns")
        toc_scrollbar = ttk.Scrollbar(toc_card, orient="vertical", command=self.help_toc_tree.yview)
        toc_scrollbar.grid(row=1, column=1, sticky="ns")
        self.help_toc_tree.configure(yscrollcommand=toc_scrollbar.set)
        self.help_toc_tree.bind("<<TreeviewSelect>>", self._on_help_toc_select)
        set_accessible_name(self.help_toc_tree, "目次")

        text_frame = ttk.Frame(body)
        text_frame.grid(row=0, column=1, sticky="nsew")
        text_frame.columnconfigure(0, weight=1)
        text_frame.rowconfigure(0, weight=1)

        self.help_text = tk.Text(
            text_frame,
            wrap="word",
            relief="flat",
            bd=0,
            highlightthickness=1,
            cursor="arrow",
            # 本文は編集させないため disabled にしているが、Tab で移って矢印キーや PageDown で読めるようにする (A3)
            takefocus=1,
        )
        set_accessible_name(self.help_text, "説明書の本文")
        self.help_text.grid(row=0, column=0, sticky="nsew")
        help_scrollbar = ttk.Scrollbar(text_frame, orient="vertical", command=self.help_text.yview)
        help_scrollbar.grid(row=0, column=1, sticky="ns")
        self.help_text.configure(yscrollcommand=help_scrollbar.set)
        self.help_markdown_content = build_help_markdown(self.programs)
        self.help_sections = render_help_markdown(
            self.help_text, self.help_markdown_content, self._palette, self._help_markdown_fonts()
        )
        self._populate_help_toc()
        self.help_search_matches = []
        self.help_search_index = -1

        self.help_search_var.trace_add("write", self._on_help_search_change)
        self.help_search_entry.bind("<Return>", self._help_search_next)
        self.help_search_entry.bind("<Shift-Return>", self._help_search_prev)

        actions = ttk.Frame(main)
        actions.grid(row=2, column=0, sticky="e", pady=(12, 0))
        ttk.Button(actions, text="閉じる", command=popup.destroy, style="Accent.TButton").grid(row=0, column=0)

        popup.update_idletasks()
        root_x = self.root.winfo_rootx()
        root_y = self.root.winfo_rooty()
        root_w = self.root.winfo_width()
        root_h = self.root.winfo_height()
        popup_w = popup.winfo_width()
        popup_h = popup.winfo_height()
        popup.geometry(f"+{root_x + max((root_w - popup_w) // 2, 0)}+{root_y + max((root_h - popup_h) // 2, 0)}")
        popup.lift()
        popup.focus_force()
        self.help_popup = popup
        popup.bind(
            "<Destroy>",
            lambda event: self._reset_help_dialog_state() if getattr(event, "widget", popup) is popup else None,
            add="+",
        )
        return "break"

    def _reset_help_dialog_state(self) -> None:
        self.help_popup = None
        self.help_text = None
        self.help_markdown_content = None
        self.help_sections = []
        self.help_toc_tree = None
        self.help_toc_section_map = {}
        self.help_search_var = None
        self.help_search_count_var = None
        self.help_search_entry = None
        self.help_search_matches = []
        self.help_search_index = -1

    def _populate_help_toc(self) -> None:
        if self.help_toc_tree is None:
            return
        self.help_toc_tree.delete(*self.help_toc_tree.get_children())
        self.help_toc_section_map = {}
        toc_sections = [s for s in self.help_sections if s.level >= 2] or list(self.help_sections)
        for section in toc_sections:
            label = f"  {section.title}" if section.level >= 3 else section.title
            item_id = self.help_toc_tree.insert("", "end", text=label)
            self.help_toc_section_map[item_id] = section.index

    def _on_help_toc_select(self, _event=None) -> None:
        if self.help_toc_tree is None or self.help_text is None:
            return
        selected = self.help_toc_tree.selection()
        if not selected:
            return
        index = self.help_toc_section_map.get(selected[0])
        if not index:
            return
        self.help_text.see(index)
        self.help_text.yview(index)

    def _on_help_search_change(self, *_args) -> None:
        if self.help_text is None or self.help_search_var is None:
            return
        query = self.help_search_var.get()
        rendered_text = self.help_text.get("1.0", "end-1c")
        self.help_search_matches = find_help_matches(rendered_text, query)
        self.help_search_index = 0 if self.help_search_matches else -1
        self._refresh_help_search_ui()

    def _refresh_help_search_ui(self) -> None:
        if self.help_text is None:
            return
        query = self.help_search_var.get().strip() if self.help_search_var is not None else ""
        matches = self.help_search_matches
        apply_help_search_highlights(self.help_text, matches, max(self.help_search_index, 0))
        if self.help_search_count_var is None:
            return
        if not query:
            self.help_search_count_var.set("")
        elif not matches:
            self.help_search_count_var.set("0 件")
        else:
            pos = (self.help_search_index % len(matches)) + 1
            self.help_search_count_var.set(f"{pos} / {len(matches)} 件")

    def _help_search_next(self, _event=None) -> str:
        if self.help_search_matches:
            self.help_search_index = (self.help_search_index + 1) % len(self.help_search_matches)
            self._refresh_help_search_ui()
        return "break"

    def _help_search_prev(self, _event=None) -> str:
        if self.help_search_matches:
            self.help_search_index = (self.help_search_index - 1) % len(self.help_search_matches)
            self._refresh_help_search_ui()
        return "break"

    def _clear_help_search(self, _event=None) -> str:
        if self.help_search_var is not None:
            self.help_search_var.set("")
        if self.help_search_entry is not None:
            with contextlib.suppress(tk.TclError):
                self.help_search_entry.focus_set()
        return "break"

    def _help_markdown_fonts(self) -> dict[str, tuple]:
        return {
            "h1": self._app_title_font,
            "h2": self._heading_font,
            "h3": self._card_title_font,
            "body": self._ui_base,
            "strong": self._ui_bold,
            "mono": self._mono,
        }

    def _handle_escape(self, _event=None):
        # ツールチップは Esc で消せるようにする (アクセシビリティレビュー C2)
        if self.tooltip_window is not None and self.tooltip_window.winfo_exists():
            self._hide_tooltip()
            return "break"
        if self.help_popup is not None and self.help_popup.winfo_exists():
            if self.help_search_var is not None and self.help_search_var.get().strip():
                return self._clear_help_search()
            self.help_popup.destroy()
            return "break"
        if self.current_screen == "settings":
            self._show_screen("browser")
            return "break"
        if self._is_text_input_focus():
            widget = self.root.focus_get()
            if widget is self.program_search_entry:
                return self._clear_program_search()
            if widget is self.episode_search_entry:
                return self._clear_episode_search()
        return None

    def _handle_browser_shortcut(self, event):
        """1 文字のショートカットを処理する。

        誤操作や音声入力での誤動作を防ぐため、対象の一覧にフォーカスがあるときだけ効かせる
        (アクセシビリティレビュー B1)。F / B / S は番組一覧、D / U / S はエピソード一覧、? はどちらでも効く。
        """
        if self.current_screen != "browser" or self.loading or self._is_text_input_focus():
            return None
        # ヘルプダイアログなどの別ウィンドウが開いている時はショートカットを無効化 (G10)
        if getattr(self, "help_popup", None) and self.help_popup.winfo_exists():
            return None
        widget = getattr(event, "widget", None)
        if widget and hasattr(widget, "winfo_toplevel"):
            try:
                if widget.winfo_toplevel() != self.root:
                    return None
            except Exception as e:
                # 破棄済みのウィジェットなどで判定できなくても、ショートカットの処理は続ける
                logger.debug(f"ショートカットの対象ウィンドウを判定できませんでした: {e}")
        # 修飾キー (Control, Alt/Option, Command など) が押されている場合は無視 (G10)
        if getattr(event, "state", 0) & _SHORTCUT_BLOCKING_MODIFIERS:
            return None
        key = (event.keysym or "").lower()
        in_program_tree = widget is self.program_tree
        in_episode_tree = widget is self.episode_tree
        if in_program_tree and key == "f":
            return self._start_fetch_selected()
        if in_episode_tree and key == "d":
            return self._start_download_selected()
        if in_program_tree and key == "b":
            return self._toggle_favorite_selected()
        if in_episode_tree and key == "u":
            return self._select_unsaved_episodes()
        if (in_program_tree or in_episode_tree) and key == "s":
            return self._sort_tree_by_selected_cell(widget)
        if (in_program_tree or in_episode_tree) and key in {"question", "slash"} and bool(event.state & _SHIFT_MASK):
            return self._show_help_dialog()
        return None


def browse_programs(
    programs: list[Program] | None, output_dir: Path, *, audio_only: bool = True, genre: str | None = None
) -> tuple[Program, list[Episode]] | tuple[None, None]:

    try:
        return EpisodeGuiBrowser(programs, output_dir, audio_only=audio_only, genre=genre).run()
    except tk.TclError as e:
        raise RuntimeError(str(e)) from e
