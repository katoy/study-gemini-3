import unittest
from datetime import datetime
from unittest.mock import patch

import pytest

from nhk_radio import text
from nhk_radio.text import SAFE_NAME_MAX_BYTES
from nhk_radio.types import Program


class TextHelpersTest(unittest.TestCase):
    def test_normalize_text(self):
        self.assertEqual(text._normalize_text("　 hello  "), "hello")

    def test_format_onair_date_normalizes_weekday(self):
        self.assertEqual(text._format_onair_date("2024年04月15日(月)放送"), "2024-04-15(月)")
        self.assertEqual(
            text._format_onair_date("2024年04月01日", started_at="2024-04-15T10:00:00+09:00"),
            "2024-04-15(月)",
        )

    def test_format_onair_date_handles_empty_and_invalid_dates(self):
        self.assertEqual(text._format_onair_date(""), "----------(-)")
        self.assertEqual(text._format_onair_date("2024年4月5日特集"), "2024-04-05(金)")
        self.assertEqual(text._format_onair_date("2024年13月40日"), "2024年13月40日")
        self.assertEqual(text._format_onair_date("2024年02月30日"), "2024年02月30日")

    def test_format_episode_date_uses_yyyymmdd_prefix_or_fallback(self):
        self.assertEqual(text._format_episode_date("20240415extra"), "2024-04-15(月)")
        self.assertEqual(text._format_episode_date("2024/04/16"), "2024-04-16(火)")
        self.assertEqual(text._format_episode_date("20240230"), "20240230")

    def test_format_broadcast_time(self):
        self.assertEqual(text._format_broadcast_time(None), "")
        self.assertEqual(text._format_broadcast_time("bad"), "")
        # 1713188400 は JST 2024-04-15 22:40。実行環境のタイムゾーンに依らず JST で表示する (L1)
        self.assertEqual(text._format_broadcast_time(1713188400), "22:40")

    def test_format_duration_handles_variants(self):
        self.assertEqual(text._format_duration(None), "")
        self.assertEqual(text._format_duration(0), "")
        self.assertEqual(text._format_duration(7), "7秒")
        self.assertEqual(text._format_duration(125), "2分5秒")
        self.assertEqual(text._format_duration(3661), "1時間1分1秒")
        self.assertEqual(text._format_duration("bad"), "")

    def test_sortable_day_value(self):
        self.assertEqual(text._sortable_day_value(""), (0, 0))
        self.assertEqual(text._sortable_day_value("20240415"), (1, 738991))
        self.assertEqual(text._sortable_day_value("20241340"), (0, 0))
        self.assertEqual(text._sortable_day_value("2024/04/16"), (1, 738992))
        self.assertEqual(text._sortable_day_value("2024年13月40日"), (0, 0))
        self.assertEqual(text._sortable_day_value("2024年02月30日"), (0, 0))

    def test_sortable_timestamp_value(self):
        valid_iso = text._sortable_timestamp_value("2024-04-15T07:00:00Z")
        self.assertEqual(valid_iso[0], 1)
        self.assertEqual(text._sortable_timestamp_value(None), (0, 0.0))
        self.assertEqual(text._sortable_timestamp_value(""), (0, 0.0))
        self.assertEqual(text._sortable_timestamp_value("1713164400"), (1, 1713164400.0))
        with patch("builtins.float", side_effect=ValueError("bad")):
            self.assertEqual(text._sortable_timestamp_value("1713164400"), (0, 0.0))
        self.assertEqual(text._sortable_timestamp_value("not-a-time"), (0, 0.0))

    def test_sortable_duration_value(self):
        self.assertEqual(text._sortable_duration_value("2分5秒"), (1, 125))
        self.assertEqual(text._sortable_duration_value(""), (0, 0))
        self.assertEqual(text._sortable_duration_value("0秒"), (0, 0))
        self.assertEqual(text._sortable_duration_value("abc"), (0, 0))

    def test_fixed_display_date(self):
        dt = datetime(2024, 4, 15)
        self.assertEqual(text._fixed_display_date(dt), "2024-04-15(月)")

    def test_format_onair_date_variants(self):
        self.assertEqual(text._format_onair_date("2024-04-15"), "2024-04-15(月)")
        self.assertEqual(text._format_onair_date("2024/04/16"), "2024-04-16(火)")
        self.assertEqual(text._format_onair_date("20240417"), "2024-04-17(水)")
        self.assertEqual(text._format_onair_date("2024年4月18日"), "2024-04-18(木)")
        self.assertEqual(text._format_onair_date("不明な日付"), "不明な日付")

    def test_sortable_day_value_invalid_cases(self):
        # YYYYMMDD 形式だが日付として不正
        self.assertEqual(text._sortable_day_value("20240230"), (0, 0))
        # 正規表現にマッチするが datetime 変換で失敗
        self.assertEqual(text._sortable_day_value("2024年13月01日"), (0, 0))
        # 空文字や放送という文字のみ
        self.assertEqual(text._sortable_day_value("放送"), (0, 0))

    def test_sortable_timestamp_value_iso(self):
        # ISO 形式 (UTC)
        ts = text._sortable_timestamp_value("2024-04-15T00:00:00Z")
        self.assertEqual(ts[0], 1)
        self.assertEqual(ts[1], 1713139200.0)
        # ISO 形式 (オフセットあり)
        ts_jst = text._sortable_timestamp_value("2024-04-15T09:00:00+09:00")
        self.assertEqual(ts_jst[1], 1713139200.0)

    def test_program_display_title_cases(self):
        self.assertEqual(text._program_display_title("番組", "番組"), "番組")
        self.assertEqual(text._program_display_title("", "コーナー"), "コーナー")
        self.assertEqual(text._program_display_title("番組", ""), "番組")

    def test_genre_label_and_width_helpers(self):
        self.assertEqual(text._genre_label("language"), "語学")
        self.assertEqual(text._genre_label("unknown"), "未分類")
        program = Program(
            title="番組",
            display_title="番組",
            display_date="2024-04-15(月)",
            site_id="SITE",
            corner_id="01",
            url="https://example.com/program",
            genres=("new_series", "hobby"),
            genre_labels=("新番組", "趣味/教養"),
        )
        self.assertEqual(text._program_genre_labels(program), ("新番組", "趣味/教養"))
        self.assertEqual(text._program_genre_text(program), "新番組 / 趣味/教養")


