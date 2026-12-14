"""types.py (番組とエピソードのデータ型) のテスト。"""

from nhk_radio.types import _normalize_string_tuple


def test_normalize_string_tuple_iterable() -> None:
    """反復可能な値は、順番を保ったタプルにする。"""
    assert _normalize_string_tuple(["a", "b", "c"]) == ("a", "b", "c")


def test_normalize_string_tuple_iterable_empty() -> None:
    """空の値で fallback が無ければ、空のタプルにする。"""
    assert _normalize_string_tuple([]) == ()


def test_normalize_string_tuple_with_fallback() -> None:
    """値が無ければ fallback だけを使う。"""
    assert _normalize_string_tuple([], fallback="fallback_val") == ("fallback_val",)


def test_normalize_string_tuple_dedup_with_fallback() -> None:
    """fallback がすでに値に含まれていれば、重ねて足さない。"""
    assert _normalize_string_tuple(["a"], fallback="a") == ("a",)


def test_normalize_string_tuple_ignores_non_iterable() -> None:
    """文字列でも反復可能でもない値は無視し、fallback だけを使う。"""
    assert _normalize_string_tuple(None) == ()
    assert _normalize_string_tuple(42, fallback="既定") == ("既定",)


def test_normalize_string_tuple_with_string() -> None:
    """文字列は 1 文字ずつに分けず、1 つの値として扱う。"""
    assert _normalize_string_tuple("test") == ("test",)
