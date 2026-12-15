"""GUI の mixin が self に求める型の契約。

各 mixin は型検査のときだけ GuiBrowserContract を基底にする (MixinBase)。実行時の基底は object。
これで mixin のメソッド本文で、ほかの mixin や EpisodeGuiBrowser が持つ属性とメソッドが型検査される。
また EpisodeGuiBrowser を作る所で、抽象メソッドの実装漏れが検出される。

typing.Protocol を基底にしないのは、mixin の中で代入した属性の型が、ここでの宣言ではなく
代入した値から推論され、mixin どうしで型が食い違うため。
"""

from __future__ import annotations

from abc import abstractmethod
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import queue
    import tkinter as tk
    from collections import OrderedDict
    from pathlib import Path
    from tkinter import ttk

    from ..types import Episode, Program
    from .activity_view import ActivityView
    from .cell_selection import CellSelection
    from .data_manager import DataManager
    from .download_manager import DownloadManager
    from .episode_view import EpisodeDetailView
    from .help_dialog import HelpDialog
    from .list_queries import SortState
    from .program_view import ProgramListView
    from .saved_keys import SavedKeysTracker
    from .settings_view import SettingsView
    from .theme_manager import ThemeManager
    from .tooltip import Tooltip
    from .ui_settings import UiSettingsModel


class GuiBrowserContract:
    """mixin が self に求める属性とメソッド。EpisodeGuiBrowser がすべてを持つ。"""

    # ========================
    # 部品 (ビューと管理役)
    # ========================
    root: tk.Tk
    program_view: ProgramListView
    episode_view: EpisodeDetailView
    activity_view: ActivityView
    settings_view: SettingsView
    data_manager: DataManager
    download_manager: DownloadManager
    theme_manager: ThemeManager
    # テーマと文字サイズの状態 (表示中・保存済み・未保存の変更の有無)
    ui_settings: UiSettingsModel
    help_dialog: HelpDialog
    tooltip: Tooltip
    cell_selection: CellSelection
    # 表示中の番組の保存状態。判定はバックグラウンドで行う (G13)
    saved_episodes: SavedKeysTracker

    # ========================
    # 一覧の Treeview (ビューが持つものを読み取り専用で返す)
    # ========================
    @property
    @abstractmethod
    def program_tree(self) -> ttk.Treeview: ...

    @property
    @abstractmethod
    def episode_tree(self) -> ttk.Treeview: ...

    # ========================
    # 画面の変数 (StringVar / BooleanVar)
    # ========================
    status_var: tk.StringVar
    program_search_var: tk.StringVar
    program_genre_filter_var: tk.StringVar
    selected_program_title_var: tk.StringVar
    selected_program_meta_var: tk.StringVar
    selected_program_stats_var: tk.StringVar
    favorite_button_var: tk.StringVar
    fetch_button_var: tk.StringVar
    episode_message_var: tk.StringVar
    episode_search_var: tk.StringVar
    episode_saved_only_var: tk.BooleanVar
    settings_button_var: tk.StringVar

    # ========================
    # 番組一覧の状態
    # ========================
    programs: list[Program]
    filtered_programs: list[Program]
    favorite_programs: list[str]
    program_search_history: list[str]
    program_order_map: dict[str | None, int]
    selected_program_key: str | None
    program_sort_state: SortState
    program_overview_state: tuple[Program, list[Episode] | None, str] | None
    episodes_cache: OrderedDict[str, tuple[float, list[Episode]]]

    # ========================
    # エピソード一覧の状態
    # ========================
    displayed_program: Program | None
    displayed_episodes: list[Episode]
    selected_episode_keys: tuple[str, ...]
    episode_sort_state: SortState
    saved_button_refresh_pending: bool
    episode_context_menu: tk.Menu | None

    # ========================
    # 取得・ダウンロードと設定
    # ========================
    output_dir: Path
    audio_only: bool
    genre: str | None
    loading: bool
    download_polling: bool
    download_result_queue: queue.Queue[tuple[str, str, Program, Episode, Any]]
    fetch_result_queue: (
        queue.Queue[tuple[Program, list[Episode], str, str | None]] | None
    )
    program_fetch_queue: queue.Queue[tuple[list[Program], str | None]]
    _search_timer: str | None
    _episode_search_timer: str | None

    # ========================
    # GuiStylingMixin が実装する
    # ========================
    @property
    @abstractmethod
    def _palette(self) -> dict[str, str]: ...

    # ========================
    # GuiProgramsMixin が実装する
    # ========================
    @abstractmethod
    def _program_key(self, program: Program | None) -> str | None: ...

    @abstractmethod
    def _selected_program(self) -> Program | None: ...

    @abstractmethod
    def _toggle_program_sort(self, col: str) -> None: ...

    @abstractmethod
    def _apply_program_filters(self) -> None: ...

    @abstractmethod
    def _update_program_overview(
        self,
        program: Program | None,
        episodes: list[Episode] | None = None,
        message: str = "",
    ) -> None: ...

    @abstractmethod
    def _refresh_program_overview_stats(self) -> None: ...

    @abstractmethod
    def _open_nhk_program_page(self) -> None: ...

    # ========================
    # GuiEpisodeMixin が実装する
    # ========================
    @abstractmethod
    def _show_episodes(
        self, program: Program, episodes: list[Episode], message: str
    ) -> None: ...

    @abstractmethod
    def _cached_episodes_for(self, program: Program) -> list[Episode] | None: ...

    @abstractmethod
    def _apply_episode_filter(self) -> None: ...

    @abstractmethod
    def _toggle_episode_sort(self, col: str) -> None: ...

    @abstractmethod
    def _refresh_downloaded_column(self) -> None: ...

    @abstractmethod
    def _refresh_saved_only_button_state(self) -> None: ...

    @abstractmethod
    def _schedule_saved_button_refresh(self) -> None: ...

    @abstractmethod
    def _is_saved_item(self, item_id: str) -> bool: ...

    # ========================
    # GuiOperationsMixin が実装する
    # ========================
    @abstractmethod
    def _tree_label(self, tree: ttk.Treeview) -> str: ...

    @abstractmethod
    def _tree_cell_from_event(
        self, tree: ttk.Treeview, event: Any
    ) -> tuple[str, str, str] | None: ...

    @abstractmethod
    def _play_episode_file(self, item_id: str) -> None: ...

    # ========================
    # GuiFetchMixin が実装する
    # ========================
    @abstractmethod
    def _start_fetch_selected(
        self, _event: Any = None, silent: bool = False
    ) -> str: ...

    @abstractmethod
    def _refresh_fetch_button_label(self) -> None: ...

    @abstractmethod
    def _start_fetch_programs(self, genre: str | None = None) -> None: ...

    # ========================
    # GuiDownloadsMixin が実装する
    # ========================
    @abstractmethod
    def _enqueue_download(self, program: Program, episode: Episode) -> bool: ...

    # ========================
    # EpisodeGuiBrowser が実装する
    # ========================

    @abstractmethod
    def _persist_search_history(self) -> None: ...

    @abstractmethod
    def _persist_favorite_programs(self) -> None: ...

    @abstractmethod
    def _reset_ui_state_after_cache_clear(self) -> None: ...

    @abstractmethod
    def _settings_dialog_parent(self) -> tk.Misc: ...


# mixin の基底。型検査のときだけ契約のクラスになる
if TYPE_CHECKING:
    MixinBase = GuiBrowserContract
else:
    MixinBase = object
