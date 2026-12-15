"""MCP サーバーのテスト"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nhk_radio.mcp import NHKRadioMCPServer
from nhk_radio.types import Program


@pytest.fixture
def mcp_server():
    """MCP サーバーのインスタンスを作成"""
    return NHKRadioMCPServer()


@pytest.fixture
def sample_programs():
    """サンプル番組データ"""
    return [
        Program(
            title="番組1",
            display_title="番組1",
            display_date="2026-01-15",
            site_id="g1_001",
            corner_id="corner_001",
            url="https://example.com/prog1",
            genre="教養",
            genre_label="教養番組",
        ),
        Program(
            title="番組2",
            display_title="番組2",
            display_date="2026-01-16",
            site_id="g2_001",
            corner_id="corner_002",
            url="https://example.com/prog2",
            genre="娯楽",
            genre_label="娯楽番組",
        ),
    ]


def test_list_programs(mcp_server, sample_programs):
    """list_programs ツールのテスト"""
    with patch("nhk_radio.mcp.core.fetch_program_list") as mock_fetch:
        mock_fetch.return_value = sample_programs

        result = mcp_server.handle_list_programs_sync({})
        result_data = json.loads(result)

        assert result_data["success"] is True
        assert result_data["count"] == 2
        assert len(result_data["programs"]) == 2


def test_search_programs(mcp_server, sample_programs):
    """search_programs ツールのテスト"""
    with patch("nhk_radio.mcp.core.fetch_program_list") as mock_fetch:
        mock_fetch.return_value = sample_programs

        result = mcp_server.handle_search_programs_sync(
            {"query": "番組1"}
        )
        result_data = json.loads(result)

        assert result_data["success"] is True
        assert result_data["query"] == "番組1"
        assert result_data["count"] == 1
        assert result_data["programs"][0]["title"] == "番組1"


def test_search_programs_no_query(mcp_server):
    """search_programs ツール - query なしのテスト"""
    result = mcp_server.handle_search_programs_sync({})
    result_data = json.loads(result)

    assert result_data["success"] is False
    assert "query is required" in result_data["error"]


def test_get_program_info(mcp_server, sample_programs):
    """get_program_info ツールのテスト"""
    with patch("nhk_radio.mcp.core.fetch_program_list") as mock_fetch:
        mock_fetch.return_value = sample_programs

        result = mcp_server.handle_get_program_info_sync(
            {"program_title": "番組1"}
        )
        result_data = json.loads(result)

        assert result_data["success"] is True
        assert result_data["program"]["title"] == "番組1"


def test_get_program_info_not_found(mcp_server):
    """get_program_info ツール - 見つからないテスト"""
    with patch("nhk_radio.mcp.core.fetch_program_list") as mock_fetch:
        mock_fetch.return_value = []

        result = mcp_server.handle_get_program_info_sync(
            {"program_title": "nonexistent"}
        )
        result_data = json.loads(result)

        assert result_data["success"] is False
        assert "not found" in result_data["error"]


def test_download_program(mcp_server):
    """download_program ツールのテスト"""
    result = mcp_server.handle_download_program_sync(
        {"site_id": "g1_001", "output_dir": "downloads"}
    )
    result_data = json.loads(result)

    assert result_data["success"] is True
    assert result_data["site_id"] == "g1_001"
    assert result_data["output_dir"] == "downloads"


def test_download_program_no_id(mcp_server):
    """download_program ツール - site_id なしのテスト"""
    result = mcp_server.handle_download_program_sync({})
    result_data = json.loads(result)

    assert result_data["success"] is False
    assert "site_id is required" in result_data["error"]


def test_handle_tool_call(mcp_server, sample_programs):
    """handle_tool_call メソッドのテスト"""
    with patch("nhk_radio.mcp.core.fetch_program_list") as mock_fetch:
        mock_fetch.return_value = sample_programs

        result = mcp_server.handle_tool_call_sync("list_programs", {})
        result_data = json.loads(result)
        assert result_data["success"] is True


def test_handle_tool_call_unknown(mcp_server):
    """handle_tool_call メソッド - 未知のツール"""
    result = mcp_server.handle_tool_call_sync("unknown_tool", {})
    result_data = json.loads(result)

    assert result_data["success"] is False
    assert "Unknown tool" in result_data["error"]


def test_setup_tools(mcp_server):
    """setup_tools メソッドのテスト"""
    mcp_server.setup_tools()

    # サーバーに tools が追加されたことを確認
    # (内部実装に基づく)
    assert mcp_server.server is not None


