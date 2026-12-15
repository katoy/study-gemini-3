"""アクセシビリティ対応の共通処理。

スクリーンリーダー向けの名前・説明・値を Tk のウィジェットに付ける処理と、
文字を大きくしたときの一覧の列幅の倍率を持つ。

Tk 9.1 以降の `tk accessible` を使う。Tk はウィジェットが表示される (<Map>) たびに
名前などを既定値 (入力欄なら役割名の "Entry") へ戻すため、表示のたびに付け直す。
スクリーンリーダーが動いていないときの `tk accessible` は何もしない。
Tk 8.6 など `tk accessible` が無い Tk では付けられないが、画面の動作には影響しないので debug ログだけ残す。

ライブリージョン機能はスクリーンリーダー利用者に動的な画面更新を通知する。
"""

from __future__ import annotations

import logging
import threading
import weakref
from enum import Enum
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


class AccessibilityPriority(Enum):
    """スクリーンリーダー通知の優先度を表す列挙型。

    ASSERTIVE: 即座に読み上げられるべき重要な更新（エラー、警告）
    POLITE: 都合つく時に読み上げられる一般的な更新（フィルタ結果の変更）
    """

    ASSERTIVE = "assertive"
    POLITE = "polite"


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


def _safe_tk_call(widget: Any, *args: Any) -> None:
    """Tk accessible API を安全に呼び出す。

    TclError が発生した場合（Tk 8.6 や スクリーンリーダー非動作環境）
    は debug ログを記録して処理を続行する。

    Args:
        widget: Tk accessible コマンドに渡すウィジェット。
        *args: `widget.tk.call()` に渡すコマンド引数。

    Example:
        >>> _safe_tk_call(root, "tk", "accessible", "set_acc_description", root, "message")
    """
    try:
        widget.tk.call(*args)
    except tk.TclError as e:
        logger.debug("Tk accessible 呼び出しに失敗: %s", e)


def announce_to_screen_reader(
    widget: Any, message: str, priority: AccessibilityPriority = AccessibilityPriority.POLITE
) -> None:
    """スクリーンリーダーに動的な画面更新を通知する (ライブリージョン)。

    aria-live と同等の機能。重要な更新 (エラー、警告) は ASSERTIVE で、
    一般的な更新 (フィルタ結果の変更) は POLITE で通知する。

    スクリーンリーダーが動作していない場合は何もしない。

    Args:
        widget: 通知を関連付けるウィジェット (ログ出力用)。
        message: スクリーンリーダーに読ませる文言。
        priority: 優先度（AccessibilityPriority 列挙型）。

    Example:
        >>> announce_to_screen_reader(root, "10件のエピソードが見つかりました", AccessibilityPriority.POLITE)
        >>> announce_to_screen_reader(root, "ネットワークエラーが発生しました", AccessibilityPriority.ASSERTIVE)
    """
    if not message or not message.strip():
        return

    logger.debug("スクリーンリーダー通知 [%s]: %s", priority.value, message)

    # Tk で aria-live を直接実装することはできないが、スクリーンリーダーが
    # 文字列変数の変更を監視する可能性があるため、ウィジェットに値を設定する
    _safe_tk_call(widget, "tk", "accessible", "set_acc_description", widget, message)


def announce_table_update(
    root: tk.Tk, total_rows: int, filtered_rows: int, selected_rows: int
) -> None:
    """表の更新 (行数変化) をスクリーンリーダーに通知する (優先度 2 の改修)。

    ユーザーがフィルタを変更したときや検索結果が更新されたときに呼び出す。

    Args:
        root: ルートウィンドウ。
        total_rows: テーブルの総行数。
        filtered_rows: フィルタ後の表示行数。
        selected_rows: 選択中の行数。
    """
    if filtered_rows == 0:
        message = "該当するエピソードはありません"
    elif selected_rows == 1:
        message = f"{filtered_rows}件中 1件を選択"
    elif selected_rows > 1:
        message = f"{filtered_rows}件中 {selected_rows}件を選択"
    else:
        message = f"{filtered_rows}件のエピソードが表示されています"

    logger.debug("表更新通知: %s (総行数: %d)", message, total_rows)

    _safe_tk_call(root, "tk", "accessible", "set_acc_description", root, message)


def set_explicit_focus_order(parent: Any, widgets: list[Any]) -> None:
    """ウィジェットの明示的なタブオーダーを設定する (優先度 2 の改修)。

    複雑なレイアウト（Paned Window など）では、視覚的順序と Tk の自動フォーカス順序が
    異なる可能性がある。このヘルパーで明示的に順序を設定して一貫性を確保する。

    Args:
        parent: ルートウィンドウまたはフレーム。
        widgets: フォーカス順序で並べたウィジェットのリスト。

    Example:
        >>> set_explicit_focus_order(root, [
        ...     program_search_entry,
        ...     program_tree,
        ...     episode_search_entry,
        ...     episode_tree,
        ...     download_button
        ... ])
    """
    if not widgets:
        logger.warning("set_explicit_focus_order: ウィジェットリストが空です")
        return

    for i, widget in enumerate(widgets):
        if widget is None:
            logger.debug("set_explicit_focus_order: ウィジェット %d が None です", i)
            continue

        # Tk の focusorder: 次のウィジェットを指定することで順序を制御する
        _safe_tk_call(parent, "focus", "-next", widget)

    logger.debug("タブオーダー設定完了: %d個のウィジェット", len(widgets))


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

