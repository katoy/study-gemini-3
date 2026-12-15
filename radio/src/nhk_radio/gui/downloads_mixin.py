"""ダウンロードの開始・中断と、進み具合をアクティビティ欄に出す処理。実際のダウンロードは DownloadManager が行う。"""

import queue

from ..downloads import episode_key as _episode_key
from ..downloads import program_output_dir
from ..types import Episode, Program
from .list_queries import program_key
from .protocols import MixinBase
from .toolkit import messagebox

# ダウンロード結果を待つポーリング間隔 (ms)。同時に走る数が多いときは短くして応答性を上げる
DOWNLOAD_POLL_INTERVAL_MS = 100
DOWNLOAD_POLL_FAST_INTERVAL_MS = 50
# ポーリング間隔を短くする、同時ダウンロード数の下限
DOWNLOAD_POLL_FAST_THRESHOLD = 3


class GuiDownloadsMixin(MixinBase):
    """Delegates download logic to DownloadManager and handles UI updates."""

    def _update_download_row_progress(
        self,
        episode_key: str,
        *,
        percent: float | None = None,
        eta: str | None = None,
        status_text: str | None = None,
    ):
        self.activity_view.update_progress(
            episode_key, percent=percent, eta=eta, status_text=status_text
        )

    def _start_download_selected(self, _event=None):
        """UI event handler for Download button."""
        # マウスのダブルクリックが「保存」列 (saved: #1) で発生した場合はダウンロード処理を行わず終了 (G9)
        # キー操作 (<Return> 等) の場合はマウス座標に影響されないようスキップする
        is_mouse_click = _event is not None and (
            getattr(_event, "num", None) == 1 or not getattr(_event, "keysym", None)
        )
        if is_mouse_click:
            cell = self._tree_cell_from_event(self.episode_tree, _event)
            if cell and cell[1] == "#1":
                return "break"

        from ..downloads import find_episode_downloaded_path

        if self.displayed_program is None:
            return "break"

        selected_items = self.episode_tree.selection()
        if not selected_items:
            self.status_var.set("ダウンロードするエピソードを選択してください。")
            return "break"

        selected = [
            self.episode_view.episodes_by_item[iid]
            for iid in selected_items
            if iid in self.episode_view.episodes_by_item
        ]
        if not selected:
            return "break"

        program = self.displayed_program

        # 既に保存済みのエピソードをチェック
        existing_episodes = []
        for episode in selected:
            path = find_episode_downloaded_path(
                self.output_dir, program, episode, audio_only=self.audio_only
            )
            if path is not None:
                existing_episodes.append((episode, path))

        # 上書き確認
        if existing_episodes:
            episode_names = "\n".join(
                f"  • {ep.display_title or ep.title}" for ep, _ in existing_episodes
            )
            if not messagebox.askyesno(
                "ファイルが既に存在します",
                f"以下のエピソードは既に保存済みです。\n上書きしてダウンロードしますか？\n\n{episode_names}",
                parent=self.root,
            ):
                return "break"
            # 注意: 事前の unlink は行わない。yt-dlp の --force-overwrites により安全に上書きされるため、
            # ダウンロード失敗時に元ファイルを失うことを防止する (G4)
        elif _event is not None and not messagebox.askyesno(
            "ダウンロードの確認",
            f"選択した {len(selected)} 件のエピソードをダウンロードしますか？",
            parent=self.root,
        ):
            # ダブルクリック / Enter による誤操作での即 DL を防ぐ (H3)
            return "break"

        # すでに実行中の回は飛ばす
        new_jobs_count = sum(
            self._enqueue_download(program, episode) for episode in selected
        )

        if new_jobs_count > 0:
            self.status_var.set(
                f"「{program.display_title or program.title}」のダウンロードを開始しました ({new_jobs_count} 件)。"
            )
        else:
            self.status_var.set("選択したエピソードはすでにダウンロード中です。")

        return "break"

    def _on_cancel_all(self):
        self.download_manager.cancel_all()
        self.status_var.set("すべてのダウンロードを中断しています...")

    def _on_cancel_one(self, episode_key: str):
        self.download_manager.cancel_download(episode_key)
        self.status_var.set("ダウンロードを中断しています...")

    def _poll_download_result(self):
        if not self.download_polling:
            return

        while True:
            try:
                event = self.download_result_queue.get_nowait()
            except queue.Empty:
                break

            kind, episode_key, program, episode, data = event

            if kind == "progress":
                percent, eta, status_text = data
                self._update_download_row_progress(
                    episode_key, percent=percent, eta=eta, status_text=status_text
                )
                continue

            if kind == "done_one":
                self._finish_download_row(episode_key, "完了")
                self.status_var.set(
                    f"ダウンロード完了: {episode.display_title or episode.title}"
                )
                self.episode_message_var.set(
                    f"保存先: {program_output_dir(self.output_dir, program)}"
                )
                displayed = self.displayed_program
                if displayed is not None and program_key(displayed) == program_key(
                    program
                ):
                    self._refresh_downloaded_column()
            elif kind == "failed_one":
                # data には失敗理由 (str) が入る。理由が取れない場合は None (F4)
                reason = data if isinstance(data, str) and data else None
                self._finish_download_row(episode_key, "失敗", program, episode, reason)
                title = episode.display_title or episode.title
                self.status_var.set(
                    f"ダウンロード失敗: {title}" + (f" ({reason})" if reason else "")
                )
            elif kind == "cancelled_one":
                self._finish_download_row(episode_key, "中断", program, episode)
                self.status_var.set(
                    f"ダウンロードを中断しました: {episode.display_title or episode.title}"
                )

        if self.download_manager.is_active() or not self.download_result_queue.empty():
            # アクティブなダウンロード数に基づいて動的にポーリング間隔を調整（複数ジョブでの応答性 vs CPU 使用率）
            if self.download_manager.active_count() >= DOWNLOAD_POLL_FAST_THRESHOLD:
                poll_interval = DOWNLOAD_POLL_FAST_INTERVAL_MS
            else:
                poll_interval = DOWNLOAD_POLL_INTERVAL_MS
            self.root.after(poll_interval, self._poll_download_result)
        else:
            self.download_polling = False

    def _add_download_row(self, program: Program, episode: Episode):
        self.activity_view.add(episode)

    def _finish_download_row(
        self,
        episode_key: str,
        status: str,
        program: Program | None = None,
        episode: Episode | None = None,
        reason: str | None = None,
    ):
        on_retry = None
        if program is not None and episode is not None:
            on_retry = lambda: self._retry_download(program, episode)  # noqa: E731
        self.activity_view.finish(episode_key, status, on_retry, reason)

    def _retry_download(self, program: Program, episode: Episode):
        """失敗・中断したダウンロードを同じ番組・エピソードでやり直す (F4)。"""
        if self._enqueue_download(program, episode):
            self.status_var.set(
                f"再試行しています: {episode.display_title or episode.title}"
            )

    def _enqueue_download(self, program: Program, episode: Episode) -> bool:
        """実行中でなければ、ジョブ行を作り直してダウンロードを始め、結果のポーリングを始める。

        Args:
            program: エピソードの番組。
            episode: ダウンロードするエピソード。

        Returns:
            ダウンロードを始めたら True。すでに実行中なら False。
        """
        episode_key = _episode_key(episode)
        if self.activity_view.is_running(episode_key):
            return False
        self._reset_download_row(episode_key)
        self._add_download_row(program, episode)
        self.download_manager.start_download(program, episode)
        self._ensure_download_polling()
        return True

    def _ensure_download_polling(self) -> None:
        """ダウンロード結果のポーリングが止まっていれば始める。"""
        if not self.download_polling:
            self.download_polling = True
            self.root.after(DOWNLOAD_POLL_INTERVAL_MS, self._poll_download_result)

    def _reset_download_row(self, episode_key: str):
        self.activity_view.reset(episode_key)


__all__ = ["GuiDownloadsMixin"]
