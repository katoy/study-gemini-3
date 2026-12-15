"""番組一覧とエピソード一覧の取得、取得中の表示、キャッシュの全削除。"""

from __future__ import annotations

import queue
import threading
from typing import Any

from ..cache import clear_all_cache
from ..types import Episode, Program
from .list_queries import program_key
from .protocols import MixinBase
from .toolkit import messagebox

# 番組一覧の取得結果を待つポーリング間隔 (ms)
PROGRAM_FETCH_POLL_INTERVAL_MS = 100
# エピソード一覧の取得結果を待つポーリング間隔 (ms)
FETCH_POLL_INTERVAL_MS = 50


class GuiFetchMixin(MixinBase):
    """DataManager に取得を頼み、結果をポーリングで受け取って画面に反映する。"""

    # ========================
    # DataManager からの結果の受け渡し
    # ========================
    def _on_data_manager_programs(
        self, programs: list[Program], error: str | None
    ) -> None:
        """番組一覧の取得結果を UI スレッド向けのキューに入れる。"""
        self.program_fetch_queue.put((programs, error))

    def _on_data_manager_episodes(
        self, program: Program, episodes: list[Episode], source: str, error: str | None
    ) -> None:
        """エピソード一覧の取得結果を UI スレッド向けのキューに入れる。"""
        if self.fetch_result_queue:
            self.fetch_result_queue.put((program, episodes, source, error))

    # ========================
    # 取得中の表示
    # ========================
    def _update_fetch_button_state(self) -> None:
        """取得中か番組を選んでいなければ「一覧を取得」を押せなくする。"""
        if self.loading or self._selected_program() is None:
            self.episode_view.fetch_button.state(["disabled"])
        else:
            self.episode_view.fetch_button.state(["!disabled"])

    def _set_loading(self, loading: bool) -> None:
        """取得中かどうかを切り替え、ボタンの表示を合わせる。"""
        self.loading = loading
        self._update_fetch_button_state()
        if loading:
            self.fetch_button_var.set("取得中...")
        else:
            self._refresh_fetch_button_label()

    def _refresh_fetch_button_label(self) -> None:
        """選択中の番組を取得済みなら「再取得」、未取得なら「一覧を取得」と表示する (L5)。"""
        if self.loading:
            return
        program = self._selected_program()
        fetched = program is not None and program_key(program) in self.episodes_cache
        self.fetch_button_var.set("再取得" if fetched else "一覧を取得")

    def _show_error_banner(self, message: str) -> None:
        self.episode_view.show_error(message)

    def _hide_error_banner(self) -> None:
        self.episode_view.hide_error()

    # ========================
    # 番組一覧
    # ========================
    def _start_fetch_programs(self, genre: str | None = None) -> None:
        """番組一覧をバックグラウンドで取得する。"""
        if self.loading:
            return

        self.program_fetch_queue = queue.Queue()
        self.status_var.set("番組一覧を読み込み中...")
        self._set_loading(True)
        self.data_manager.start_fetch_programs(genre)
        self.root.after(PROGRAM_FETCH_POLL_INTERVAL_MS, self._poll_fetch_programs)

    def _poll_fetch_programs(self) -> None:
        try:
            res = self.program_fetch_queue.get_nowait()
            self._finish_fetch_programs(*res)
        except queue.Empty:
            if self.loading:
                self.root.after(
                    PROGRAM_FETCH_POLL_INTERVAL_MS, self._poll_fetch_programs
                )

    def _finish_fetch_programs(
        self, programs: list[Program], error: str | None
    ) -> None:
        self._set_loading(False)
        if error:
            self.status_var.set(f"取得失敗: {error}")
        else:
            self.programs = programs
            self.filtered_programs = list(programs)
            self.program_order_map = {
                self._program_key(p): i for i, p in enumerate(programs, 1)
            }
            self._apply_program_filters()
            self.status_var.set("読み込み完了")

    # ========================
    # エピソード一覧
    # ========================
    def _start_fetch_selected(self, _event: Any = None, silent: bool = False) -> str:
        """選択中の番組のエピソード一覧をバックグラウンドで取得する。"""
        if self.loading:
            return "break"

        program = self._selected_program()
        if program is None:
            return "break"

        if not silent:
            title = program.display_title or program.title
            self.status_var.set(f"「{title}」のエピソード一覧を取得中...")
            self.episode_message_var.set("取得中...")
            self._update_program_overview(program, None, "取得中")

        self._set_loading(True)
        self.data_manager.start_fetch_episodes(program)
        self.root.after(FETCH_POLL_INTERVAL_MS, self._poll_fetch_result)
        return "break"

    def _poll_fetch_result(self) -> None:
        if self.fetch_result_queue is None:
            return

        try:
            program, episodes, source, error = self.fetch_result_queue.get_nowait()
        except queue.Empty:
            if self.loading:
                self.root.after(FETCH_POLL_INTERVAL_MS, self._poll_fetch_result)
            return

        self._finish_fetch(program, episodes, source, error)

    def _finish_fetch(
        self, program: Program, episodes: list[Episode], source: str, error: str | None
    ) -> None:
        self._set_loading(False)
        title = program.display_title or program.title
        if self.selected_program_key != self._program_key(program):
            # 取得中に別番組へ切り替えた場合は、選択中の番組の表示を上書きしない (H1)
            if error is None:
                self.data_manager.store_episodes(program, episodes)
                self.status_var.set(
                    f"「{title}」の一覧取得が完了しました (表示は選択中の番組のまま)。"
                )
            else:
                self.status_var.set(f"「{title}」の取得失敗: {error}")
        elif error is not None:
            # エラー時はキャッシュに空リストを書き込まない
            # （期限切れキャッシュが再利用できるようにするため）
            self.status_var.set(f"取得失敗: {error}")
            self._show_error_banner(f"取得に失敗しました: {error}")
            fallback = self._cached_episodes_for(program)
            if fallback:
                self._update_program_overview(program, fallback, "キャッシュ表示")
                self._show_episodes(
                    program,
                    fallback,
                    message=f"最新取得に失敗したためキャッシュを表示中 ({len(fallback)} 件)",
                )
            else:
                self._update_program_overview(program, None, "取得失敗")
                self._show_episodes(
                    program, [], message="一覧は未取得です。取得に失敗しました。"
                )
        else:
            self.data_manager.store_episodes(program, episodes)
            source_label = {"stale-cache": "期限切れキャッシュ"}.get(source, "最新取得")
            # 直前の操作結果を空文字で消さず、取得結果を表示する (M7)
            self.status_var.set(
                f"「{title}」のエピソード一覧を表示しました ({len(episodes)} 件)。"
            )
            self._hide_error_banner()
            self._update_program_overview(program, episodes, source_label)
            self._show_episodes(
                program,
                episodes,
                message=f"{source_label}で {len(episodes)} 件を表示中",
            )
            if episodes:
                self.episode_tree.focus_set()

        self._refresh_fetch_button_label()

    # ========================
    # キャッシュの全削除
    # ========================
    def _clear_cache(self) -> None:
        """確認のうえ、番組一覧とエピソード一覧のキャッシュをバックグラウンドで全削除する。"""
        if self.loading:
            return
        if not messagebox.askyesno(
            "キャッシュを全削除",
            "番組一覧とエピソード一覧のキャッシュをすべて削除しますか？\n(保存済みの音声ファイルは削除されません)",
            parent=self._settings_dialog_parent(),
        ):
            return
        self.status_var.set("キャッシュを削除中...")
        self._set_loading(True)

        def _worker() -> None:
            try:
                # メモリ上の状態は UI スレッドの _on_cache_cleared_success で消す (G16)
                clear_all_cache()
                self.root.after(0, self._on_cache_cleared_success)
            except Exception as e:
                message = str(e)
                self.root.after(0, lambda: self._on_cache_cleared_error(message))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_cache_cleared_success(self) -> None:
        self._set_loading(False)
        self.status_var.set("キャッシュを削除しました。")
        self._reset_ui_state_after_cache_clear()

    def _on_cache_cleared_error(self, error: str) -> None:
        self._set_loading(False)
        self.status_var.set(f"キャッシュ削除失敗: {error}")


__all__ = ["GuiFetchMixin"]
