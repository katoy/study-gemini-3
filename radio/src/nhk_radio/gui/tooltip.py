"""ウィジェットの補足説明を出すツールチップ。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from .accessibility import set_accessible_description
from .theme_manager import ThemeManager
from .toolkit import tk

# ツールチップをマウスポインタから右下にずらす量 (px)
TOOLTIP_OFFSET_X = 14
TOOLTIP_OFFSET_Y = 18


class Tooltip:
    """ツールチップを 1 つだけ出し、マウスの移動やフォーカスに合わせて動かす・消す。"""

    def __init__(self, root: tk.Tk, theme_manager: ThemeManager) -> None:
        """ツールチップを出していない状態で作る。

        Args:
            root: メインウィンドウ。
            theme_manager: 配色と文字の設定を持つ ThemeManager。出すときの値を使う。
        """
        self.root = root
        self._theme_manager = theme_manager
        self.window: tk.Toplevel | None = None
        self.label: tk.Label | None = None

    def bind(self, widget: Any, text: str) -> None:
        """マウスが乗ったときとフォーカスを受けたときに、ツールチップを出すようにする。

        Args:
            widget: ツールチップを付けるウィジェット。
            text: 出す文言。読み上げでは説明として読ませる。
        """
        widget.bind("<Enter>", lambda event: self.show(event, text), add="+")
        widget.bind("<Motion>", self.move, add="+")
        widget.bind("<Leave>", lambda _event: self.hide(), add="+")
        widget.bind("<ButtonPress>", lambda _event: self.hide(), add="+")
        # キーボードでも見られるよう、フォーカス時にも出す。読み上げでは説明として読ませる (アクセシビリティレビュー C2)
        widget.bind("<FocusIn>", lambda _event: self.show_below(widget, text), add="+")
        widget.bind("<FocusOut>", lambda _event: self.hide(), add="+")
        set_accessible_description(widget, text)

    def is_visible(self) -> bool:
        """ツールチップを出していれば True を返す。"""
        return self.window is not None and bool(self.window.winfo_exists())

    def show_below(self, widget: Any, text: str) -> None:
        """フォーカスを受けたウィジェットの左下にツールチップを出す。"""
        position = SimpleNamespace(
            x_root=widget.winfo_rootx(),
            y_root=widget.winfo_rooty() + widget.winfo_height(),
        )
        self.show(position, text)

    def show(self, event: Any, text: str) -> None:
        """イベントの位置の右下にツールチップを出す。

        Args:
            event: x_root と y_root を持つイベント。
            text: 出す文言。
        """
        # マウスが動くたびに作り直さないよう、同じ文言なら位置だけ動かす (G12)
        if (
            self.is_visible()
            and self.label is not None
            and self.label.cget("text") == text
        ):
            self.move(event)
            return
        self.hide()
        tooltip = tk.Toplevel(self.root)
        tooltip.wm_overrideredirect(True)

        palette = self._theme_manager.palette
        label = tk.Label(
            tooltip,
            text=text,
            background=palette["accent_soft"],
            foreground=palette["text"],
            relief="solid",
            borderwidth=1,
            padx=8,
            pady=4,
            font=self._theme_manager.font_profile["ui_small"],
        )
        label.pack()
        self.window = tooltip
        self.label = label
        self.move(event)

    def move(self, event: Any) -> None:
        """出しているツールチップをイベントの位置の右下へ動かす。"""
        if self.window is None or not self.window.winfo_exists():
            return
        x = event.x_root + TOOLTIP_OFFSET_X
        y = event.y_root + TOOLTIP_OFFSET_Y
        self.window.geometry(f"+{x}+{y}")

    def hide(self) -> None:
        """ツールチップを消す。"""
        if self.window is not None and self.window.winfo_exists():
            self.window.destroy()
        self.window = None
        self.label = None
