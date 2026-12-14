"""GUI ビュー部品の境界条件 (存在しない行・古い描画・スクロール操作など) のテスト。

ウィジェットは MagicMock で置き換え、ディスプレイなしでビューのロジックだけを検証する。
"""

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from nhk_radio.downloads import _format_download_eta
from nhk_radio.gui.activity_view import ActivityView
from nhk_radio.gui.build import AppShell
from nhk_radio.gui.episode_view import EpisodeDetailView
from nhk_radio.gui.program_view import _INSERT_CHUNK, ProgramListView
from nhk_radio.types import Episode, Program

# マウスホイールの 1 ノッチ分の delta (macOS / Windows)
WHEEL_DELTA = 120
# X11 のホイール上・下ボタン番号
X11_WHEEL_UP = 4
X11_WHEEL_DOWN = 5


def _episode(episode_id: str, broadcast_time: str = "") -> Episode:
    """テスト用の Episode を作る。"""
    return Episode(
        id=episode_id,
        title=episode_id,
        display_title=episode_id,
        date="20240415",
        display_date="2024-04-15",
        broadcast_time=broadcast_time,
        duration_str="",
        url="",
    )


def _program(index: int) -> Program:
    """テスト用の Program を作る。"""
    return Program(
        title=f"番組{index}",
        display_title=f"番組{index}",
        display_date="2024-04-15",
        site_id=f"S{index}",
        corner_id="01",
        url=f"U{index}",
    )


# ── ActivityView ─────────────────────────────────────


def _activity_view() -> Any:
    """ウィジェットをモックにした ActivityView を作る。root.after は即時実行する。"""
    view: Any = ActivityView.__new__(ActivityView)
    view.root = MagicMock()
    view.root.after.side_effect = lambda _delay, callback: callback()
    view.rows = {}
    view.on_cancel_all = None
    view._reflow = MagicMock()
    view._update_summary = MagicMock()
    view._create_job_widgets = MagicMock()
    return view


def _activity_row(state: str = "running") -> dict[str, Any]:
    """ジョブ行の辞書をモックのウィジェットで作る。"""
    row: dict[str, Any] = {
        "state": state,
        "percent_var": MagicMock(),
        "progress": MagicMock(),
        "progress_meta_var": MagicMock(),
        "status_var": MagicMock(),
        "title": "第1回",
    }
    row["percent_var"].get.return_value = "42%"
    return row


def test_update_progress_ignores_unknown_or_finished_rows() -> None:
    """存在しない行や終了済みの行への進捗通知は無視する。"""
    view = _activity_view()
    finished = _activity_row(state="done")
    view.rows["done"] = finished

    view.update_progress("missing", percent=50.0)
    view.update_progress("done", percent=50.0, status_text="DL中")

    finished["progress"].configure.assert_not_called()
    finished["status_var"].set.assert_not_called()


def test_update_progress_with_eta_only_keeps_percent() -> None:
    """eta だけの通知では、表示中の割合を保ったまま残り時間だけを更新する。"""
    view = _activity_view()
    row = _activity_row()
    view.rows["ep"] = row

    view.update_progress("ep", eta="00:30")

    row["progress_meta_var"].set.assert_called_once_with(f"42% / {_format_download_eta('00:30')}")
    row["progress"].configure.assert_not_called()
    row["percent_var"].set.assert_not_called()
    row["status_var"].set.assert_not_called()


def test_update_progress_with_status_text_only() -> None:
    """状態文言だけの通知では、進捗表示に触れず状態だけを更新する。"""
    view = _activity_view()
    row = _activity_row()
    view.rows["ep"] = row

    view.update_progress("ep", status_text="変換中")

    row["status_var"].set.assert_called_once_with("変換中")
    row["progress_meta_var"].set.assert_not_called()
    row["progress"].configure.assert_not_called()


def test_add_skips_duplicate_episode() -> None:
    """同じエピソードの行は二重に追加しない。"""
    view = _activity_view()
    existing = _activity_row()
    view.rows["ep"] = existing

    view.add(_episode("ep"))

    view._create_job_widgets.assert_not_called()
    view._reflow.assert_not_called()
    assert view.rows["ep"] is existing


