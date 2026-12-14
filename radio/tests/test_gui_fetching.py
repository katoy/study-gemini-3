"""GuiFetchMixin (番組一覧とエピソード一覧の取得) のテスト。self はモックで代用する。"""

from __future__ import annotations

import queue
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from nhk_radio.gui.fetching import FETCH_POLL_INTERVAL_MS, PROGRAM_FETCH_POLL_INTERVAL_MS, GuiFetchMixin
from nhk_radio.types import Episode, Program

PROGRAM = Program(title="番組A", display_title="番組A", display_date="D", site_id="S1", corner_id="01", url="U1")
OTHER = Program(title="番組B", display_title="", display_date="D", site_id="S2", corner_id="02", url="U2")
EPISODE = Episode(
    id="e1", title="E1", display_title="E1", date="20240401", display_date="D",
    broadcast_time="", duration_str="", url="U",
)


@pytest.fixture
def host() -> Any:
    """取得処理が self に求める属性を持つモック。"""
    mock = MagicMock()
    mock.loading = False
    mock.program_fetch_queue = queue.Queue()
    mock.fetch_result_queue = queue.Queue()
    mock.episodes_cache = {}
    mock._program_key.side_effect = lambda program: None if program is None else f"{program.site_id}_{program.corner_id}"
    mock.selected_program_key = "S1_01"
    return mock


def test_on_data_manager_programs(host: Any) -> None:
    """番組一覧の取得結果をキューに入れる。"""
    GuiFetchMixin._on_data_manager_programs(host, [PROGRAM], None)
    assert host.program_fetch_queue.get_nowait() == ([PROGRAM], None)


def test_on_data_manager_episodes(host: Any) -> None:
    """エピソード一覧の取得結果をキューに入れる。キューが無ければ捨てる。"""
    GuiFetchMixin._on_data_manager_episodes(host, PROGRAM, [EPISODE], "fresh", None)
    assert host.fetch_result_queue.get_nowait() == (PROGRAM, [EPISODE], "fresh", None)
    host.fetch_result_queue = None
    GuiFetchMixin._on_data_manager_episodes(host, PROGRAM, [EPISODE], "fresh", None)


def test_update_fetch_button_state(host: Any) -> None:
    """取得中か番組を選んでいなければ押せなくし、それ以外は押せるようにする。"""
    button = host.episode_view.fetch_button
    host.loading = True
    GuiFetchMixin._update_fetch_button_state(host)
    button.state.assert_called_with(["disabled"])
    host.loading = False
    host._selected_program.return_value = None
    GuiFetchMixin._update_fetch_button_state(host)
    button.state.assert_called_with(["disabled"])
    host._selected_program.return_value = PROGRAM
    GuiFetchMixin._update_fetch_button_state(host)
    button.state.assert_called_with(["!disabled"])


def test_set_loading(host: Any) -> None:
    """取得中は「取得中...」、終わったら番組に合わせた文言にする。"""
    GuiFetchMixin._set_loading(host, True)
    assert host.loading is True
    host.fetch_button_var.set.assert_called_once_with("取得中...")
    GuiFetchMixin._set_loading(host, False)
    assert host.loading is False
    host._refresh_fetch_button_label.assert_called_once_with()
    assert host._update_fetch_button_state.call_count == 2


def test_refresh_fetch_button_label(host: Any) -> None:
    """取得済みなら「再取得」、未取得や未選択なら「一覧を取得」。取得中は変えない。"""
    host.loading = True
    GuiFetchMixin._refresh_fetch_button_label(host)
    host.fetch_button_var.set.assert_not_called()
    host.loading = False
    host._selected_program.return_value = None
    GuiFetchMixin._refresh_fetch_button_label(host)
    host.fetch_button_var.set.assert_called_with("一覧を取得")
    host._selected_program.return_value = PROGRAM
    GuiFetchMixin._refresh_fetch_button_label(host)
    host.fetch_button_var.set.assert_called_with("一覧を取得")
    host.episodes_cache["S1_01"] = (0.0, [])
    GuiFetchMixin._refresh_fetch_button_label(host)
    host.fetch_button_var.set.assert_called_with("再取得")


def test_error_banner(host: Any) -> None:
    """エラー表示の出し入れはエピソード一覧のビューに任せる。"""
    GuiFetchMixin._show_error_banner(host, "失敗")
    host.episode_view.show_error.assert_called_once_with("失敗")
    GuiFetchMixin._hide_error_banner(host)
    host.episode_view.hide_error.assert_called_once_with()


def test_start_fetch_programs(host: Any) -> None:
    """取得を始めてポーリングを予約する。取得中なら何もしない。"""
    old_queue = host.program_fetch_queue
    GuiFetchMixin._start_fetch_programs(host, "music")
    assert host.program_fetch_queue is not old_queue
    host.status_var.set.assert_called_once_with("番組一覧を読み込み中...")
    host._set_loading.assert_called_once_with(True)
    host.data_manager.start_fetch_programs.assert_called_once_with("music")
    host.root.after.assert_called_once_with(PROGRAM_FETCH_POLL_INTERVAL_MS, host._poll_fetch_programs)

    host.loading = True
    GuiFetchMixin._start_fetch_programs(host)
    host.data_manager.start_fetch_programs.assert_called_once()


