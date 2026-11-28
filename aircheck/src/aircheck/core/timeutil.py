"""日本標準時（JST）基準の現在時刻を扱うユーティリティ。

radiko / NHK の番組表はすべて JST の naive datetime で保持しているため、
「現在時刻」もローカルのタイムゾーンではなく JST で比較する必要がある。
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")


def now_jst() -> datetime:
    """現在時刻を JST の naive datetime で返す。

    Returns:
        tzinfo を持たない JST の現在時刻。
    """
    return datetime.now(JST).replace(tzinfo=None)


def today_jst() -> date:
    """JST での今日の日付を返す。

    Returns:
        JST 基準の今日の日付。
    """
    return now_jst().date()