def test_finish_ignores_unknown_row() -> None:
    """存在しない行の終了通知は無視する。"""
    view = _activity_view()

    view.finish("missing", "完了")

    assert view.rows == {}
    view._update_summary.assert_not_called()


def test_remove_ignores_unknown_row() -> None:
    """存在しない行の削除要求では一覧を再配置しない。"""
    view = _activity_view()

    view.remove("missing")

    view._reflow.assert_not_called()
    view._update_summary.assert_not_called()


def test_handle_cancel_all_without_callback() -> None:
    """on_cancel_all が未設定でも「すべて中止」で例外にならない。"""
    view = _activity_view()

    view._handle_cancel_all()

    assert view.on_cancel_all is None


# ── AppShell._build_scrollable_frame ─────────────────


def _mousewheel_handler() -> tuple:
    """スクロール領域を作り、キャンバスに登録されたホイール処理とキャンバスを返す。"""
    shell: Any = SimpleNamespace(palette={"surface": "#ffffff"})
    with patch("nhk_radio.gui.build.tk") as tk_mock, patch("nhk_radio.gui.build.ttk"):
        canvas, _scrollbar, _inner, _window = AppShell._build_scrollable_frame(shell, MagicMock(), "Card.TFrame")
    handlers = {call.args[0]: call.args[1] for call in canvas.bind.call_args_list}
    assert canvas is tk_mock.Canvas.return_value
    return handlers["<MouseWheel>"], canvas


def test_build_scrollable_frame_mousewheel_scrolls_up() -> None:
    """上向きのホイール (delta 正 / X11 の Button-4) で 1 単位上へスクロールする。"""
    handler, canvas = _mousewheel_handler()

    handler(SimpleNamespace(num=0, delta=WHEEL_DELTA))
    handler(SimpleNamespace(num=X11_WHEEL_UP, delta=0))

    assert [call.args for call in canvas.yview_scroll.call_args_list] == [(-1, "units"), (-1, "units")]


def test_build_scrollable_frame_mousewheel_scrolls_down() -> None:
    """下向きのホイール (delta 負 / X11 の Button-5) で 1 単位下へスクロールする。"""
    handler, canvas = _mousewheel_handler()

    handler(SimpleNamespace(num=0, delta=-WHEEL_DELTA))
    handler(SimpleNamespace(num=X11_WHEEL_DOWN, delta=0))

    assert [call.args for call in canvas.yview_scroll.call_args_list] == [(1, "units"), (1, "units")]


def test_build_scrollable_frame_mousewheel_ignores_zero_delta() -> None:
    """方向を持たないホイールイベントではスクロールしない。"""
    handler, canvas = _mousewheel_handler()

    handler(SimpleNamespace(num=0, delta=0))

    canvas.yview_scroll.assert_not_called()


# ── EpisodeDetailView ────────────────────────────────


def _episode_view() -> Any:
    """ウィジェットをモックにした EpisodeDetailView を作る。"""
    view: Any = EpisodeDetailView.__new__(EpisodeDetailView)
    view.tree = MagicMock()
    view.scrollbar = MagicMock()
    view.download_button = MagicMock()
    view.error_banner_label = MagicMock()
    view.error_banner_frame = MagicMock()
    view.error_retry_button = MagicMock()
    view.episodes_by_item = {}
    view.update_filter_summary = MagicMock()
    view.update_selection_summary = MagicMock()
    return view


def test_show_error_displays_banner() -> None:
    """エラーメッセージをバナーに設定して表示し、読み上げのため再試行ボタンへフォーカスを移す。"""
    view = _episode_view()

    with patch("nhk_radio.gui.episode_view.set_accessible_description") as describe:
        view.show_error("取得に失敗しました")

    view.error_banner_label.config.assert_called_once_with(text="取得に失敗しました")
    view.error_banner_frame.grid.assert_called_once_with()
    describe.assert_called_once_with(view.error_retry_button, "取得に失敗しました")
    view.error_retry_button.focus_set.assert_called_once_with()


def test_on_scroll_forwards_to_tree() -> None:
    """スクロールバーの操作を一覧の yview に渡す。"""
    view = _episode_view()

    view._on_scroll("moveto", "0.5")

    view.tree.yview.assert_called_once_with("moveto", "0.5")


