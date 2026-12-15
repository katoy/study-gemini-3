"""表示設定 (テーマと文字サイズ) の状態。画面に出している値と保存済みの値を 1 か所で持つ。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ..config import DEFAULT_UI_FONT_SIZE_PT, DEFAULT_UI_THEME


def coerce_font_size(value: object) -> int:
    """設定ファイルの文字サイズを整数にする。数値として読めない型なら既定値を返す。

    Args:
        value: 設定ファイルの値。

    Returns:
        文字サイズ (pt)。
    """
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, int | str):
        return int(value)
    return DEFAULT_UI_FONT_SIZE_PT


@dataclass
class UiSettingsModel:
    """表示設定の、画面に出している値・保存済みの値・未保存の変更の有無。

    Attributes:
        theme: 画面に出しているテーマ。
        font_size: 画面に出している文字サイズ (pt)。
        saved_theme: 設定ファイルに保存されているテーマ。保存されていなければ None。
        saved_font_size: 設定ファイルに保存されている文字サイズ。保存されていなければ None。
        dirty: 保存していない変更があれば True。値を変えたときに、保存済みの値と比べて決める。
    """

    theme: str
    font_size: int
    saved_theme: str | None = None
    saved_font_size: int | None = None
    dirty: bool = False

    @classmethod
    def from_settings(cls, settings: Mapping[str, object]) -> UiSettingsModel:
        """設定ファイルから読んだ設定で作る。保存されていない値は既定値で表示する。

        Args:
            settings: load_ui_settings が返した設定。

        Returns:
            未保存の変更が無い状態の UiSettingsModel。
        """
        raw_theme = settings.get("theme")
        raw_font_size = settings.get("font_size_pt")
        saved_theme = None if raw_theme is None else str(raw_theme)
        saved_font_size = (
            None if raw_font_size is None else coerce_font_size(raw_font_size)
        )
        return cls(
            theme=DEFAULT_UI_THEME if saved_theme is None else saved_theme,
            font_size=(
                DEFAULT_UI_FONT_SIZE_PT if saved_font_size is None else saved_font_size
            ),
            saved_theme=saved_theme,
            saved_font_size=saved_font_size,
        )

    def set_theme(self, theme: str) -> None:
        """テーマを変え、未保存の変更の有無を決め直す。"""
        self.theme = theme
        self._update_dirty()

    def set_font_size(self, font_size: int) -> None:
        """文字サイズを変え、未保存の変更の有無を決め直す。"""
        self.font_size = font_size
        self._update_dirty()

    def _update_dirty(self) -> None:
        """保存済みの値と違えば未保存の変更ありにする。保存済みの値が無ければ常に変更あり。"""
        self.dirty = (
            self.theme != self.saved_theme or self.font_size != self.saved_font_size
        )

    def mark_saved(self) -> None:
        """画面に出している値を保存済みにする。"""
        self.saved_theme = self.theme
        self.saved_font_size = self.font_size
        self.dirty = False

    def discard(self) -> None:
        """保存していない変更を捨て、保存済みの値 (無ければ既定値) に戻す。"""
        self.theme = DEFAULT_UI_THEME if self.saved_theme is None else self.saved_theme
        self.font_size = (
            DEFAULT_UI_FONT_SIZE_PT
            if self.saved_font_size is None
            else self.saved_font_size
        )
        self.dirty = False

    def persisted_values(self) -> tuple[str, int]:
        """設定ファイルに書くべきテーマと文字サイズを返す。保存済みの値が無ければ画面の値を使う。

        検索履歴だけを保存するときに、保存していない表示設定を書き込まないために使う (G8)。

        Returns:
            (テーマ, 文字サイズ)。
        """
        theme = self.theme if self.saved_theme is None else self.saved_theme
        font_size = (
            self.font_size if self.saved_font_size is None else self.saved_font_size
        )
        return theme, font_size
