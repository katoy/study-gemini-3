from __future__ import annotations

from datetime import date, datetime

import httpx
import pytest
from pytest_httpx import HTTPXMock

from aircheck.services.radiru import (
    CONFIG_WEB_URL,
    ONDEMAND_NEW_ARRIVALS_URL,
    ONDEMAND_SERIES_URL,
    RadiruClient,
    RadiruError,
)

SAMPLE_CONFIG_XML = """<?xml version="1.0" encoding="UTF-8"?>
<radiru_config>
  <url_program_day>//api.nhk.jp/r8/pg/date/{service}/{area}/[YYYY-MM-DD].json</url_program_day>
  <stream_url>
    <data>
      <areajp>東京</areajp>
      <area>tokyo</area>
      <areakey>130</areakey>
      <r1hls>https://nhk.example/tokyo_r1.m3u8</r1hls>
      <r2hls>https://nhk.example/r2.m3u8</r2hls>
      <fmhls>https://nhk.example/tokyo_fm.m3u8</fmhls>
    </data>
  </stream_url>
</radiru_config>
"""


def test_radiru_config_stations_and_schedule(httpx_mock: HTTPXMock):
    httpx_mock.add_response(url=CONFIG_WEB_URL, text=SAMPLE_CONFIG_XML)
    httpx_mock.add_response(
        url="https://api.nhk.jp/r8/pg/date/r1/130/2026-11-28.json",
        json={
            "r1": {
                "publication": [
                    {
                        "name": "マイあさ！土曜５時台",
                        "description": "短い説明",
                        "detailedDescription": {"epg200": "朝のニュース（詳細）"},
                        "about": {"identifierGroup": {"radioEpisodeName": "土曜版"}},
                        "misc": {"actList": [{"name": "キャスターA"}, {"name": "キャスターB"}, "bad"]},
                        "startDate": "2026-11-28T05:00:03+09:00",
                        "endDate": "2026-11-28T05:55:00+09:00",
                    }
                ]
            }
        },
    )
    # FM はサービス ID r3 で取得する
    httpx_mock.add_response(
        url="https://api.nhk.jp/r8/pg/date/r3/130/2026-11-28.json",
        json={
            "r3": {
                "publication": [
                    {
                        "name": "FM番組",
                        "description": "説明のみ",
                        "startDate": "2026-11-28T06:00:00+09:00",
                        "endDate": "2026-11-28T07:00:00+09:00",
                    }
                ]
            }
        },
    )

    with httpx.Client() as http_client:
        client = RadiruClient(client=http_client)
        areas = client.list_areas()
        assert len(areas) == 1
        assert areas[0].area_id == "tokyo"

        stations = client.get_stations("tokyo")
        # 公式 XML に r2hls が残っていても、放送終了した NHK ラジオ第 2 は一覧に出さない
        assert [st.channel_key for st in stations] == ["r1", "fm"]
        assert stations[0].stream_url == "https://nhk.example/tokyo_r1.m3u8"
        # 局カードには NHK AM / NHK FM の公式チャンネルロゴを使う
        assert "badge_2026am" in stations[0].logo_url and "badge_2026fm" in stations[1].logo_url

        progs = client.get_programs_by_date("tokyo", "r1", date(2026, 11, 28))
        assert len(progs) == 1
        assert progs[0].title == "マイあさ！土曜５時台"
        assert progs[0].sub_title == "土曜版"
        assert progs[0].description == "朝のニュース（詳細）"
        assert progs[0].performer == "キャスターA、キャスターB"
        assert progs[0].start_time == datetime(2026, 11, 28, 5, 0, 3)
        assert progs[0].end_time == datetime(2026, 11, 28, 5, 55)

        fm = client.get_programs_by_date("tokyo", "fm", date(2026, 11, 28))
        assert [(p.title, p.description, p.performer) for p in fm] == [("FM番組", "説明のみ", "")]


def test_radiru_ondemand(httpx_mock: HTTPXMock):
    httpx_mock.add_response(
        url=ONDEMAND_NEW_ARRIVALS_URL,
        json={
            "corners": [
                {
                    "series_site_id": "1234",
                    "corner_site_id": "01",
                    "title": "ラジオ英会話",
                    "corner_name": "最新回",
                }
            ]
        },
    )
    httpx_mock.add_response(
        url=f"{ONDEMAND_SERIES_URL}?site_id=1234&corner_site_id=01",
        json={
            "title": "ラジオ英会話",
            "episodes": [
                {
                    "program_title": "Lesson 101",
                    "stream_url": "https://nhk.example/od/lesson101.m3u8",
                    "onair_date": "11月28日放送",
                    "duration": 900,
                }
            ],
        },
    )

    with httpx.Client() as http_client:
        client = RadiruClient(client=http_client)
        series = client.get_ondemand_series()
        assert len(series) == 1
        assert series[0].display_title == "ラジオ英会話 最新回"

        episodes = client.get_ondemand_episodes("1234", "01")
        assert len(episodes) == 1
        assert episodes[0].episode_title == "Lesson 101"
        assert episodes[0].stream_url == "https://nhk.example/od/lesson101.m3u8"


