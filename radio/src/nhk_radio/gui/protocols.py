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
    from .data_manager import DataManager
    from .download_manager import DownloadManager
    from .episode_view import EpisodeDetailView
    from .list_queries import SortState
    from .program_view import ProgramListView
    from .settings_view import SettingsView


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

    # ========================
    # ウィジェット (ビューが持つものの別名)
    # ========================
    program_tree: ttk.Treeview
    program_search_entry: ttk.Combobox
    episode_tree: ttk.Treeview
    episode_search_entry: ttk.Entry
    episode_saved_only_check: ttk.Checkbutton
    favorite_button: ttk.Button
    fetch_button: ttk.Button
    copy_cell_button: ttk.Button
    selected_cell_area: ttk.Frame
    selected_cell_entry: ttk.Entry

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
    episode_title_var: tk.StringVar
    episode_message_var: tk.StringVar
    episode_search_var: tk.StringVar
    episode_saved_only_var: tk.BooleanVar
    selected_cell_meta_var: tk.StringVar
    selected_cell_value_var: tk.StringVar
    settings_button_var: tk.StringVar

    # ========================
    # 番組一覧の状態
    # ========================
    programs: list[Program]
    filtered_programs: list[Program]
    favorite_programs: list[str]
    program_search_history: list[str]
    program_order_map: dict[str | None, int]
    program_tree_programs: dict[str, Program]
    selected_program_key: str | None
    program_sort_state: SortState
    program_overview_state: tuple[Program, list[Episode] | None, str] | None
    episodes_cache: OrderedDict[str, tuple[float, list[Episode]]]

    # ========================
    # エピソード一覧の状態
    # ========================
    displayed_program: Program | None
    displayed_episodes: list[Episode]
    displayed_episode_map: dict[str, Episode]
    selected_episode_keys: tuple[str, ...]
    episode_sort_state: SortState
    # 表示中の番組の保存状態のキャッシュと、その非同期判定の状態 (G13)
    displayed_saved_keys: set[str]
    saved_keys_program_key: str | None
    saved_keys_generation: int
    saved_keys_queue: queue.Queue[tuple[Program, int, set[str] | None]]
    saved_keys_poll_id: str | None
    saved_button_refresh_pending: bool
    # 選択セル欄に出している一覧と列 (一覧のパス名, 列番号)
    selected_tree_cell: tuple[str, int] | None
    tooltip_window: tk.Toplevel | None
    tooltip_label: tk.Label | None
    episode_context_menu: tk.Menu | None

    # ========================
    # 取得・ダウンロードと設定
    # ========================
    output_dir: Path
    audio_only: bool
    loading: bool
    download_polling: bool
    download_result_queue: queue.Queue[tuple[str, str, Program, Episode, Any]]
    fetch_result_queue: queue.Queue[tuple[Program, list[Episode], str, str | None]] | None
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
    def _update_program_overview(
        self, program: Program | None, episodes: list[Episode] | None = None, message: str = ""
    ) -> None: ...

    @abstractmethod
    def _refresh_program_overview_stats(self) -> None: ...

    @abstractmethod
    def _open_nhk_program_page(self) -> None: ...

    # ========================
    # GuiEpisodeMixin が実装する
    # ========================
    @abstractmethod
    def _show_episodes(self, program: Program, episodes: list[Episode], message: str) -> None: ...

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

    @abstractmethod
    def _set_selected_tree_cell(self, tree: ttk.Treeview, column_id: str, value: str) -> None: ...

    # ========================
    # GuiOperationsMixin が実装する
    # ========================
    @abstractmethod
    def _tree_label(self, tree: ttk.Treeview) -> str: ...

    @abstractmethod
    def _tree_cell_from_event(self, tree: ttk.Treeview, event: Any) -> tuple[str, str, str] | None: ...

    @abstractmethod
    def _sync_selected_tree_cell(self, tree: ttk.Treeview) -> None: ...

    @abstractmethod
    def _play_episode_file(self, item_id: str) -> None: ...

    # ========================
    # GuiDownloadsMixin が実装する
    # ========================
    @abstractmethod
    def _start_fetch_selected(self, _event: Any = None, silent: bool = False) -> str: ...

    @abstractmethod
    def _refresh_fetch_button_label(self) -> None: ...

    @abstractmethod
    def _enqueue_download(self, program: Program, episode: Episode) -> bool: ...

    # ========================
    # EpisodeGuiBrowser が実装する
    # ========================
    @abstractmethod
    def _start_fetch_programs(self, genre: str | None = None) -> None: ...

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
