"""アクセシビリティレビュー (docs/review-2026-12-14-accessibility.md) の指摘への対処の回帰テスト。"""

import logging
import os
import tempfile
import tkinter as tk
import unittest
from contextlib import suppress
from pathlib import Path
from tkinter import ttk
from typing import Any
from unittest.mock import ANY, MagicMock, patch

import pytest

from nhk_radio.config import UI_FONT_SIZE_MAX_PT, UI_THEMES
from nhk_radio.gui import accessibility
from nhk_radio.gui.activity_view import ActivityView
from nhk_radio.gui.browser import EpisodeGuiBrowser
from nhk_radio.gui.episode_view import SAVED_CELL_TEXT, keyboard_menu_sequences
from nhk_radio.gui.settings_view import SettingsView
from nhk_radio.gui.theme_manager import ThemeManager
from nhk_radio.types import Episode, Program

# WCAG 2.2 AA のコントラスト比の基準
TEXT_CONTRAST_MIN = 4.5
NON_TEXT_CONTRAST_MIN = 3.0
# 一覧の行の左端から、キーボードで開くメニューをずらす量 (listing/operations.py と同じ値)
MENU_OFFSET_X = 24


def _contrast(foreground: str, background: str) -> float:
    """2 色のコントラスト比を WCAG の式で求める。"""

    def luminance(color: str) -> float:
        value = color.lstrip("#")
        channels = [int(value[i : i + 2], 16) / 255 for i in (0, 2, 4)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    lighter, darker = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


# ── 配色 (A2, B6, C4, C5, C6) ────────────────────────────


@pytest.mark.parametrize("theme", UI_THEMES)
def test_palette_meets_contrast_requirements(theme: str) -> None:
    """どのテーマでも、文字・選択行・入力欄の枠・フォーカス枠が WCAG AA のコントラストを満たす。"""
    p = ThemeManager._get_palette(MagicMock(), theme)

    # 文字 (1.4.3)
    assert _contrast(p["text"], p["bg"]) >= TEXT_CONTRAST_MIN
    assert _contrast(p["text"], p["surface"]) >= TEXT_CONTRAST_MIN
    assert _contrast(p["text_sub"], p["bg"]) >= TEXT_CONTRAST_MIN
    assert _contrast(p["selected_fg"], p["selected_bg"]) >= TEXT_CONTRAST_MIN
    assert _contrast(p["on_accent"], p["accent"]) >= TEXT_CONTRAST_MIN
    assert _contrast(p["error_fg"], p["error_bg"]) >= TEXT_CONTRAST_MIN
    # 無効なボタンの文字 (C5)
    assert _contrast(p["text_sub"], p["head_bg"]) >= TEXT_CONTRAST_MIN
    # 選択行と行の背景 (A2)
    assert _contrast(p["selected_bg"], p["surface"]) >= NON_TEXT_CONTRAST_MIN
    # 入力欄の枠 (C4) とフォーカス時の枠 (B6)
    assert _contrast(p["input_border"], p["bg"]) >= NON_TEXT_CONTRAST_MIN
    assert _contrast(p["primary"], p["input_bg"]) >= NON_TEXT_CONTRAST_MIN
    # ボタン・一覧の行のフォーカス枠は本文色で描く (B6)
    assert _contrast(p["text"], p["surface_alt"]) >= NON_TEXT_CONTRAST_MIN


def test_palettes_share_the_same_keys() -> None:
    """どのテーマのパレットも同じ色名を持つ (テーマを切り替えても KeyError にならない)。"""
    keys = [set(ThemeManager._get_palette(MagicMock(), theme)) for theme in UI_THEMES]
    assert all(k == keys[0] for k in keys)


class ThemeStyleTest(unittest.TestCase):
    """実際の ttk.Style に入る値を確かめる。"""

    def setUp(self) -> None:
        try:
            self.root = tk.Tk()
            self.root.withdraw()
        except tk.TclError:
            self.skipTest("Tk を初期化できない環境")
        with patch("nhk_radio.gui.theme_manager.config.load_ui_settings", return_value={}):
            self.tm = ThemeManager(self.root)

    def tearDown(self) -> None:
        with suppress(Exception):
            self.root.destroy()

    def _apply(self, theme: str, font_size: int) -> None:
        """テーマと文字サイズを変えて適用する。"""
        self.tm.ui_settings.set_theme(theme)
        self.tm.ui_settings.set_font_size(font_size)
        self.tm.apply_theme()

    def test_focus_colors_follow_theme(self) -> None:
        """フォーカス枠・入力欄の枠・無効ボタンの文字色がテーマの色になる。"""
        for theme in UI_THEMES:
            with self.subTest(theme=theme):
                self._apply(theme, 11)
                p = self.tm.palette
                style = self.tm.style
                self.assertEqual(style.lookup("TButton", "focuscolor"), p["text"])
                self.assertEqual(style.lookup("Row", "focuscolor"), p["text"])
                self.assertEqual(style.lookup("TEntry", "bordercolor"), p["input_border"])
                self.assertEqual(style.lookup("TEntry", "bordercolor", ["focus"]), p["primary"])
                self.assertEqual(style.lookup("TCombobox", "bordercolor", ["focus"]), p["primary"])
                self.assertEqual(style.lookup("Accent.TButton", "foreground", ["disabled"]), p["text_sub"])

    def test_high_contrast_buttons_have_white_border(self) -> None:
        """ハイコントラストでは、背景と同じ色のボタンにも白い枠を描く (C6)。"""
        self._apply("high_contrast", 11)
        self.assertEqual(self.tm.style.lookup("Quiet.TButton", "bordercolor"), "#FFFFFF")
        self.assertEqual(self.tm.style.lookup("Quiet.TButton", "relief"), "solid")

    def test_job_meta_label_follows_font_size(self) -> None:
        """ジョブ行の進捗・状態の文字は、文字サイズの設定に従う (B4)。"""
        self._apply("light", UI_FONT_SIZE_MAX_PT)
        font = self.tm.style.lookup("JobMeta.TLabel", "font")
        self.assertIn(str(UI_FONT_SIZE_MAX_PT), str(font))


# ── 読み上げ用の名前 (B2, B5) ────────────────────────────


def _mock_widget(mapped: bool) -> MagicMock:
    """表示中かどうかを指定したモックのウィジェットを作る。"""
    widget = MagicMock()
    widget.winfo_ismapped.return_value = mapped
    return widget


def test_set_accessible_name_applies_now_when_mapped() -> None:
    """表示中のウィジェットには、すぐに tk accessible で名前を付ける。"""
    widget = _mock_widget(mapped=True)

    accessibility.set_accessible_name(widget, "番組を検索")

    widget.tk.call.assert_called_once_with("tk", "accessible", "set_acc_name", widget, "番組を検索")
    widget.bind.assert_called_once_with("<Map>", ANY, add="+")


def test_set_accessible_properties_are_reapplied_on_map() -> None:
    """表示されるたびに、覚えている名前と説明をまとめて付け直す。"""
    widget = _mock_widget(mapped=False)

    accessibility.set_accessible_name(widget, "再試行")
    accessibility.set_accessible_description(widget, "取得に失敗しました")
    widget.tk.call.assert_not_called()
    # 2 つ目の値では <Map> を重ねて登録しない
    widget.bind.assert_called_once()

    on_map = widget.bind.call_args.args[1]
    on_map(None)
    widget.after_idle.assert_called_once_with(accessibility._apply, widget)
    accessibility._apply(widget)
    widget.tk.call.assert_any_call("tk", "accessible", "set_acc_name", widget, "再試行")
    widget.tk.call.assert_any_call("tk", "accessible", "set_acc_description", widget, "取得に失敗しました")


def test_set_accessible_value_uses_set_acc_value() -> None:
    """値は set_acc_value で付ける。"""
    widget = _mock_widget(mapped=True)

    accessibility.set_accessible_value(widget, "保存しました")

    widget.tk.call.assert_called_once_with("tk", "accessible", "set_acc_value", widget, "保存しました")


def test_set_accessible_name_logs_when_tk_has_no_accessible(caplog: pytest.LogCaptureFixture) -> None:
    """tk accessible が無い Tk (8.6 など) でも例外を出さず、debug ログに残す。"""
    widget = _mock_widget(mapped=True)
    widget.tk.call.side_effect = tk.TclError('bad option "accessible"')

    with caplog.at_level(logging.DEBUG, logger="nhk_radio.gui.accessibility"):
        accessibility.set_accessible_name(widget, "目次")

    assert "set_acc_name" in caplog.text


def test_apply_ignores_unknown_widget() -> None:
    """名前を覚えていないウィジェットには何もしない。"""
    widget = MagicMock()

    accessibility._apply(widget)

    widget.tk.call.assert_not_called()


# ── 文字サイズと列幅 (B4) ────────────────────────────────


@pytest.mark.parametrize(("font_size", "expected"), [(9, 1.0), (11, 1.0), (22, 2.0)])
def test_column_width_scale_follows_font_size(font_size: int, expected: float) -> None:
    """列幅の倍率は文字サイズに比例し、既定より小さい文字では縮めない。"""
    assert accessibility.column_width_scale(font_size) == pytest.approx(expected)


# ── アクティビティ欄 (B2, B5, B7) ────────────────────────


def _activity_view() -> Any:
    """ウィジェットをモックにした ActivityView を作る。"""
    view: Any = ActivityView.__new__(ActivityView)
    view.inner = MagicMock()
    view.canvas = MagicMock()
    view.rows = {}
    view._update_summary = MagicMock()
    return view


def _frame(y: int, height: int) -> MagicMock:
    """位置と高さを指定したジョブ行のモックを作る。"""
    frame = MagicMock()
    frame.winfo_y.return_value = y
    frame.winfo_height.return_value = height
    return frame


def test_scroll_into_view_moves_down_to_hidden_row() -> None:
    """下に隠れた行へ Tab で移ったら、行の下端が見えるまでスクロールする。"""
    view = _activity_view()
    view.inner.winfo_height.return_value = 100
    view.canvas.yview.return_value = (0.0, 0.5)

    view._scroll_into_view(_frame(y=60, height=20))

    view.canvas.yview_moveto.assert_called_once_with(pytest.approx(0.3))


def test_scroll_into_view_moves_up_to_hidden_row() -> None:
    """上に隠れた行へ移ったら、行の上端までスクロールする。"""
    view = _activity_view()
    view.inner.winfo_height.return_value = 100
    view.canvas.yview.return_value = (0.5, 1.0)

    view._scroll_into_view(_frame(y=10, height=20))

    view.canvas.yview_moveto.assert_called_once_with(pytest.approx(0.1))


def test_scroll_into_view_keeps_visible_row() -> None:
    """見えている行なら動かさない。"""
    view = _activity_view()
    view.inner.winfo_height.return_value = 100
    view.canvas.yview.return_value = (0.0, 0.5)

    view._scroll_into_view(_frame(y=10, height=20))

    view.canvas.yview_moveto.assert_not_called()


def test_scroll_into_view_before_layout() -> None:
    """高さが決まる前は何もしない。"""
    view = _activity_view()
    view.inner.winfo_height.return_value = 0

    view._scroll_into_view(_frame(y=10, height=20))

    view.canvas.yview.assert_not_called()


def _finished_row() -> dict[str, Any]:
    """終了処理を受けるジョブ行の辞書を作る。"""
    return {
        "state": "running",
        "title": "第1回",
        "status_var": MagicMock(),
        "progress": MagicMock(),
        "percent_var": MagicMock(),
        "reason_var": MagicMock(),
        "reason_label": MagicMock(),
        "action_button": MagicMock(),
    }


def test_finish_names_retry_button_with_title_and_reason() -> None:
    """失敗した行の再試行ボタンは、回のタイトル入りの名前と、状態・失敗理由の説明を持つ。"""
    view = _activity_view()
    row = _finished_row()
    view.rows["k"] = row

    with (
        patch("nhk_radio.gui.activity_view.set_accessible_name") as name,
        patch("nhk_radio.gui.activity_view.set_accessible_description") as describe,
    ):
        view.finish("k", "失敗", on_retry=MagicMock(), reason="通信エラー")

    name.assert_called_once_with(row["action_button"], "第1回 を再試行")
    describe.assert_called_once_with(row["action_button"], "失敗 通信エラー")


def test_finish_names_remove_button_with_title() -> None:
    """完了した行の削除ボタンは、一覧から消すボタンだと分かる名前になる。"""
    view = _activity_view()
    row = _finished_row()
    view.rows["k"] = row

    with (
        patch("nhk_radio.gui.activity_view.set_accessible_name") as name,
        patch("nhk_radio.gui.activity_view.set_accessible_description") as describe,
    ):
        view.finish("k", "完了")

    name.assert_called_once_with(row["action_button"], "第1回 を一覧から削除")
    describe.assert_called_once_with(row["action_button"], "完了")


# ── 画面全体 (実際のウィジェット) ────────────────────────


def _descendants(widget: Any) -> list[Any]:
    """ウィジェットの子孫を作った順に並べる。"""
    result: list[Any] = []
    for child in widget.winfo_children():
        result.append(child)
        result.extend(_descendants(child))
    return result


def _episode(episode_id: str, title: str) -> Episode:
    return Episode(
        id=episode_id,
        title=title,
        display_title=title,
        date="20240415",
        display_date="2024-04-15",
        broadcast_time="",
        duration_str="",
        url="",
    )


class ViewWidgetTest(unittest.TestCase):
    """スクロール枠以外は実際のウィジェットで画面の部品を作って確かめる。"""

    def setUp(self) -> None:
        try:
            self.root = tk.Tk()
            self.root.withdraw()
        except tk.TclError:
            self.skipTest("Tk を初期化できない環境")

    def tearDown(self) -> None:
        with suppress(Exception):
            self.root.destroy()

    def test_job_button_scrolls_row_into_view_on_focus(self) -> None:
        """ジョブ行のボタンにフォーカスが来たら、その行を見える位置へスクロールする (B7)。"""
        panes = ttk.Panedwindow(self.root, orient="vertical")
        inner = ttk.Frame(self.root)
        view = ActivityView(
            self.root,
            panes,
            tk.StringVar(master=self.root),
            lambda *_args, **_kwargs: (MagicMock(), MagicMock(), inner, None),
            MagicMock(),
        )
        view.add(_episode("ep1", "E1"))
        row = next(iter(view.rows.values()))
        self.assertEqual(row["title"], "E1")

        with patch.object(view, "_scroll_into_view") as scroll:
            row["action_button"].event_generate("<FocusIn>")
        scroll.assert_called_once_with(row["frame"])

    def test_settings_offer_every_theme_and_larger_font(self) -> None:
        """表示設定にすべてのテーマの選択肢があり、文字サイズは 22pt まで上げられる (B4, C6)。"""
        view = SettingsView(
            self.root,
            MagicMock(),
            lambda *_args, **_kwargs: (MagicMock(), MagicMock(), ttk.Frame(self.root), None),
            theme_var=tk.StringVar(master=self.root),
            font_size_var=tk.IntVar(master=self.root, value=11),
            font_size_display_var=tk.StringVar(master=self.root),
            settings_save_button_var=tk.StringVar(master=self.root),
            settings_summary_var=tk.StringVar(master=self.root),
        )
        self.assertEqual(float(view.font_size_scale.cget("to")), UI_FONT_SIZE_MAX_PT)

        theme_group = next(w for w in _descendants(view.settings_inner) if w.winfo_class() == "TLabelframe")
        self.assertEqual(str(theme_group.cget("text")), "テーマ")
        values = [str(w.cget("value")) for w in theme_group.winfo_children() if w.winfo_class() == "TRadiobutton"]
        self.assertEqual(values, list(UI_THEMES))


class AccessibilityBrowserTest(unittest.TestCase):
    def setUp(self) -> None:
        try:
            self.root = tk.Tk()
            self.root.withdraw()
        except tk.TclError:
            self.skipTest("Tk を初期化できない環境")
        # setUp の途中で失敗すると tearDown は呼ばれない。後片付けは addCleanup で登録し、差し替えが他のテストへ漏れないようにする
        self.addCleanup(self._destroy_root)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patchers: list[Any] = [
            # 利用者の設定ファイルを読み書きしないよう、設定の置き場を一時フォルダにする
            patch.dict(os.environ, {"NHK_RADIO_CONFIG_DIR": self.tmp.name}),
            patch("nhk_radio.gui.toolkit.ttk.Style"),
            patch("nhk_radio.gui.toolkit.ttk.Scrollbar"),
            patch("nhk_radio.gui.toolkit.tk.Canvas"),
            patch("nhk_radio.gui.browser.EpisodeGuiBrowser._start_residual_backup_cleanup"),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        self.programs = [
            Program(
                title="番組A",
                display_title="番組A",
                display_date="2024-04-15",
                site_id="S1",
                corner_id="01",
                url="U1",
                genre="music",
            ),
        ]
        self.episodes = [_episode("ep1", "E1"), _episode("ep2", "E2")]
        with patch("nhk_radio.gui.browser.tk.Tk", return_value=self.root):
            self.browser = EpisodeGuiBrowser(self.programs, Path(self.tmp.name))
        self.browser.download_manager = MagicMock()

    def _destroy_root(self) -> None:
        with suppress(Exception):
            self.root.destroy()

    def _key(self, keysym: str, widget: Any, state: int = 0) -> MagicMock:
        return MagicMock(keysym=keysym, state=state, widget=widget)

    def _show_episodes(self) -> Any:
        self.browser._show_episodes(self.programs[0], self.episodes, "loaded")
        return self.browser.episode_tree

    # --- B1: 1 文字のショートカット ---

    def test_single_key_shortcuts_work_only_in_their_list(self) -> None:
        """F / B は番組一覧、D / U はエピソード一覧にフォーカスがあるときだけ効く。"""
        b = self.browser
        actions = {
            "f": "_start_fetch_selected",
            "b": "_toggle_favorite_selected",
            "d": "_start_download_selected",
            "u": "_select_unsaved_episodes",
        }
        mocks = {key: MagicMock(return_value="break") for key in actions}
        for key, name in actions.items():
            setattr(b, name, mocks[key])

        for key, own, other in (
            ("f", b.program_tree, b.episode_tree),
            ("b", b.program_tree, b.episode_tree),
            ("d", b.episode_tree, b.program_tree),
            ("u", b.episode_tree, b.program_tree),
        ):
            with self.subTest(key=key):
                # 別の一覧やボタンでは効かない
                self.assertIsNone(b.key_router.handle_shortcut(self._key(key, other)))
                self.assertIsNone(b.key_router.handle_shortcut(self._key(key, b.episode_view.download_button)))
                mocks[key].assert_not_called()
                self.assertEqual(b.key_router.handle_shortcut(self._key(key, own)), "break")
                mocks[key].assert_called_once()

    def test_question_mark_opens_help_only_from_lists(self) -> None:
        """? は一覧にフォーカスがあるときだけヘルプを開く。F1 は bind_all のまま。"""
        b = self.browser
        with patch.object(b.help_dialog, "show", return_value="break") as show_help:
            self.assertIsNone(b.key_router.handle_shortcut(self._key("question", b.episode_view.download_button, state=0x1)))
            show_help.assert_not_called()
            b.key_router.handle_shortcut(self._key("question", b.episode_tree, state=0x1))
            show_help.assert_called_once()
        self.assertTrue(self.root.bind_all("<F1>"))

    # --- A1: キーボードで右クリックメニュー ---

    def test_menu_keys_are_bound_on_episode_list(self) -> None:
        """この OS の Shift+F10 とメニューキーがエピソード一覧に割り当てられている。"""
        sequences = keyboard_menu_sequences(str(self.root.tk.call("tk", "windowingsystem")))
        self.assertIn("<Shift-F10>", sequences)
        for sequence in sequences:
            with self.subTest(sequence=sequence):
                self.assertTrue(self.browser.episode_tree.bind(sequence))

    def test_menu_key_opens_menu_below_focused_row(self) -> None:
        """フォーカス行を選んで、その行の下にメニューを開く。"""
        tree = self._show_episodes()
        tree.focus("episode-1")
        bbox = (10, 20, 300, 18)
        with (
            patch.object(tree, "bbox", return_value=bbox),
            patch.object(self.browser, "_show_episode_context_menu") as show,
        ):
            result = self.browser._on_episode_tree_menu_key()

        self.assertEqual(result, "break")
        self.assertEqual(tree.selection(), ("episode-1",))
        position, item_id = show.call_args.args
        self.assertEqual(item_id, "episode-1")
        self.assertEqual(position.x_root, tree.winfo_rootx() + bbox[0] + MENU_OFFSET_X)
        self.assertEqual(position.y_root, tree.winfo_rooty() + bbox[1] + bbox[3])

    def test_menu_key_uses_selection_when_row_is_offscreen(self) -> None:
        """フォーカス行が無ければ選択行を使う。行の位置が取れないときは一覧の左上に出す。"""
        tree = self._show_episodes()
        tree.focus("")
        tree.selection_set("episode-0")
        with (
            patch.object(tree, "bbox", return_value=""),
            patch.object(self.browser, "_show_episode_context_menu") as show,
        ):
            self.browser._on_episode_tree_menu_key()

        position, item_id = show.call_args.args
        self.assertEqual(item_id, "episode-0")
        self.assertEqual((position.x_root, position.y_root), (tree.winfo_rootx(), tree.winfo_rooty()))

    def test_menu_key_without_rows_does_nothing(self) -> None:
        """行が無ければメニューを開かない。"""
        with patch.object(self.browser, "_show_episode_context_menu") as show:
            self.assertEqual(self.browser._on_episode_tree_menu_key(), "break")
        show.assert_not_called()

    # --- C1: セル単位の選択と並べ替え ---

    def test_arrow_keys_move_selected_cell(self) -> None:
        """←→ で選択セルの列が動き、端では止まる。行を移ると同じ列の値になる。"""
        b = self.browser
        tree = self._show_episodes()
        tree.focus("episode-0")

        self.assertEqual(b.cell_selection.move(tree, 1), "break")
        self.assertEqual(b.cell_selection.current, (str(tree), 0))
        self.assertEqual(b.cell_selection.meta_var.get(), "エピソード一覧 / 保存")
        for _ in range(4):
            b.cell_selection.move(tree, 1)
        self.assertEqual(b.cell_selection.current, (str(tree), 3))
        self.assertEqual(b.cell_selection.value_var.get(), "E1")

        tree.focus("episode-1")
        b._on_episode_selection_change()
        self.assertEqual(b.cell_selection.value_var.get(), "E2")

        b.cell_selection.move(tree, -1)
        self.assertEqual(b.cell_selection.current, (str(tree), 2))

    def test_arrow_keys_without_focus_row_do_nothing(self) -> None:
        """フォーカス行が無ければ選択セルを変えない。"""
        b = self.browser
        tree = self._show_episodes()
        tree.focus("")

        self.assertEqual(b.cell_selection.move(tree, 1), "break")
        self.assertIsNone(b.cell_selection.current)

    def test_selected_cell_switches_between_lists(self) -> None:
        """別の一覧で ←→ を押すと、その一覧の先頭列から始める。行を移っても他方の一覧には影響しない。"""
        b = self.browser
        tree = self._show_episodes()
        tree.focus("episode-0")
        b.cell_selection.move(tree, 1)
        b.cell_selection.move(tree, 1)

        b.program_tree.focus(b.program_tree.get_children()[0])
        b.cell_selection.move(b.program_tree, 1)
        self.assertEqual(b.cell_selection.current, (str(b.program_tree), 0))
        b.cell_selection.sync(tree)
        self.assertEqual(b.cell_selection.current, (str(b.program_tree), 0))

    def test_hiding_selected_cell_area_stops_following_rows(self) -> None:
        """選択セル欄を閉じたら、行を移っても選択セル欄を出さない。"""
        b = self.browser
        tree = self._show_episodes()
        tree.focus("episode-0")
        b.cell_selection.move(tree, 1)

        b.cell_selection.hide()
        tree.focus("episode-1")
        b._on_episode_selection_change()

        self.assertIsNone(b.cell_selection.current)
        self.assertEqual(b.cell_selection.value_var.get(), "")

    def test_s_key_sorts_by_selected_cell_column(self) -> None:
        """S は選択セルの列で並べ替える。選択セルが無ければ先頭の列で並べ替える。"""
        b = self.browser
        tree = self._show_episodes()
        tree.focus("episode-0")
        b.cell_selection.move(tree, 1)
        b.cell_selection.move(tree, 1)

        with patch.object(b, "_toggle_episode_sort") as toggle:
            self.assertEqual(b.key_router.handle_shortcut(self._key("s", tree)), "break")
        toggle.assert_called_once_with("date")
        self.assertIn("エピソード一覧を「", b.status_var.get())

        with patch.object(b, "_toggle_program_sort") as toggle:
            b.key_router.handle_shortcut(self._key("s", b.program_tree))
        toggle.assert_called_once_with("no")

    # --- C2: ツールチップ ---

    def test_tooltip_shows_on_focus_and_esc_hides_it(self) -> None:
        """ツールチップはフォーカス時にも出て、Esc で消える。"""
        b = self.browser
        button = b.program_view.ondemand_link_button
        self.assertTrue(button.bind("<FocusIn>"))
        self.assertTrue(button.bind("<FocusOut>"))

        b.tooltip.show_below(button, "聞き逃し検索の公式サイト")
        self.assertIsNotNone(b.tooltip.window)
        self.assertEqual(b.key_router.handle_escape(), "break")
        self.assertIsNone(b.tooltip.window)

    # --- A3: ヘルプ本文 ---

    def test_help_body_is_reachable_by_tab(self) -> None:
        """ヘルプ本文は編集できないまま、Tab で移れてフォーカス枠が見える。"""
        b = self.browser
        b.help_dialog.show()
        help_text = b.help_dialog.text
        assert help_text is not None

        self.assertEqual(str(help_text.cget("takefocus")), "1")
        self.assertEqual(str(help_text.cget("state")), "disabled")
        self.assertEqual(str(help_text.cget("highlightcolor")), b._palette["primary"])

    # --- B3, C3: 見えるラベルと保存列 ---

    def test_program_search_fields_have_visible_labels(self) -> None:
        """ジャンル欄と番組検索欄の左に、見えるラベルがある。"""
        frame = self.browser.program_view.genre_combo.master
        labels = [str(w.cget("text")) for w in frame.winfo_children() if w.winfo_class() == "TLabel"]
        self.assertIn("ジャンル", labels)
        self.assertIn("番組検索", labels)

    def test_saved_column_uses_text(self) -> None:
        """保存列は見出しも値も文字で示す。"""
        tree = self._show_episodes()
        self.assertEqual(tree.heading("saved", "text"), "保存")

        self.browser.episode_view.set_saved("episode-0", True)

        self.assertEqual(tree.item("episode-0", "values")[0], SAVED_CELL_TEXT)
        self.assertTrue(self.browser._is_saved_item("episode-0"))

    # --- B5: ステータス ---

    def test_status_text_is_passed_to_screen_reader(self) -> None:
        """ステータスの文言が変わるたびに、読み上げ用の値を渡し直す。"""
        with patch("nhk_radio.gui.build.set_accessible_value") as set_value:
            self.browser.status_var.set("保存しました")
        set_value.assert_called_once_with(ANY, "保存しました")

    # --- B4, C6: 表示設定 ---

    def test_fixed_columns_widen_with_font_size(self) -> None:
        """文字サイズを 2 倍にすると、一覧の固定幅の列も 2 倍になる。タイトル列は伸縮に任せる。"""
        b = self.browser
        program_widths = {c: int(b.program_tree.column(c, "width")) for c in ("no", "date", "title")}
        episode_widths = {c: int(b.episode_tree.column(c, "width")) for c in ("saved", "date", "duration", "title")}

        b._set_font_size_value(UI_FONT_SIZE_MAX_PT)

        for column in ("no", "date"):
            self.assertEqual(int(b.program_tree.column(column, "width")), program_widths[column] * 2)
        for column in ("saved", "date", "duration"):
            self.assertEqual(int(b.episode_tree.column(column, "width")), episode_widths[column] * 2)
        self.assertEqual(int(b.program_tree.column("title", "width")), program_widths["title"])
        self.assertEqual(int(b.episode_tree.column("title", "width")), episode_widths["title"])

    def test_font_size_and_high_contrast_theme(self) -> None:
        """文字サイズは上限 22pt に丸め、ハイコントラストへの切り替えを知らせる。"""
        b = self.browser
        b._set_font_size_value(UI_FONT_SIZE_MAX_PT + 10)
        self.assertEqual(b.ui_settings.font_size, UI_FONT_SIZE_MAX_PT)

        b._apply_theme("high_contrast")
        self.assertEqual(b.status_var.get(), "ハイコントラストテーマに切り替えました。")
        self.assertEqual(b.settings_summary_var.get(), f"ハイコントラスト / 文字 {UI_FONT_SIZE_MAX_PT}pt")
