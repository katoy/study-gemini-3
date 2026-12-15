"""キーボードショートカットの一覧。

ステータスバーのヒントとヘルプ本文の両方をここから作り、二重管理を避ける。
キーの割り当て (bind) は build.py、browser.py、program_view.py、episode_view.py にある。
ここを変えたらそちらも合わせる。
1 文字のキーは、誤操作を防ぐため一覧にフォーカスがあるときだけ効く (アクセシビリティレビュー B1)。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Shortcut:
    """1 つのショートカット。

    Attributes:
        keys: キーの表記。複数あれば `/` でつないで表示する。
        description: ヘルプ本文に載せる説明。
        hint: ステータスバーに載せる短い説明。None なら載せない。
    """

    keys: tuple[str, ...]
    description: str
    hint: str | None = None


SHORTCUTS: tuple[Shortcut, ...] = (
    Shortcut(
        ("Ctrl/Cmd + F",),
        "番組検索欄（説明書表示中は説明書検索欄）へフォーカス",
        "番組検索",
    ),
    Shortcut(("Ctrl/Cmd + L",), "エピソード検索欄へフォーカス", "エピソード検索"),
    Shortcut(("F",), "番組一覧で: 選択番組のエピソード一覧を取得", "一覧取得"),
    Shortcut(("D",), "エピソード一覧で: 選択エピソードをダウンロード", "DL"),
    Shortcut(("B",), "番組一覧で: 選択番組のお気に入り登録 / 解除"),
    Shortcut(("U",), "エピソード一覧で: 表示中の未保存エピソードをすべて選択"),
    Shortcut(
        ("S",),
        "一覧で: 選択セルの列（未選択なら先頭の列）で並べ替え。もう一度押すと逆順",
    ),
    Shortcut(("← / →",), "一覧で: 選択セルの列を移動し、値を選択セル欄に表示"),
    Shortcut(
        ("Shift + F10", "メニューキー"),
        "エピソード一覧で: 右クリックメニュー（再生・ファイル削除など）を開く",
    ),
    Shortcut(
        ("F1", "?"),
        "この使い方説明書 / ヘルプを開く（`?` は一覧にフォーカスがあるとき）",
        "ヘルプ",
    ),
    Shortcut(
        ("Esc",),
        "ツールチップを閉じる / 説明書検索クリアまたは説明書を閉じる / 表示設定を閉じる / 検索欄をクリア",
    ),
    Shortcut(("Ctrl/Cmd + C",), "選択セルの値をクリップボードにコピー"),
)

# ステータスバーのヒントで項目の間に入れる区切り
_HINT_SEPARATOR = "  "


def render_help_line(shortcut: Shortcut) -> str:
    """ヘルプ本文 (Markdown) の 1 行を作る。

    Args:
        shortcut: 対象のショートカット。

    Returns:
        `- `F1` / `?`: 説明` の形の行。
    """
    keys = " / ".join(f"`{key}`" for key in shortcut.keys)
    return f"- {keys}: {shortcut.description}"


def render_help_list() -> str:
    """ヘルプ本文に入れるショートカットの一覧 (Markdown) を作る。"""
    return "\n".join(render_help_line(shortcut) for shortcut in SHORTCUTS)


def render_status_hint() -> str:
    """ステータスバーのヒントを作る。キーの表記からは空白を除いて短くする。"""
    items = [
        " / ".join(key.replace(" ", "") for key in shortcut.keys) + f": {shortcut.hint}"
        for shortcut in SHORTCUTS
        if shortcut.hint is not None
    ]
    return _HINT_SEPARATOR.join(items)
