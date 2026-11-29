from __future__ import annotations

import base64
import re
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest
from pytest_httpx import HTTPXMock

from aircheck.services.radiko import RADIKO_AUTH_KEY, RadikoClient, RadikoError, strip_html


def test_radiko_authenticate_and_partialkey(httpx_mock: HTTPXMock):
    offset, length = 10, 16
    expected_pk = base64.b64encode(RADIKO_AUTH_KEY[offset : offset + length]).decode("ascii")

    httpx_mock.add_response(
        url="https://radiko.jp/v2/api/auth1",
        headers={
            "x-radiko-authtoken": "test-token-123",
            "x-radiko-keyoffset": str(offset),
            "x-radiko-keylength": str(length),
        },
        text="ok",
    )
    httpx_mock.add_response(
        url="https://radiko.jp/v2/api/auth2",
        text="JP13,東京都,tokyo Japan\n",
    )

    with httpx.Client() as http_client:
        client = RadikoClient(client=http_client)
        res = client.authenticate()
        assert res.auth_token == "test-token-123"
        assert res.area_id == "JP13"

    req2 = httpx_mock.get_requests()[1]
    assert req2.headers["x-radiko-partialkey"] == expected_pk
    assert req2.headers["x-radiko-authtoken"] == "test-token-123"


def test_radiko_detect_area_and_stations(httpx_mock: HTTPXMock):
    httpx_mock.add_response(
        url="https://radiko.jp/area",
        text='document.write(\'<span class="JP27">OSAKA JAPAN</span>\');',
    )
    httpx_mock.add_response(
        url="https://radiko.jp/v3/station/list/JP27.xml",
        text="""<?xml version="1.0" encoding="UTF-8"?>
        <stations area_id="JP27" area_name="OSAKA JAPAN">
          <station>
            <id>ABC</id>
            <name>ABCラジオ</name>
            <areafree>1</areafree>
            <timefree>1</timefree>
            <logo width="224" height="100" align="center">https://radiko.jp/logo/abc.png</logo>
          </station>
        </stations>""",
    )

    with httpx.Client() as http_client:
        client = RadikoClient(client=http_client)
        area = client.detect_area()
        assert area == "JP27"
        stations = client.get_stations(area)
        assert len(stations) == 1
        assert stations[0].station_id == "ABC"
        assert stations[0].name == "ABCラジオ"
        assert stations[0].areafree is True
        assert stations[0].timefree is True


def test_radiko_programs_and_streams(httpx_mock: HTTPXMock):
    httpx_mock.add_response(
        url="https://radiko.jp/v3/program/date/20261128/JP13.xml",
        text="""<?xml version="1.0" encoding="UTF-8"?>
        <radiko>
          <stations>
            <station id="TBS">
              <name>TBSラジオ</name>
              <progs>
                <prog ft="20261128010000" to="20261128030000">
                  <title>深夜のテスト放送</title>
                  <pfm>パーソナリティA</pfm>
                  <desc>&lt;p&gt;詳細説明&lt;/p&gt;</desc>
                  <ts_in_ng>0</ts_in_ng>
                  <ts_out_ng>0</ts_out_ng>
                </prog>
              </progs>
            </station>
          </stations>
        </radiko>""",
    )
    httpx_mock.add_response(
        url="https://radiko.jp/v2/api/auth1",
        headers={
            "x-radiko-authtoken": "tok-xyz",
            "x-radiko-keyoffset": "0",
            "x-radiko-keylength": "16",
        },
    )
    httpx_mock.add_response(url="https://radiko.jp/v2/api/auth2", text="JP13,Tokyo\n")
    httpx_mock.add_response(
        url="https://radiko.jp/v2/station/stream_smh_multi/TBS.xml",
        text="""<?xml version="1.0" encoding="UTF-8"?>
        <urls>
          <item areafree="0" timefree="0">
            <playlist_create_url>https://example.radiko/live/TBS.m3u8</playlist_create_url>
          </item>
        </urls>""",
    )

    with httpx.Client() as http_client:
        client = RadikoClient(client=http_client)
        progs = client.get_programs_by_date("JP13", date(2026, 11, 28), station_id="TBS")
        assert len(progs) == 1
        assert progs[0].title == "深夜のテスト放送"
        assert progs[0].description == "詳細説明"
        assert progs[0].can_timefree is True

        live_url, headers = client.get_live_stream("TBS")
        assert live_url == "https://example.radiko/live/TBS.m3u8"
        assert headers["X-Radiko-AuthToken"] == "tok-xyz"

        # タイムフリー: v3 の局別ストリーム一覧から timefree=1 かつエリア制限に合う URL を選ぶ
        httpx_mock.add_response(
            url="https://radiko.jp/v3/station/stream/pc_html5/TBS.xml",
            text="""<urls>
              <url areafree="0" timefree="0"><playlist_create_url>https://live.example/so</playlist_create_url></url>
              <url areafree="1" timefree="1"><playlist_create_url>https://tf-c.example/tf/playlist.m3u8</playlist_create_url></url>
              <url areafree="0" timefree="1"><playlist_create_url></playlist_create_url></url>
              <url areafree="0" timefree="1"><playlist_create_url>https://tf-f.example/tf/playlist.m3u8</playlist_create_url></url>
            </urls>""",
        )
        tf_url, tf_headers = client.get_timefree_stream(
            "TBS", datetime(2026, 11, 28, 1, 0, 0), datetime(2026, 11, 28, 3, 0, 0)
        )
        parsed = httpx.URL(tf_url)
        assert f"{parsed.scheme}://{parsed.host}{parsed.path}" == "https://tf-f.example/tf/playlist.m3u8"
        q = parsed.params
        assert q["station_id"] == "TBS"
        assert q["ft"] == q["start_at"] == "20261128010000"
        assert q["to"] == q["end_at"] == "20261128030000"
        assert q["type"] == "b"
        assert len(q["lsid"]) == 32
        assert tf_headers == {"X-Radiko-AuthToken": "tok-xyz", "X-Radiko-AreaId": "JP13"}


