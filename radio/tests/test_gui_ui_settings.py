"""UiSettingsModel (表示設定の状態) のテスト。Tk を使わない。"""

from __future__ import annotations

from nhk_radio.config import DEFAULT_UI_FONT_SIZE_PT, DEFAULT_UI_THEME
from nhk_radio.gui.ui_settings import UiSettingsModel, coerce_font_size


def test_coerce_font_size() -> None:
    """整数・文字列・真偽値は整数にし、それ以外は既定値にする。"""
    assert coerce_font_size(14) == 14
    assert coerce_font_size("13") == 13
    assert coerce_font_size(True) == 1
    assert coerce_font_size(None) == DEFAULT_UI_FONT_SIZE_PT
    assert coerce_font_size(12.5) == DEFAULT_UI_FONT_SIZE_PT


def test_from_settings_with_saved_values() -> None:
    """保存済みの値をそのまま表示し、未保存の変更は無い。"""
    model = UiSettingsModel.from_settings({"theme": "dark", "font_size_pt": 15})
    assert (model.theme, model.font_size) == ("dark", 15)
    assert (model.saved_theme, model.saved_font_size) == ("dark", 15)
    assert not model.dirty


def test_from_settings_without_saved_values() -> None:
    """保存されていなければ既定値で表示し、保存済みの値は None にする。"""
    model = UiSettingsModel.from_settings({})
    assert (model.theme, model.font_size) == (DEFAULT_UI_THEME, DEFAULT_UI_FONT_SIZE_PT)
    assert model.saved_theme is None
    assert model.saved_font_size is None
    assert not model.dirty


def test_set_theme() -> None:
    """保存済みの値と違えば未保存の変更あり、戻せば無しにする。"""
    model = UiSettingsModel.from_settings({"theme": "light", "font_size_pt": 11})
    model.set_theme("dark")
    assert model.dirty
    model.set_theme("light")
    assert not model.dirty


def test_set_font_size() -> None:
    """文字サイズでも同じように未保存の変更の有無を決める。"""
    model = UiSettingsModel.from_settings({"theme": "light", "font_size_pt": 11})
    model.set_font_size(12)
    assert model.dirty
    model.set_font_size(11)
    assert not model.dirty


def test_set_without_saved_values_is_always_dirty() -> None:
    """一度も保存していなければ、既定値に戻しても未保存の変更ありのままにする。"""
    model = UiSettingsModel.from_settings({})
    model.set_theme("dark")
    model.set_theme(DEFAULT_UI_THEME)
    assert model.dirty


def test_mark_saved() -> None:
    """表示中の値を保存済みにし、未保存の変更を無しにする。"""
    model = UiSettingsModel.from_settings({})
    model.set_theme("dark")
    model.set_font_size(16)
    model.mark_saved()
    assert (model.saved_theme, model.saved_font_size) == ("dark", 16)
    assert not model.dirty


def test_discard() -> None:
    """保存済みの値に戻す。保存済みの値が無ければ既定値に戻す。"""
    model = UiSettingsModel.from_settings({"theme": "dark", "font_size_pt": 15})
    model.set_theme("light")
    model.set_font_size(20)
    model.discard()
    assert (model.theme, model.font_size) == ("dark", 15)
    assert not model.dirty

    fresh = UiSettingsModel.from_settings({})
    fresh.set_theme("high_contrast")
    fresh.set_font_size(20)
    fresh.discard()
    assert (fresh.theme, fresh.font_size) == (DEFAULT_UI_THEME, DEFAULT_UI_FONT_SIZE_PT)
    assert not fresh.dirty


def test_persisted_values() -> None:
    """保存済みの値があればそれを、無ければ表示中の値を返す。"""
    model = UiSettingsModel.from_settings({"theme": "dark", "font_size_pt": 12})
    model.set_theme("light")
    model.set_font_size(14)
    assert model.persisted_values() == ("dark", 12)

    fresh = UiSettingsModel.from_settings({})
    fresh.set_theme("dark")
    fresh.set_font_size(14)
    assert fresh.persisted_values() == ("dark", 14)