def test_poll_fetch_programs(host: Any) -> None:
    """結果が無ければ取得中だけ待ち続け、届いたら反映する。"""
    host.loading = True
    GuiFetchMixin._poll_fetch_programs(host)
    host.root.after.assert_called_once_with(PROGRAM_FETCH_POLL_INTERVAL_MS, host._poll_fetch_programs)
    host.loading = False
    GuiFetchMixin._poll_fetch_programs(host)
    host.root.after.assert_called_once()

    host.program_fetch_queue.put(([PROGRAM], None))
    GuiFetchMixin._poll_fetch_programs(host)
    host._finish_fetch_programs.assert_called_once_with([PROGRAM], None)


def test_finish_fetch_programs(host: Any) -> None:
    """失敗ならステータスに出し、成功なら番組一覧を差し替えて絞り込み直す。"""
    GuiFetchMixin._finish_fetch_programs(host, [], "接続エラー")
    host.status_var.set.assert_called_with("取得失敗: 接続エラー")
    host._apply_program_filters.assert_not_called()

    GuiFetchMixin._finish_fetch_programs(host, [PROGRAM, OTHER], None)
    assert host.programs == [PROGRAM, OTHER]
    assert host.filtered_programs == [PROGRAM, OTHER]
    assert host.filtered_programs is not host.programs
    assert host.program_order_map == {"S1_01": 1, "S2_02": 2}
    host._apply_program_filters.assert_called_once_with()
    host.status_var.set.assert_called_with("読み込み完了")
    host._set_loading.assert_called_with(False)


def test_start_fetch_selected(host: Any) -> None:
    """選択中の番組の取得を始める。silent なら表示を変えない。"""
    host._selected_program.return_value = PROGRAM
    assert GuiFetchMixin._start_fetch_selected(host) == "break"
    host.status_var.set.assert_called_once_with("「番組A」のエピソード一覧を取得中...")
    host.episode_message_var.set.assert_called_once_with("取得中...")
    host._update_program_overview.assert_called_once_with(PROGRAM, None, "取得中")
    host.data_manager.start_fetch_episodes.assert_called_once_with(PROGRAM)
    host.root.after.assert_called_once_with(FETCH_POLL_INTERVAL_MS, host._poll_fetch_result)

    assert GuiFetchMixin._start_fetch_selected(host, silent=True) == "break"
    host.status_var.set.assert_called_once()
    assert host.data_manager.start_fetch_episodes.call_count == 2


def test_start_fetch_selected_does_nothing(host: Any) -> None:
    """取得中や番組を選んでいなければ取得しない。"""
    host.loading = True
    assert GuiFetchMixin._start_fetch_selected(host) == "break"
    host.loading = False
    host._selected_program.return_value = None
    assert GuiFetchMixin._start_fetch_selected(host) == "break"
    host.data_manager.start_fetch_episodes.assert_not_called()


def test_poll_fetch_result(host: Any) -> None:
    """結果が無ければ取得中だけ待ち続け、届いたら反映する。キューが無ければ何もしない。"""
    host.loading = True
    GuiFetchMixin._poll_fetch_result(host)
    host.root.after.assert_called_once_with(FETCH_POLL_INTERVAL_MS, host._poll_fetch_result)
    host.loading = False
    GuiFetchMixin._poll_fetch_result(host)
    host.root.after.assert_called_once()

    host.fetch_result_queue.put((PROGRAM, [EPISODE], "fresh", None))
    GuiFetchMixin._poll_fetch_result(host)
    host._finish_fetch.assert_called_once_with(PROGRAM, [EPISODE], "fresh", None)

    host.fetch_result_queue = None
    GuiFetchMixin._poll_fetch_result(host)
    host._finish_fetch.assert_called_once()


def test_finish_fetch_for_other_program(host: Any) -> None:
    """取得中に別の番組へ切り替えていたら、結果は保存するが表示は変えない。"""
    GuiFetchMixin._finish_fetch(host, OTHER, [EPISODE], "fresh", None)
    host.data_manager.store_episodes.assert_called_once_with(OTHER, [EPISODE])
    host.status_var.set.assert_called_with("「番組B」の一覧取得が完了しました (表示は選択中の番組のまま)。")
    GuiFetchMixin._finish_fetch(host, OTHER, [], "fresh", "接続エラー")
    host.status_var.set.assert_called_with("「番組B」の取得失敗: 接続エラー")
    host.data_manager.store_episodes.assert_called_once()
    host._show_episodes.assert_not_called()
    assert host._refresh_fetch_button_label.call_count == 2