def test_radiko_premium_login(httpx_mock: HTTPXMock):
    httpx_mock.add_response(url="https://radiko.jp/ap/member/webapi/member/login", text="ok")
    httpx_mock.add_response(
        url="https://radiko.jp/ap/member/webapi/member/login/check",
        json={"status": "200", "areafree": "1"},
    )
    with httpx.Client() as http_client:
        client = RadikoClient(client=http_client)
        assert client.login("test@example.com", "secret") is True
        assert client.is_premium is True


def test_radiko_edge_and_error_paths(httpx_mock: HTTPXMock):
    assert strip_html("") == ""
    assert len(RadikoClient.list_areas()) == 47
    assert len(RadikoClient.available_dates()) == 8

    # Login non-200, check_login non-200, check_login bad JSON, logout error
    httpx_mock.add_response(url="https://radiko.jp/ap/member/webapi/member/login", status_code=500)
    httpx_mock.add_response(url="https://radiko.jp/ap/member/webapi/member/login/check", status_code=500)
    httpx_mock.add_response(url="https://radiko.jp/ap/member/webapi/member/login/check", text="not-json")
    httpx_mock.add_exception(httpx.ConnectError("offline"), url="https://radiko.jp/ap/member/webapi/member/logout")

    # detect_area fallback regex & default JP13
    httpx_mock.add_response(url="https://radiko.jp/area", text="area is JP40")
    httpx_mock.add_response(url="https://radiko.jp/area", text="no area here")

    # authenticate missing headers & non-JP area fallback
    httpx_mock.add_response(url="https://radiko.jp/v2/api/auth1", headers={})
    httpx_mock.add_response(
        url="https://radiko.jp/v2/api/auth1",
        headers={"x-radiko-authtoken": "t1", "x-radiko-keyoffset": "0", "x-radiko-keylength": "8"},
    )
    httpx_mock.add_response(url="https://radiko.jp/v2/api/auth2", text="UNKNOWN,foo\n")

    # get_stations: empty id skipped, fallback first logo when no width=224
    httpx_mock.add_response(
        url="https://radiko.jp/v3/station/list/JP13.xml",
        text="""<stations>
            <station><id></id><name>skip</name></station>
            <station><id>TBS</id><name>TBS</name><logo width="100">https://logo/small.png</logo></station>
        </stations>""",
    )

    # get_programs_by_date: filter other station, missing ft/to, bad date
    httpx_mock.add_response(
        url="https://radiko.jp/v3/program/date/20261128/JP13.xml",
        text="""<radiko><stations>
            <station id="OTHER"><name>Other</name><progs/></station>
            <station id="TBS"><name>TBS</name><progs>
                <prog ft="" to=""><title>skip1</title></prog>
                <prog ft="bad" to="bad"><title>skip2</title></prog>
            </progs></station>
        </stations></radiko>""",
    )

    # get_live_stream: empty playlist_create_url skipped & no url raises RadikoError
    httpx_mock.add_response(
        url="https://radiko.jp/v2/station/stream_smh_multi/EMPTY.xml",
        text="<urls><item><playlist_create_url></playlist_create_url></item></urls>",
    )

    with httpx.Client() as http_client:
        client = RadikoClient(client=http_client)
        assert client.login("a", "b") is False
        assert client.check_login() is False
        assert client.check_login() is False
        client.logout()

        assert client.detect_area() == "JP40"
        assert client.detect_area() == "JP40"  # TTL キャッシュが効く
        assert client.detect_area(force=True) == "JP13"

        with pytest.raises(RadikoError):
            client.authenticate()
        auth = client.authenticate()
        assert auth.area_id == "JP13"

        sts = client.get_stations("JP13")
        assert len(sts) == 1 and sts[0].logo_url == "https://logo/small.png"

        progs = client.get_programs_by_date("JP13", date(2026, 11, 28), station_id="TBS")
        assert progs == []

        with pytest.raises(RadikoError):
            client.get_live_stream("EMPTY")

    # Owns client close path
    owned = RadikoClient()
    owned.close()