def test_radiru_all_area_fallbacks_and_edge_cases(httpx_mock: HTTPXMock):
    assert len(RadiruClient.available_dates()) == 8

    # Fallback areas when config_web.xml fails
    httpx_mock.add_exception(httpx.ConnectError("down"), url=CONFIG_WEB_URL)
    with httpx.Client() as http_client:
        c_fail = RadiruClient(client=http_client)
        areas = c_fail.list_areas(include_all=True)
        assert areas[0].area_id == "all"
        assert len(areas) == 9

    # url_program_day が無い設定（既定の r8 URL を使う）、全エリア、hls 欠落のケース
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <radiru_config>
      <stream_url>
        <data>
          <areajp>東京</areajp><area>tokyo</area><areakey>130</areakey>
          <r1hls>https://nhk.example/t_r1.m3u8</r1hls>
          <r2hls>https://nhk.example/r2.m3u8</r2hls>
          <fmhls></fmhls>
        </data>
        <data>
          <areajp>大阪</areajp><area>osaka</area><areakey>270</areakey>
          <r1hls>https://nhk.example/o_r1.m3u8</r1hls>
          <r2hls>https://nhk.example/r2.m3u8</r2hls>
          <fmhls>https://nhk.example/o_fm.m3u8</fmhls>
        </data>
      </stream_url>
    </radiru_config>"""
    httpx_mock.add_response(url=CONFIG_WEB_URL, text=xml)
    httpx_mock.add_response(
        url="https://api.nhk.jp/r8/pg/date/r1/130/2026-11-28.json",
        json={"r1": {"publication": "not-a-list"}},
    )
    httpx_mock.add_response(
        url="https://api.nhk.jp/r8/pg/date/r1/130/2026-11-29.json",
        json={
            "r1": {
                "publication": [
                    "not-a-dict",
                    {"name": "skip_empty_time", "startDate": "", "endDate": ""},
                    {"name": "skip_bad_time", "startDate": "bad", "endDate": "bad"},
                ]
            }
        },
    )
    httpx_mock.add_response(
        url="https://api.nhk.jp/r8/pg/date/r1/130/2026-11-30.json",
        json={"r1": "not-a-dict"},
    )
    httpx_mock.add_response(
        url=ONDEMAND_NEW_ARRIVALS_URL,
        json={"corners": ["not-a-dict", {"series_site_id": "", "title": "no-id"}]},
    )
    httpx_mock.add_response(
        url=f"{ONDEMAND_SERIES_URL}?site_id=1",
        json={"title": "S", "episodes": ["not-a-dict", {"stream_url": ""}]},
    )

    with httpx.Client() as http_client:
        c = RadiruClient(client=http_client)
        assert c.list_areas(include_all=True)[0].area_id == "all"
        all_sts = c.get_stations("all")
        # 東京 R1、大阪 R1、大阪 FM（R2 は放送終了のため除外）
        assert [st.channel_key for st in all_sts] == ["r1", "r1", "fm"]
        assert ["badge_2026am" in st.logo_url or "badge_2026fm" in st.logo_url for st in all_sts] == [True] * 3
        assert len(c.get_stations("tokyo")) == 1  # fm は空、r2 は放送終了のため除外
        with pytest.raises(RadiruError):
            c.get_stations("unknown_area")

        assert c.get_programs_by_date("unknown_area", "r1", date(2026, 11, 28)) == []
        assert c.get_programs_by_date("tokyo", "r1", date(2026, 11, 28)) == []
        assert c.get_programs_by_date("tokyo", "r1", date(2026, 11, 29)) == []
        assert c.get_programs_by_date("tokyo", "r1", date(2026, 11, 30)) == []
        assert c.get_ondemand_series() == []
        assert c.get_ondemand_episodes("1") == []

    owned = RadiruClient()
    owned.close()


def test_parse_ondemand_start_time():
    from datetime import datetime

    from aircheck.services.radiru import parse_ondemand_start_time

    assert parse_ondemand_start_time(
        onair_date="8月11日(月)午後7:25放送",
        closing_date="2025年8月18日(月)午後7:40配信終了",
    ) == datetime(2025, 8, 11, 19, 25, 0)
    assert parse_ondemand_start_time(
        aa_contents_id="[radio]r1;20250811192500;001",
    ) == datetime(2025, 8, 11, 19, 25, 0)
    assert parse_ondemand_start_time(
        start_time_raw="2025-08-11T19:25:00+09:00",
    ) == datetime(2025, 8, 11, 19, 25, 0)
    assert parse_ondemand_start_time(onair_date="2025年8月11日 午前0:05放送") == datetime(
        2025, 8, 11, 0, 5, 0
    )
    assert parse_ondemand_start_time(onair_date="") is None
