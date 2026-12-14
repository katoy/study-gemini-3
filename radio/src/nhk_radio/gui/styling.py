"""UI Styling and Theme management for EpisodeGuiBrowser."""

import logging

from ..config import UI_FONT_SIZE_MAX_PT, UI_FONT_SIZE_MIN_PT
from .protocols import MixinBase
from .settings_view import THEME_LABELS
from .theme_manager import ThemeManager

logger = logging.getLogger(__name__)


class GuiStylingMixin(MixinBase):
    """Handles UI styling, theme switching, and font adjustments."""

    def _initialize_theme(self):
        """Initializes ThemeManager and initial styles."""
        self.theme_manager = ThemeManager(self.root)
        # テーマと文字サイズの状態は ThemeManager が持つ UiSettingsModel だけを使う (G9)
        self.ui_settings = self.theme_manager.ui_settings
        # 画面の部品はまだ無いので、スタイルとフォントだけ用意する。一覧と表示設定への反映は部品を作った後に行う
        self.theme_manager.apply_theme()
        self._load_font_profile()

    @property
    def _palette(self) -> dict[str, str]:
        return self.theme_manager.palette

    def _apply_current_theme(self):
        """Updates the style using current theme and font size."""
        self.theme_manager.apply_theme()
        self._load_font_profile()
        self._refresh_treeview_theme()
        self._update_settings_ui()

    def _load_font_profile(self):
        """Loads font references for the UI."""
        f = self.theme_manager.font_profile
        self._ui_base = f["ui_base"]
        self._ui_bold = f["ui_bold"]
        self._ui_small = f["ui_small"]
        self._mono = f["mono"]
        self._app_title_font = f["app_title"]
        self._heading_font = f["heading"]
        self._card_title_font = f["card_title"]

    def _refresh_treeview_theme(self):
        """Applies theme tags to treeview rows (Safety first version)."""
        # すべての装飾を ThemeManager 側に任せ、ここでは追加のタグ設定を行わない
        self._schedule_saved_button_refresh()
        # 文字サイズに合わせて一覧の固定幅の列を広げ、大きな文字でも切れないようにする (アクセシビリティレビュー B4)
        self.program_view.scale_columns(self.ui_settings.font_size)
        self.episode_view.scale_columns(self.ui_settings.font_size)


    def _save_ui_settings_from_screen(self):
        """表示中の設定を保存する。破棄したときの戻り先も保存した値になる。"""
        self.theme_manager.save_settings(self.program_search_history)
        self._update_settings_ui()
        self.status_var.set("表示設定を保存しました。")

    def _apply_theme(self, theme_name: str, announce: bool = True):
        self.ui_settings.set_theme(theme_name)
        self._apply_current_theme()
        if announce:
            label = THEME_LABELS.get(theme_name, THEME_LABELS["light"])
            self.status_var.set(f"{label}テーマに切り替えました。")

    def _apply_font_size(self, size_pt: int | str, announce: bool = True):
        size_int = int(size_pt)
        self.ui_settings.set_font_size(size_int)
        self._apply_current_theme()
        if announce:
            self.status_var.set(f"文字サイズを {size_int}pt に変更しました。")

    def _set_font_size_value(self, size_pt: int, announce: bool = False):
        normalized = min(max(size_pt, UI_FONT_SIZE_MIN_PT), UI_FONT_SIZE_MAX_PT)
        if normalized == self.ui_settings.font_size:
            return
        self._apply_font_size(normalized, announce=announce)

    def _decrease_font_size(self):
        self._set_font_size_value(self.ui_settings.font_size - 1, announce=True)

    def _increase_font_size(self):
        self._set_font_size_value(self.ui_settings.font_size + 1, announce=True)

    def _apply_font_size_preset(self, size_pt: int):
        self._set_font_size_value(size_pt, announce=True)

    def _on_font_size_scale(self, value):
        self._set_font_size_value(int(float(value)))

    def _on_font_size_scale_left(self, _event):
        self._decrease_font_size()

    def _on_font_size_scale_right(self, _event):
        self._increase_font_size()

    def _on_font_size_scale_home(self, _event):
        self._set_font_size_value(UI_FONT_SIZE_MIN_PT, announce=True)

    def _on_font_size_scale_end(self, _event):
        self._set_font_size_value(UI_FONT_SIZE_MAX_PT, announce=True)

    def _update_settings_ui(self):
        """Updates StringVar values for settings UI based on current theme/font."""
        # 設定はダイアログで開くため、ヘッダーのボタンは常に「表示設定」 (L3)
        self.settings_button_var.set("表示設定")
        settings = self.ui_settings
        self.settings_view.update(settings.theme, settings.font_size, settings.dirty)

__all__ = ["GuiStylingMixin"]