def test_list_areas_include_all():
    # 「全国」は先頭に追加し、47 都道府県はその後ろに続く
    areas = RadikoClient.list_areas(include_all=True)
    assert (areas[0].area_id, areas[0].name) == ("all", "全国")
    assert len(areas) == 48
    assert RadikoClient.list_areas()[0].area_id == "JP1"


def test_get_stations_all_uses_region_full(httpx_mock):
    httpx_mock.add_response(
        url="https://radiko.jp/v3/station/region/full.xml",
        text="""<?xml version="1.0" encoding="UTF-8" ?>
        <region>
          <stations region_id="hokkaido-tohoku" region_name="北海道・東北">
            <station><id>HBC</id><name>ＨＢＣラジオ</name>
              <areafree>1</areafree><timefree>1</timefree>
              <logo width="224" height="100" align="center">https://logo/HBC.png</logo>
              <area_id>JP1</area_id>
            </station>
          </stations>
          <stations region_id="zenkoku" region_name="全国">
            <station><id>RN1</id><name>ラジオNIKKEI第1</name>
              <areafree>0</areafree><timefree>1</timefree>
              <area_id>JP13</area_id>
            </station>
            <station><id>HBC</id><name>重複</name><area_id>JP1</area_id></station>
            <station><id>NOAREA</id><name>エリアなし</name></station>
            <station><id></id><name>IDなし</name></station>
          </stations>
        </region>""",
    )
    with httpx.Client() as http_client:
        stations = RadikoClient(client=http_client).get_stations("all")
    assert [s.station_id for s in stations] == ["HBC", "RN1", "NOAREA"]
    # 番組表取得に使うため、各局の本来のエリア ID を保持する
    assert [s.area_id for s in stations] == ["JP1", "JP13", "JP13"]
    assert stations[0].logo_url == "https://logo/HBC.png"
    assert stations[0].areafree is True and stations[1].areafree is False


def test_timefree_stream_fallback_url(httpx_mock: HTTPXMock):
    # 局別ストリーム一覧が取得できない／該当が無い場合は既定のタイムフリー URL を使う
    httpx_mock.add_response(
        url="https://radiko.jp/v2/api/auth1",
        headers={"x-radiko-authtoken": "tok", "x-radiko-keyoffset": "0", "x-radiko-keylength": "16"},
    )
    httpx_mock.add_response(url="https://radiko.jp/v2/api/auth2", text="JP27,Osaka\n")
    httpx_mock.add_response(url="https://radiko.jp/v3/station/stream/pc_html5/ABC.xml", status_code=404)
    httpx_mock.add_response(url="https://radiko.jp/v3/station/stream/pc_html5/MBS.xml", text="<urls/>")
    with httpx.Client() as http_client:
        client = RadikoClient(client=http_client)
        for sid in ("ABC", "MBS"):
            url, headers = client.get_timefree_stream(sid, datetime(2026, 11, 28, 1), datetime(2026, 11, 28, 2))
            assert url.startswith("https://tf-f-rpaa-radiko.smartstream.ne.jp/tf/playlist.m3u8?")
            assert headers["X-Radiko-AreaId"] == "JP27"


