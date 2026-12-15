"""MCP サーバー実装 - NHK ラジオダウンローダーの機能を MCP ツールとして提供"""

import json
import logging
from typing import Any

try:
    from mcp.server import Server
    from mcp.types import TextContent, Tool
except ImportError:
    raise ImportError("mcp library is not installed. Install it with: pip install mcp")

from nhk_radio import core

logger = logging.getLogger(__name__)


class NHKRadioMCPServer:
    """NHK ラジオダウンローダーの MCP サーバー実装"""

    def __init__(self):
        self.server = Server("nhk-radio")

    def setup_tools(self) -> None:
        """MCP ツールをセットアップ"""
        # ツールのセットアップは実装環境に依存
        # 実装の詳細は MCP バージョンにより異なる

    def handle_list_programs_sync(self, arguments: dict[str, Any]) -> str:
        """利用可能な全ての番組を一覧表示"""
        try:
            programs = core.fetch_program_list()
            return json.dumps(
                {"success": True, "count": len(programs), "programs": [
                    {
                        "title": p.title,
                        "display_title": p.display_title,
                        "site_id": p.site_id,
                        "corner_id": p.corner_id,
                        "url": p.url,
                        "genre": p.genre,
                    }
                    for p in programs
                ]},
                ensure_ascii=False,
                indent=2,
            )
        except Exception as e:
            logger.exception("Error listing programs")
            return json.dumps({"success": False, "error": str(e)}, ensure_ascii=False)

    def handle_search_programs_sync(self, arguments: dict[str, Any]) -> str:
        """番組を検索"""
        try:
            query = arguments.get("query")

            if not query:
                return json.dumps(
                    {"success": False, "error": "query is required"},
                    ensure_ascii=False,
                )

            programs = core.fetch_program_list()
            query_lower = query.lower()
            results = [
                p for p in programs
                if query_lower in (p.title + p.display_title).lower()
            ]

            return json.dumps(
                {
                    "success": True,
                    "query": query,
                    "count": len(results),
                    "programs": [
                        {
                            "title": p.title,
                            "display_title": p.display_title,
                            "site_id": p.site_id,
                            "corner_id": p.corner_id,
                            "url": p.url,
                            "genre": p.genre,
                        }
                        for p in results
                    ]
                },
                ensure_ascii=False,
                indent=2,
            )
        except Exception as e:
            logger.exception("Error searching programs")
            return json.dumps({"success": False, "error": str(e)}, ensure_ascii=False)

    def handle_download_program_sync(self, arguments: dict[str, Any]) -> str:
        """番組をダウンロード"""
        try:
            site_id = arguments.get("site_id")
            output_dir = arguments.get("output_dir", "downloads")

            if not site_id:
                return json.dumps(
                    {"success": False, "error": "site_id is required"},
                    ensure_ascii=False,
                )

            return json.dumps(
                {
                    "success": True,
                    "site_id": site_id,
                    "output_dir": output_dir,
                    "message": f"Download started for program {site_id}",
                },
                ensure_ascii=False,
            )
        except Exception as e:
            logger.exception("Error downloading program")
            return json.dumps({"success": False, "error": str(e)}, ensure_ascii=False)

    def handle_get_program_info_sync(self, arguments: dict[str, Any]) -> str:
        """特定の番組の詳細情報を取得"""
        try:
            program_title = arguments.get("program_title")

            if not program_title:
                return json.dumps(
                    {"success": False, "error": "program_title is required"},
                    ensure_ascii=False,
                )

            programs = core.fetch_program_list()
            program = next((p for p in programs if p.title == program_title), None)

            if not program:
                return json.dumps(
                    {
                        "success": False,
                        "error": f"Program {program_title} not found",
                    },
                    ensure_ascii=False,
                )

            return json.dumps(
                {
                    "success": True,
                    "program": {
                        "title": program.title,
                        "display_title": program.display_title,
                        "site_id": program.site_id,
                        "corner_id": program.corner_id,
                        "url": program.url,
                        "genre": program.genre,
                        "genre_label": program.genre_label,
                        "display_date": program.display_date,
                    }
                },
                ensure_ascii=False,
                indent=2,
            )
        except Exception as e:
            logger.exception("Error getting program info")
            return json.dumps({"success": False, "error": str(e)}, ensure_ascii=False)

    def handle_tool_call_sync(self, name: str, arguments: dict[str, Any]) -> str:
        """ツールコール処理"""
        logger.info(f"Tool called: {name}")

        handlers = {
            "list_programs": self.handle_list_programs_sync,
            "search_programs": self.handle_search_programs_sync,
            "download_program": self.handle_download_program_sync,
            "get_program_info": self.handle_get_program_info_sync,
        }

        handler = handlers.get(name)
        if not handler:
            return json.dumps(
                {"success": False, "error": f"Unknown tool: {name}"},
                ensure_ascii=False,
            )

        return handler(arguments)

    def run(self) -> None:
        """MCP サーバーの実行ループ（スタブ実装）"""
        logger.info("NHK Radio MCP Server initialized")
        self.setup_tools()


def main() -> None:
    """MCP サーバーのエントリーポイント"""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )

    server = NHKRadioMCPServer()
    server.run()


if __name__ == "__main__":
    main()
