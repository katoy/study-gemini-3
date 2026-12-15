"""アクセシビリティ対応の共通処理。

スクリーンリーダー向けの名前・説明・値を Tk のウィジェットに付ける処理と、
文字を大きくしたときの一覧の列幅の倍率を持つ。

Tk 9.1 以降の `tk accessible` を使う。Tk はウィジェットが表示される (<Map>) たびに
名前などを既定値 (入力欄なら役割名の "Entry") へ戻すため、表示のたびに付け直す。
スクリーンリーダーが動いていないときの `tk accessible` は何もしない。
Tk 8.6 など `tk accessible` が無い Tk では付けられないが、画面の動作には影響しないので debug ログだけ残す。
"""

from __future__ import annotations

import logging
import weakref
from typing import Any

from ..config import DEFAULT_UI_FONT_SIZE_PT
from .toolkit import tk

logger = logging.getLogger(__name__)

# 一覧の固定幅の列は、この文字サイズ (pt) に合わせた幅で作っている
BASE_FONT_SIZE_PT = DEFAULT_UI_FONT_SIZE_PT

# ウィジェットごとに、付け直す `tk accessible` のサブコマンドと値を覚えておく
_PROPERTIES: weakref.WeakKeyDictionary[Any, dict[str, str]] = (
    weakref.WeakKeyDictionary()
)


def set_accessible_name(widget: Any, name: str) -> None:
    """読み上げで使う名前を付ける。

    Args:
        widget: 対象のウィジェット。
        name: 名前。例: "番組を検索"。
    """
    _set_property(widget, "set_acc_name", name)


def set_accessible_description(widget: Any, description: str) -> None:
    """名前の後に読まれる説明を付ける。

    Args:
        widget: 対象のウィジェット。
        description: 説明。例: エラーの文言。
    """
    _set_property(widget, "set_acc_description", description)


def set_accessible_value(widget: Any, value: str) -> None:
    """読み上げで使う値 (ラベルなら表示中の文言) を付ける。

    Args:
        widget: 対象のウィジェット。
        value: 値。
    """
    _set_property(widget, "set_acc_value", value)


def column_width_scale(font_size_pt: int) -> float:
    """文字サイズに合わせた、一覧の固定幅の列の倍率を返す (アクセシビリティレビュー B4)。

    文字の幅は文字サイズに比例するので、列幅も比例させる。既定より小さい文字では縮めない。

    Args:
        font_size_pt: 表示設定の文字サイズ (pt)。

    Returns:
        既定の列幅に掛ける倍率 (1.0 以上)。
    """
    return max(font_size_pt / BASE_FONT_SIZE_PT, 1.0)


def _set_property(widget: Any, command: str, value: str) -> None:
    """値を覚えて、表示中ならすぐに、そうでなければ次に表示されたときに付ける。"""
    properties = _PROPERTIES.get(widget)
    if properties is None:
        properties = {}
        _PROPERTIES[widget] = properties
        # ウィジェットのバインドは Tk のクラスバインドより先に動く。既定値に戻された後で付け直すため after_idle を使う
        widget.bind("<Map>", lambda _event: widget.after_idle(_apply, widget), add="+")
    properties[command] = value
    if widget.winfo_ismapped():
        _apply(widget)


def _apply(widget: Any) -> None:
    """覚えている名前などを `tk accessible` で付ける。"""
    for command, value in _PROPERTIES.get(widget, {}).items():
        try:
            widget.tk.call("tk", "accessible", command, widget, value)
        except tk.TclError as e:
            # Tk 8.6 など tk accessible が無い Tk や、破棄済みのウィジェット
            logger.debug("読み上げ用の %s を設定できません: %s", command, e)
            return