def _tf_media_playlist(times: list[str]) -> str:
    body = "".join(f"#EXTINF:5.000,\nhttps://seg.example/{t}.aac\n" for t in times)
    return f"#EXTM3U\n#EXT-X-TARGETDURATION:5\n#EXT-X-MEDIA-SEQUENCE:1\n{body}"


def test_get_timefree_record_source_builds_full_playlist(httpx_mock: HTTPXMock, tmp_path, monkeypatch):
    # 録音用: seek を 300 秒ずつ進めて全区間のセグメントを集め、ENDLIST 付きのローカル VOD プレイリストを作る
    from aircheck.services import radiko as radiko_mod

    monkeypatch.setattr(radiko_mod.tempfile, "gettempdir", lambda: str(tmp_path))
    httpx_mock.add_response(
        url="https://radiko.jp/v2/api/auth1",
        headers={"x-radiko-authtoken": "tok", "x-radiko-keyoffset": "0", "x-radiko-keylength": "16"},
    )
    httpx_mock.add_response(url="https://radiko.jp/v2/api/auth2", text="JP13,Tokyo\n")
    httpx_mock.add_response(url="https://radiko.jp/v3/station/stream/pc_html5/TBS.xml", text="<urls/>")
    seeks: list[str] = []

    def _master(request: httpx.Request) -> httpx.Response:
        seek = request.url.params["seek"]
        seeks.append(seek)
        assert request.url.params["l"] == "300"
        assert request.headers["X-Radiko-AuthToken"] == "tok"
        return httpx.Response(200, text=f"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nhttps://media.example/{seek}\n")

    httpx_mock.add_callback(_master, url=re.compile(r"^https://tf-f-rpaa-radiko\.smartstream\.ne\.jp/tf/playlist\.m3u8\?.*"), is_reusable=True)
    httpx_mock.add_response(url="https://media.example/20261128213000", text=_tf_media_playlist(["a", "b"]))
    # 区間の境目で重複したセグメントは 1 回だけ使う
    httpx_mock.add_response(url="https://media.example/20261128213500", text=_tf_media_playlist(["b", "c"]))
    httpx_mock.add_response(url="https://media.example/20261128214000", text="#EXTM3U\n#EXT-X-STREAM-INF:X\n")

    with httpx.Client() as http_client:
        client = RadikoClient(client=http_client)
        path, headers = client.get_timefree_record_source(
            "TBS", datetime(2026, 11, 28, 21, 30), datetime(2026, 11, 28, 21, 41)
        )
    assert sorted(seeks) == ["20261128213000", "20261128213500", "20261128214000"]
    assert headers == {}
    text = Path(path).read_text(encoding="utf-8")
    assert Path(path).parent == tmp_path and path.endswith(".m3u8")
    assert text.startswith("#EXTM3U\n") and text.rstrip().endswith("#EXT-X-ENDLIST")
    assert "#EXT-X-PLAYLIST-TYPE:VOD" in text
    assert [line for line in text.splitlines() if line.startswith("https://")] == [
        "https://seg.example/a.aac",
        "https://seg.example/b.aac",
        "https://seg.example/c.aac",
    ]


def test_get_timefree_record_source_no_segments(httpx_mock: HTTPXMock):
    httpx_mock.add_response(
        url="https://radiko.jp/v2/api/auth1",
        headers={"x-radiko-authtoken": "tok", "x-radiko-keyoffset": "0", "x-radiko-keylength": "16"},
    )
    httpx_mock.add_response(url="https://radiko.jp/v2/api/auth2", text="JP13,Tokyo\n")
    httpx_mock.add_response(url="https://radiko.jp/v3/station/stream/pc_html5/TBS.xml", text="<urls/>")
    httpx_mock.add_response(
        url=re.compile(r"^https://tf-f-rpaa-radiko\.smartstream\.ne\.jp/tf/playlist\.m3u8\?.*"),
        text="#EXTM3U\n",
    )
    with httpx.Client() as http_client:
        client = RadikoClient(client=http_client)
        with pytest.raises(RadikoError):
            client.get_timefree_record_source("TBS", datetime(2026, 11, 28, 21, 30), datetime(2026, 11, 28, 21, 31))