def test_render_rows_appends_broadcast_time() -> None:
    """放送時刻があれば、日付の後ろに付けて表示する。"""
    view = _episode_view()
    view.tree.get_children.return_value = ()

    to_check, selected = view.render_rows(
        [_episode("ep", broadcast_time="10:00")], total_count=1, clear_selection=True, preserved_keys=()
    )

    values = view.tree.insert.call_args.kwargs["values"]
    assert values[1] == "2024-04-15 10:00"
    assert [item_id for item_id, _episode_obj in to_check] == ["episode-0"]
    assert selected == ()


def test_set_saved_ignores_missing_item() -> None:
    """一覧から消えた行への保存状態の反映は無視する。"""
    view = _episode_view()
    view.tree.exists.return_value = False

    view.set_saved("episode-0", True)

    view.tree.item.assert_not_called()


def test_set_saved_ignores_item_without_values() -> None:
    """値を持たない行には保存マークを付けない。"""
    view = _episode_view()
    view.tree.exists.return_value = True
    view.tree.item.return_value = ""

    view.set_saved("episode-0", True)

    view.tree.item.assert_called_once_with("episode-0", "values")


# ── ProgramListView.render ───────────────────────────


def _program_view() -> tuple[Any, list]:
    """ウィジェットをモックにした ProgramListView と、root.after に積まれた処理のリストを返す。"""
    view: Any = ProgramListView.__new__(ProgramListView)
    view.root = MagicMock()
    pending: list = []
    view.root.after.side_effect = lambda _delay, callback: pending.append(callback)
    view.tree = MagicMock()
    view.tree.get_children.return_value = ()
    view.summary_var = MagicMock()
    view.programs_by_item = {}
    view.generation = 0
    return view, pending


def _key_for(program: Program | None) -> str | None:
    """番組のキー (site_id) を返す。"""
    return program.site_id if program else None


def test_render_inserts_large_list_in_chunks() -> None:
    """チャンクを超える件数は root.after で分割挿入し、最後に先頭行を選択する。"""
    view, pending = _program_view()
    programs = [_program(i) for i in range(_INSERT_CHUNK + 1)]
    on_selected = MagicMock()

    view.render(programs, len(programs), None, {}, _key_for, on_selected)

    assert view.tree.insert.call_count == _INSERT_CHUNK
    on_selected.assert_not_called()
    assert len(pending) == 1

    pending.pop()()

    assert view.tree.insert.call_count == len(programs)
    view.tree.selection_set.assert_called_once_with("program-0")
    on_selected.assert_called_once_with("S0")
    view.summary_var.set.assert_called_once_with(f"{len(programs)} / {len(programs)} 番組")


def test_render_drops_stale_chunk_after_rerender() -> None:
    """再描画の後に届いた古い描画の続き (チャンク) は何もしない。"""
    view, pending = _program_view()
    programs = [_program(i) for i in range(_INSERT_CHUNK + 1)]
    stale_selected = MagicMock()
    view.render(programs, len(programs), None, {}, _key_for, stale_selected)
    stale_chunk = pending.pop()

    view.render([], 0, None, {}, _key_for, MagicMock())
    insert_count = view.tree.insert.call_count
    stale_chunk()

    assert view.tree.insert.call_count == insert_count
    stale_selected.assert_not_called()


def test_render_drops_stale_finalize_after_reentrant_rerender() -> None:
    """挿入中のコールバックから再描画が割り込んだ場合、古い描画の確定処理は破棄する。"""
    view, _pending = _program_view()
    stale_selected = MagicMock()
    latest_selected = MagicMock()
    rerendered = False

    def is_favorite(_program_obj: Program) -> bool:
        nonlocal rerendered
        if not rerendered:
            rerendered = True
            view.render([], 0, None, {}, _key_for, latest_selected)
        return False

    view.render([_program(0)], 1, None, {}, _key_for, stale_selected, is_favorite)

    stale_selected.assert_not_called()
    latest_selected.assert_called_once_with(None)
    view.summary_var.set.assert_called_once_with("0 / 0 番組")
