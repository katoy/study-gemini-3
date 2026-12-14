"""UI Styling and Theme management for EpisodeGuiBrowser."""

# mypy: disable-error-code="attr-defined"

import logging

from ..config import UI_FONT_SIZE_MAX_PT, UI_FONT_SIZE_MIN_PT
from .settings_view import THEME_LABELS
from .theme_manager import ThemeManager

logger = logging.getLogger(__name__)


class GuiStylingMixin:
    """Handles UI styling, theme switching, and font adjustments."""

    # Mixin properties to help type checker
    if False:
        from .browser import EpisodeGuiBrowser
        self = EpisodeGuiBrowser()

    def _initialize_theme(self):
        """Initializes ThemeManager and initial styles."""
        self.theme_manager = ThemeManager(self.root)
        self.style = self.theme_manager.style

        # Manager がロードした最新の状態を Mixin 側へ同期
        self.current_theme = self.theme_manager.current_theme
        self.current_font_size = self.theme_manager.current_font_size

        self._apply_current_theme()

    @property
    def _palette(self) -> dict[str, str]:
        return self.theme_manager.palette

    def _apply_current_theme(self):
        """Updates the style using current theme and font size."""
        self.theme_manager.apply_theme(self.current_theme, self.current_font_size)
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
        self._hero_title_font = f["hero_title"]
        self._popup_title_font = f["popup_title"]
        self._tree_rowheight = f["rowheight"]

    def _refresh_treeview_theme(self):
        """Applies theme tags to treeview rows (Safety first version)."""
        # すべての装飾を ThemeManager 側に任せ、ここでは追加のタグ設定を行わない
        self._schedule_saved_button_refresh()
        # 文字サイズに合わせて一覧の固定幅の列を広げ、大きな文字でも切れないようにする (アクセシビリティレビュー B4)
        if hasattr(self, "episode_view"):
            self.program_view.scale_columns(self.current_font_size)
            self.episode_view.scale_columns(self.current_font_size)


    def _save_ui_settings_from_screen(self):
        """Saves current settings via ThemeManager."""
        self.theme_manager.save_settings(
            self.current_theme,
            self.current_font_size,
            self.program_search_history
        )
        # 破棄時の戻り先を最後に保存した値にする
        self.saved_theme = self.current_theme
        self.saved_font_size = self.current_font_size
        self.settings_dirty = False
        self._update_settings_ui()
        self.status_var.set("表示設定を保存しました。")

    def _apply_theme(self, theme_name: str, announce: bool = True):
        self.current_theme = theme_name
        self._apply_current_theme()
        self._mark_settings_dirty()
        if announce:
            label = THEME_LABELS.get(theme_name, THEME_LABELS["light"])
            self.status_var.set(f"{label}テーマに切り替えました。")

    def _apply_font_size(self, size_pt: int | str, announce: bool = True):
        size_int = int(size_pt)
        self.current_font_size = size_int
        self._apply_current_theme()
        self._mark_settings_dirty()
        if announce:
            self.status_var.set(f"文字サイズを {size_int}pt に変更しました。")

    def _set_font_size_value(self, size_pt: int, announce: bool = False):
        normalized = min(max(size_pt, UI_FONT_SIZE_MIN_PT), UI_FONT_SIZE_MAX_PT)
        if normalized == self.current_font_size:
            return
        self._apply_font_size(normalized, announce=announce)

    def _decrease_font_size(self):
        self._set_font_size_value(self.current_font_size - 1, announce=True)

    def _increase_font_size(self):
        self._set_font_size_value(self.current_font_size + 1, announce=True)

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

    def _mark_settings_dirty(self):
        s = self.theme_manager.settings
        self.settings_dirty = (
            self.current_theme != s.get("theme") or
            self.current_font_size != s.get("font_size_pt")
        )
        self._update_settings_ui()

    def _update_settings_ui(self):
        """Updates StringVar values for settings UI based on current theme/font."""
        if not hasattr(self, "settings_view"):
            return
        # 設定はダイアログで開くため、ヘッダーのボタンは常に「表示設定」 (L3)
        self.settings_button_var.set("表示設定")
        self.settings_view.update(self.current_theme, self.current_font_size, self.settings_dirty)

__all__ = ["GuiStylingMixin"]