class TextEdgeCaseTest(unittest.TestCase):
    """表示用の文字列を作る関数の、不正な値や境界の扱い。"""

    def test_program_display_title_combines_title_and_corner(self):
        # text.py: 159 (f"[{title}] {corner}" path)
        result = text._program_display_title("番組A", "コーナーB")
        self.assertEqual(result, "[番組A] コーナーB")

    def test_safe_name_strips_trailing_dots_and_spaces(self):
        # text.py: Windows 互換のため末尾のドット/空白を除去する
        self.assertEqual(text._safe_name("番組A "), "番組A")
        self.assertEqual(text._safe_name("番組A."), "番組A")
        self.assertEqual(text._safe_name("番組A . "), "番組A")
        # 全て除去されて空になった場合は fallback を返す
        self.assertEqual(text._safe_name(". ", fallback="x"), "x")

    def test_format_onair_date_invalid_started_at(self):
        # text.py: 27 (ValueError/TypeError on fromisoformat)
        # started_at が不正な時、onair_date のパースにフォールバックすることを確認
        self.assertEqual(text._format_onair_date("2024-04-15", started_at="invalid"), "2024-04-15(月)")

    def test_program_genre_labels_with_genres(self):
        # text.py: 196 (_program_genres が True で _genre_label が実行)
        program = Program(
            title="P", display_title="P", display_date="D", site_id="S", corner_id="C", url="U",
            genre="music", genre_label="", genres=("music",), genre_labels=()
        )
        labels = text._program_genre_labels(program)
        self.assertIn("音楽", labels)  # music -> 音楽

    def test_format_episode_date_invalid_prefix(self):
        # 99999999_extra で strptime が ValueError になるケース
        formatted = text._format_episode_date("99999999_abc")
        self.assertEqual(formatted, "99999999_abc")


# ── _safe_name (レビュー L5) ─────────────────

@pytest.mark.parametrize("name", ["CON", "con", "PRN", "AUX", "NUL", "COM1", "com9", "LPT1", "LPT9"])
def test_safe_name_avoids_windows_reserved_names(name: str) -> None:
    """Windows の予約名は、末尾に `_` を付けて避ける。"""
    assert text._safe_name(name) == f"{name}_"


def test_safe_name_avoids_reserved_name_with_extension() -> None:
    """拡張子の付いた予約名 (NUL.txt など) も Windows では使えないため避ける。"""
    assert text._safe_name("NUL.txt") == "NUL_.txt"


@pytest.mark.parametrize("name", ["CONSOLE", "COM10", "LPT0", "番組CON", "CON番組"])
def test_safe_name_keeps_names_that_only_contain_reserved_words(name: str) -> None:
    """予約名そのものでない名前は変えない。"""
    assert text._safe_name(name) == name


def test_safe_name_replaces_control_characters() -> None:
    """制御文字 (改行・タブ・NUL など) は `_` に置き換える。"""
    assert text._safe_name("番組\nA\tB\x00C\x7f") == "番組_A_B_C_"