def test_finish_fetch_error_with_cache(host: Any) -> None:
    """取得に失敗したら、キャッシュがあればそれを表示する。"""
    host._cached_episodes_for.return_value = [EPISODE]
    GuiFetchMixin._finish_fetch(host, PROGRAM, [], "fresh", "接続エラー")
    host._show_error_banner.assert_called_once_with("取得に失敗しました: 接続エラー")
    host._update_program_overview.assert_called_once_with(PROGRAM, [EPISODE], "キャッシュ表示")
    host._show_episodes.assert_called_once_with(
        PROGRAM, [EPISODE], message="最新取得に失敗したためキャッシュを表示中 (1 件)"
    )
    host.data_manager.store_episodes.assert_not_called()


def test_finish_fetch_error_without_cache(host: Any) -> None:
    """取得に失敗し、キャッシュも無ければ未取得として表示する。"""
    host._cached_episodes_for.return_value = []
    GuiFetchMixin._finish_fetch(host, PROGRAM, [], "fresh", "接続エラー")
    host._update_program_overview.assert_called_once_with(PROGRAM, None, "取得失敗")
    host._show_episodes.assert_called_once_with(PROGRAM, [], message="一覧は未取得です。取得に失敗しました。")


def test_finish_fetch_success(host: Any) -> None:
    """取得できたら保存して表示し、エピソードがあれば一覧へフォーカスする。"""
    GuiFetchMixin._finish_fetch(host, PROGRAM, [EPISODE], "stale-cache", None)
    host.data_manager.store_episodes.assert_called_once_with(PROGRAM, [EPISODE])
    host._hide_error_banner.assert_called_once_with()
    host._update_program_overview.assert_called_once_with(PROGRAM, [EPISODE], "期限切れキャッシュ")
    host._show_episodes.assert_called_once_with(PROGRAM, [EPISODE], message="期限切れキャッシュで 1 件を表示中")
    host.status_var.set.assert_called_with("「番組A」のエピソード一覧を表示しました (1 件)。")
    host.episode_tree.focus_set.assert_called_once_with()

    host.episode_tree.focus_set.reset_mock()
    GuiFetchMixin._finish_fetch(host, PROGRAM, [], "fresh", None)
    host._show_episodes.assert_called_with(PROGRAM, [], message="最新取得で 0 件を表示中")
    host.episode_tree.focus_set.assert_not_called()


class _ImmediateThread:
    """start でその場で target を動かす Thread の代役。"""

    def __init__(self, target: Any, daemon: bool) -> None:
        self.target = target

    def start(self) -> None:
        self.target()


def test_clear_cache(host: Any) -> None:
    """確認のうえ、別スレッドでキャッシュを消し、結果を UI スレッドへ渡す。"""
    with (
        patch("nhk_radio.gui.fetching.messagebox.askyesno", return_value=True) as ask,
        patch("nhk_radio.gui.fetching.clear_all_cache") as clear,
        patch("nhk_radio.gui.fetching.threading.Thread", _ImmediateThread),
    ):
        GuiFetchMixin._clear_cache(host)
    assert ask.call_args.kwargs["parent"] is host._settings_dialog_parent.return_value
    clear.assert_called_once_with()
    host.status_var.set.assert_called_once_with("キャッシュを削除中...")
    host._set_loading.assert_called_once_with(True)
    host.root.after.assert_called_once_with(0, host._on_cache_cleared_success)


def test_clear_cache_failure(host: Any) -> None:
    """削除に失敗したら、UI スレッドで失敗を伝える。"""
    with (
        patch("nhk_radio.gui.fetching.messagebox.askyesno", return_value=True),
        patch("nhk_radio.gui.fetching.clear_all_cache", side_effect=OSError("使用中")),
        patch("nhk_radio.gui.fetching.threading.Thread", _ImmediateThread),
    ):
        GuiFetchMixin._clear_cache(host)
    delay, callback = host.root.after.call_args.args
    assert delay == 0
    callback()
    host._on_cache_cleared_error.assert_called_once_with("使用中")


def test_clear_cache_does_nothing(host: Any) -> None:
    """取得中や、確認で取り消したときは消さない。"""
    host.loading = True
    with patch("nhk_radio.gui.fetching.messagebox.askyesno") as ask:
        GuiFetchMixin._clear_cache(host)
    ask.assert_not_called()
    host.loading = False
    with (
        patch("nhk_radio.gui.fetching.messagebox.askyesno", return_value=False),
        patch("nhk_radio.gui.fetching.threading.Thread") as thread,
    ):
        GuiFetchMixin._clear_cache(host)
    thread.assert_not_called()
    host._set_loading.assert_not_called()


def test_on_cache_cleared(host: Any) -> None:
    """成功なら画面を初期化し、失敗なら理由を出す。どちらも取得中を解く。"""
    GuiFetchMixin._on_cache_cleared_success(host)
    host.status_var.set.assert_called_with("キャッシュを削除しました。")
    host._reset_ui_state_after_cache_clear.assert_called_once_with()
    GuiFetchMixin._on_cache_cleared_error(host, "使用中")
    host.status_var.set.assert_called_with("キャッシュ削除失敗: 使用中")
    assert host._set_loading.call_args_list == [((False,),), ((False,),)]

