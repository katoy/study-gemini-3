"""Download activity panel and its local presentation state."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..downloads import episode_key as _episode_key
from ..downloads import format_download_eta, format_download_percent
from ..types import Episode
from .accessibility import set_accessible_description, set_accessible_name
from .toolkit import tk, ttk

# 失敗理由ラベルの折り返し幅 (px)
REASON_WRAP_LENGTH = 640
# ジョブ行の上下余白 (px)
JOB_ROW_PAD_Y = 3
# ジョブ一覧の表示領域の初期高さ (px)。1 行約 39px x 3 件 (L7)
JOBS_CANVAS_HEIGHT = 120
# ダウンロードジョブが無いときの最小キャンバス高さ (px)
JOBS_CANVAS_EMPTY_HEIGHT = 36
# 初期表示でアクティビティパネルが右側ペインに占める高さの上限 (割合)
ACTIVITY_MAX_INITIAL_RATIO = 0.3
# ジョブ行の進捗バーの長さ (px)
JOB_PROGRESS_LENGTH = 120
# ジョブ行のタイトルに確保する最低文字数
JOB_TITLE_MIN_CHARS = 16


class ActivityView:
    """Own the download rows; callers supply only download cancellation."""

    def __init__(
        self,
        root: tk.Tk,
        parent: ttk.Panedwindow,
        progress_text_var: tk.StringVar,
        create_scrollable_frame: Callable[..., tuple[Any, Any, Any, Any]],
        on_cancel_one: Callable[[str], None],
        on_cancel_all: Callable[[], None] | None = None,
    ) -> None:
        self.root = root
        self.progress_text_var = progress_text_var
        self.on_cancel_one = on_cancel_one
        self.on_cancel_all = on_cancel_all
        self.rows: dict[str, dict[str, Any]] = {}

        activity = ttk.Frame(parent, style="Card.TFrame", padding=6)
        activity.columnconfigure(0, weight=1)
        activity.rowconfigure(1, weight=1)
        self.progress_label = ttk.Label(
            activity,
            textvariable=progress_text_var,
            anchor="w",
            style="CardMeta.TLabel",
        )
        self.progress_label.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self.cancel_all_button = ttk.Button(
            activity,
            text="すべて中止",
            command=self._handle_cancel_all,
            style="DownloadJobAction.TButton",
        )
        self.cancel_all_button.grid(
            row=0, column=1, sticky="e", padx=(0, 6), pady=(0, 4)
        )
        self.cancel_all_button.state(["disabled"])
        # 完了・失敗・中断した行をまとめて消す (F4)
        self.clear_finished_button = ttk.Button(
            activity,
            text="完了分をクリア",
            command=self.clear_finished,
            style="DownloadJobAction.TButton",
        )
        self.clear_finished_button.grid(row=0, column=2, sticky="e", pady=(0, 4))
        self.clear_finished_button.state(["disabled"])
        self.jobs_frame = ttk.Frame(activity, padding=2)
        self.jobs_frame.grid(row=1, column=0, columnspan=3, sticky="nsew")
        self.jobs_frame.columnconfigure(0, weight=1)
        self.jobs_frame.rowconfigure(0, weight=1)
        self.canvas, self.scrollbar, self.inner, self.window = create_scrollable_frame(
            self.jobs_frame, "CardInner.TFrame"
        )
        # ジョブが無い間は最小限の高さにして一覧領域を広く確保し、開始時に拡張する
        self.canvas.configure(height=JOBS_CANVAS_EMPTY_HEIGHT)
        self.empty_label = ttk.Label(
            self.inner,
            text="実行中のダウンロードはありません。",
            style="CardMeta.TLabel",
        )
        self.empty_label.grid(row=0, column=0, sticky="w")
        parent.add(activity, weight=1)
        self.frame = activity
        self.parent = parent
        # 初回のレイアウト確定時に一度だけ仕切り位置を決める (L7)
        self._initial_sash_bind_id: str | None = parent.bind(
            "<Configure>", self._set_initial_sash, add="+"
        )

    def _set_initial_sash(self, _event=None) -> None:
        """ジョブ 3 件分の高さを目安に、右側ペインの仕切り位置を一度だけ設定する。"""
        total = self.parent.winfo_height()
        if total <= 1:
            return
        if self._initial_sash_bind_id is not None:
            self.parent.unbind("<Configure>", self._initial_sash_bind_id)
            self._initial_sash_bind_id = None
        target = min(
            self.frame.winfo_reqheight(), int(total * ACTIVITY_MAX_INITIAL_RATIO)
        )
        self.parent.sashpos(0, total - target)

    def update_progress(
        self,
        episode_key: str,
        *,
        percent: float | None = None,
        eta: str | None = None,
        status_text: str | None = None,
    ) -> None:
        def update() -> None:
            row = self.rows.get(episode_key)
            if row is None or row["state"] != "running":
                return
            if percent is not None:
                row["percent_var"].set(format_download_percent(percent))
                row["progress"].stop()
                row["progress"].configure(
                    mode="determinate", maximum=100, value=min(max(percent, 0.0), 100.0)
                )
                row["progress_meta_var"].set(
                    f"{row['percent_var'].get()} / {format_download_eta(eta)}"
                )
            elif eta is not None:
                row["progress_meta_var"].set(
                    f"{row['percent_var'].get()} / {format_download_eta(eta)}"
                )
            if status_text is not None:
                row["status_var"].set(status_text)

        self.root.after(0, update)

    def add(self, episode: Episode) -> None:
        episode_key = _episode_key(episode)
        if episode_key in self.rows:
            return
        widgets = self._create_job_widgets(episode, episode_key)
        self.rows[episode_key] = {"state": "running", **widgets}
        self._reflow(auto_scroll=True)
        # 行を追加したら「実行中: N」も更新する (G11)
        self._update_summary()

    def finish(
        self,
        episode_key: str,
        status: str,
        on_retry: Callable[[], None] | None = None,
        reason: str | None = None,
    ) -> None:
        """行を終了状態にする。on_retry で「再試行」ボタン、reason で失敗理由を表示する (F4)。"""
        row = self.rows.get(episode_key)
        if row is None:
            return
        title = row["title"]
        row["state"] = "done"
        row["status_var"].set(status)
        row["progress"].stop()
        if status == "完了":
            row["progress"].configure(value=100)
            row["percent_var"].set("100%")
        if reason:
            row["reason_var"].set(f"失敗理由: {reason}")
            row["reason_label"].grid()
        if on_retry is not None:
            # 失敗・中断した行はその場でやり直せるようにする (行の削除は「完了分をクリア」で行う)
            row["action_button"].configure(text="再試行", command=on_retry)
            set_accessible_name(row["action_button"], f"{title} を再試行")
        else:
            row["action_button"].configure(
                text="削除", command=lambda: self.remove(episode_key)
            )
            set_accessible_name(row["action_button"], f"{title} を一覧から削除")
        # 状態と失敗理由をボタンの説明にして、Tab で移ったときに読まれるようにする (アクセシビリティレビュー B5)
        set_accessible_description(
            row["action_button"], f"{status} {reason}" if reason else status
        )
        self._update_summary()

    def remove(self, episode_key: str) -> None:
        row = self.rows.pop(episode_key, None)
        if row:
            row["frame"].destroy()
            self._reflow()
            self._update_summary()

    def clear_finished(self) -> None:
        """実行中以外の行をすべて削除する。"""
        for episode_key in [
            key for key, row in self.rows.items() if row["state"] != "running"
        ]:
            self.rows.pop(episode_key)["frame"].destroy()
        self._reflow()
        self._update_summary()

    def reset(self, episode_key: str) -> None:
        if episode_key in self.rows:
            self.remove(episode_key)

    def is_running(self, episode_key: str) -> bool:
        """指定したエピソードのジョブ行が実行中なら True を返す。

        Args:
            episode_key: エピソードのキー。

        Returns:
            行があり、実行中なら True。
        """
        row = self.rows.get(episode_key)
        return row is not None and row["state"] == "running"

    def has_running(self) -> bool:
        """実行中のジョブ行が 1 つでもあれば True を返す。"""
        return any(row["state"] == "running" for row in self.rows.values())

    def _handle_cancel_all(self) -> None:
        if self.on_cancel_all is not None:
            self.on_cancel_all()

    def _update_summary(self) -> None:
        active = sum(row["state"] == "running" for row in self.rows.values())
        total = len(self.rows)
        self.progress_text_var.set(
            "ダウンロードジョブはありません"
            if not total
            else f"実行中: {active} / 全体: {total}"
        )
        if hasattr(self, "cancel_all_button"):
            self.cancel_all_button.state(["!disabled"] if active > 0 else ["disabled"])
        self.clear_finished_button.state(
            ["!disabled"] if total > active else ["disabled"]
        )

    def _reflow(self, *, auto_scroll: bool = False) -> None:
        self.canvas.configure(
            height=JOBS_CANVAS_HEIGHT if self.rows else JOBS_CANVAS_EMPTY_HEIGHT
        )
        for index, row in enumerate(self.rows.values()):
            row["frame"].grid(row=index, column=0, sticky="ew", padx=5, pady=2)
        self.root.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        if auto_scroll:
            self.canvas.yview_moveto(1.0)

    def _scroll_into_view(self, frame: Any) -> None:
        """Tab で移ったジョブ行が隠れていたら、見える位置までスクロールする (アクセシビリティレビュー B7)。"""
        total = self.inner.winfo_height()
        if total <= 0:
            return
        top = frame.winfo_y()
        bottom = top + frame.winfo_height()
        view_top, view_bottom = (fraction * total for fraction in self.canvas.yview())
        if top < view_top:
            self.canvas.yview_moveto(top / total)
        elif bottom > view_bottom:
            self.canvas.yview_moveto((bottom - (view_bottom - view_top)) / total)

    def _create_job_widgets(self, episode: Episode, episode_key: str) -> dict[str, Any]:
        # 初期高さでも 3 件程度見えるよう、1 ジョブを 1 行にまとめる (L7)
        frame = ttk.Frame(self.inner, style="Card.TFrame")
        frame.columnconfigure(0, weight=1)
        title = episode.display_title or episode.title
        # 長いタイトルは右端で切れる。最低限の文字数分の幅は確保する
        ttk.Label(
            frame, text=title, style="Bold.TLabel", width=JOB_TITLE_MIN_CHARS
        ).grid(row=0, column=0, sticky="ew", padx=(10, 6), pady=JOB_ROW_PAD_Y)
        progress = ttk.Progressbar(
            frame, mode="indeterminate", length=JOB_PROGRESS_LENGTH
        )
        progress.grid(row=0, column=1, sticky="ew", padx=6, pady=JOB_ROW_PAD_Y)
        progress.start(10)
        set_accessible_name(progress, f"{title} の進捗")
        percent_var = tk.StringVar(value="--%")
        progress_meta_var = tk.StringVar(value="--% / 残り --:--")
        # 文字サイズの設定に従うスタイルを使う (アクセシビリティレビュー B4)
        ttk.Label(
            frame,
            textvariable=progress_meta_var,
            style="JobMeta.TLabel",
            width=18,
            anchor="e",
        ).grid(row=0, column=2, sticky="e", padx=6, pady=JOB_ROW_PAD_Y)
        status_var = tk.StringVar(value="準備中...")
        ttk.Label(
            frame, textvariable=status_var, style="JobMeta.TLabel", width=10, anchor="e"
        ).grid(row=0, column=3, sticky="e", padx=6, pady=JOB_ROW_PAD_Y)
        action_button = ttk.Button(
            frame,
            text="中止",
            command=lambda: self.on_cancel_one(episode_key),
            width=8,
            style="DownloadJobAction.TButton",
        )
        action_button.grid(row=0, column=4, padx=(6, 10), pady=JOB_ROW_PAD_Y)
        # 全行で同じ「中止」にならないよう、読み上げ用の名前に回のタイトルを入れる (アクセシビリティレビュー B2)
        set_accessible_name(action_button, f"{title} を中止")
        action_button.bind(
            "<FocusIn>", lambda _event: self._scroll_into_view(frame), add="+"
        )
        # 失敗理由は失敗時だけ表示する (F4)
        reason_var = tk.StringVar(value="")
        reason_label = ttk.Label(
            frame,
            textvariable=reason_var,
            style="CardMeta.TLabel",
            wraplength=REASON_WRAP_LENGTH,
            justify="left",
        )
        reason_label.grid(
            row=1, column=0, columnspan=5, sticky="w", padx=10, pady=(0, JOB_ROW_PAD_Y)
        )
        reason_label.grid_remove()
        return {
            "frame": frame,
            "title": title,
            "status_var": status_var,
            "progress": progress,
            "percent_var": percent_var,
            "progress_meta_var": progress_meta_var,
            "action_button": action_button,
            "reason_var": reason_var,
            "reason_label": reason_label,
        }