def test_safe_name_truncates_to_max_bytes_on_char_boundary() -> None:
    """UTF-8 で上限バイト数を超える名前は、文字の途中で切らずに詰める。"""
    # 「あ」は UTF-8 で 3 バイト
    name = "あ" * 100
    result = text._safe_name(name)

    assert len(result.encode("utf-8")) <= SAFE_NAME_MAX_BYTES
    assert result == "あ" * (SAFE_NAME_MAX_BYTES // 3)


def test_safe_name_keeps_name_within_max_bytes() -> None:
    """上限ちょうどの名前は変えない。"""
    name = "a" * SAFE_NAME_MAX_BYTES
    assert text._safe_name(name) == name


def test_safe_name_strips_trailing_dot_after_truncation() -> None:
    """詰めた結果の末尾がドットや空白になっても、Windows で使えるよう取り除く。"""
    name = "a" * (SAFE_NAME_MAX_BYTES - 1) + ".b"
    assert text._safe_name(name) == "a" * (SAFE_NAME_MAX_BYTES - 1)


def test_safe_name_keeps_ordinary_names() -> None:
    """普通の名前は従来どおりの結果になる (既存の保存先・ファイル名との照合を保つ)。"""
    assert text._safe_name("番組A") == "番組A"
    assert text._safe_name("番組/A:B") == "番組_A_B"
    assert text._safe_name("　番組A　") == "番組A"


# ── 番組の放送日時 (番組一覧の「放送日時」列) ─────────────────


def _broadcast_program(
    started_at: str | None = None, display_date: str = "", onair_date: str | None = None
) -> Program:
    """放送日時のテスト用の番組を作る。"""
    return Program(
        title="P",
        display_title="P",
        display_date=display_date,
        site_id="S",
        corner_id="01",
        url="U",
        started_at=started_at,
        onair_date=onair_date,
    )


def test_parse_started_at_converts_to_jst() -> None:
    """UTC で来ても JST の日時にする。深夜の放送は JST の日付に繰り上がる。"""
    parsed = text._parse_started_at("2026-12-14T19:00:00Z")
    assert parsed == datetime(2026, 12, 15, 4, 0, tzinfo=text.JST)
    assert parsed is not None and parsed.utcoffset() == text.JST.utcoffset(None)


@pytest.mark.parametrize("started_at", [None, "", "invalid"])
def test_parse_started_at_returns_none_for_missing_or_invalid(started_at: str | None) -> None:
    assert text._parse_started_at(started_at) is None


@pytest.mark.parametrize(
    ("started_at", "expected"),
    [
        ("2026-12-15T06:00:03+09:00", "2026-12-15(火) 06:00"),
        ("2026-12-14T19:00:00Z", "2026-12-15(火) 04:00"),
        # タイムゾーンの無い値はそのままの日時で表示する
        ("2026-12-15T04:00:00", "2026-12-15(火) 04:00"),
    ],
)
def test_format_program_broadcast_uses_started_at(started_at: str, expected: str) -> None:
    """display_date (NHK の放送日表記) より started_at の実際の日時を優先する。"""
    program = _broadcast_program(started_at, display_date="2026-12-14(月)")
    assert text._format_program_broadcast(program) == expected


@pytest.mark.parametrize(
    ("started_at", "display_date", "expected"),
    [
        ("invalid", "2026-12-14(月)", "2026-12-14(月)"),
        (None, "2026-12-14(月)", "2026-12-14(月)"),
        (None, "", "----"),
    ],
)
def test_format_program_broadcast_falls_back_to_display_date(
    started_at: str | None, display_date: str, expected: str
) -> None:
    program = _broadcast_program(started_at, display_date=display_date)
    assert text._format_program_broadcast(program) == expected


def test_program_broadcast_sort_value_prefers_started_at() -> None:
    expected = (1, datetime(2026, 12, 15, 4, 0, tzinfo=text.JST).timestamp())
    assert text._program_broadcast_sort_value(_broadcast_program("2026-12-15T04:00:00+09:00")) == expected
    # タイムゾーンの無い started_at は JST とみなす
    assert text._program_broadcast_sort_value(_broadcast_program("2026-12-15T04:00:00")) == expected


def test_program_broadcast_sort_value_falls_back_to_dates() -> None:
    """started_at が読めなければ display_date、無ければ onair_date の JST 0:00 を使う。"""
    midnight = (1, datetime(2026, 12, 15, tzinfo=text.JST).timestamp())
    assert text._program_broadcast_sort_value(_broadcast_program("invalid", display_date="2026-12-15(火)")) == midnight
    assert text._program_broadcast_sort_value(_broadcast_program(onair_date="2026年12月15日(火)放送")) == midnight
    assert text._program_broadcast_sort_value(_broadcast_program(display_date="----")) == (0, 0.0)
