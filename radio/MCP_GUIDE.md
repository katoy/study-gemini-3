# MCP サーバー実装ガイド

## 概要

このプロジェクトは **Model Context Protocol (MCP)** サーバーとして実装されており、AI アシスタント（Claude など）から NHK ラジオダウンローダーの機能を利用できます。

## セットアップ

### 1. MCP ライブラリのインストール

```bash
pip install mcp
```

### 2. AI クライアント別設定

#### **Claude Desktop**

Claude Desktop の設定ファイルに以下を追加します：

```json
{
  "mcpServers": {
    "nhk-radio": {
      "command": "python",
      "args": ["-m", "nhk_radio.mcp"],
      "description": "NHK ラジオダウンローダー MCP サーバー"
    }
  }
}
```

**設定ファイルの場所:**
- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`
- Linux: `~/.config/Claude/claude_desktop_config.json`

---

#### **Google Gemini API (Agent Builder)**

Google Cloud の Agent Builder で MCP サーバーを統合します：

**環境構築:**
```bash
# Google Cloud SDK をインストール
gcloud init

# 必要な API を有効化
gcloud services enable aiplatform.googleapis.com

# 認証情報を設定
gcloud auth application-default login
```

**Agent Builder での統合:**

1. [Google Cloud Console](https://console.cloud.google.com) を開く
2. **Agent Builder** > **Create Agent** を選択
3. **Tools** セクションで **Add Tool** をクリック
4. **Custom Tool** を選択
5. 以下の設定を入力：

```yaml
Name: nhk-radio-mcp
Type: Custom Integration
Integration Type: MCP
Server Configuration:
  command: python
  args:
    - "-m"
    - "nhk_radio.mcp"
  cwd: /path/to/radio/project
```

**Python コード例（Gemini API 経由）:**

```python
import anthropic

client = anthropic.Anthropic()

# MCP サーバーを通じたツール呼び出し
response = client.messages.create(
    model="claude-opus-5",
    max_tokens=1024,
    tools=[
        {
            "type": "custom",
            "name": "nhk-radio",
            "description": "NHK ラジオダウンローダー",
        }
    ],
    messages=[
        {
            "role": "user",
            "content": "NHK ラジオの全番組を一覧表示してください"
        }
    ]
)

print(response.content)
```

---

#### **OpenAI GPT-4 Codex**

OpenAI API で MCP サーバーを使用します：

**セットアップ:**

```bash
# OpenAI CLI をインストール
pip install openai

# API キーを設定
export OPENAI_API_KEY="your-api-key"
```

**MCP ラッパースクリプト（`wrapper.py`）:**

```python
#!/usr/bin/env python3
"""OpenAI Codex と MCP サーバーの統合"""

import json
import subprocess
from typing import Any

from openai import OpenAI

client = OpenAI()


def call_mcp_tool(tool_name: str, arguments: dict) -> str:
    """MCP サーバーのツールを呼び出す"""
    mcp_server = __import__("nhk_radio.mcp", fromlist=["NHKRadioMCPServer"])
    server = mcp_server.NHKRadioMCPServer()

    if tool_name == "list_programs":
        return server.handle_list_programs_sync(arguments)
    elif tool_name == "search_programs":
        return server.handle_search_programs_sync(arguments)
    elif tool_name == "get_program_info":
        return server.handle_get_program_info_sync(arguments)
    elif tool_name == "download_program":
        return server.handle_download_program_sync(arguments)
    else:
        return json.dumps({"error": f"Unknown tool: {tool_name}"})


def main():
    tools = [
        {
            "type": "function",
            "function": {
                "name": "list_programs",
                "description": "利用可能な全ての番組を一覧表示",
                "parameters": {
                    "type": "object",
                    "properties": {},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_programs",
                "description": "番組をキーワードで検索",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "検索キーワード",
                        }
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_program_info",
                "description": "特定の番組の詳細情報を取得",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "program_title": {
                            "type": "string",
                            "description": "番組タイトル",
                        }
                    },
                    "required": ["program_title"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "download_program",
                "description": "番組をダウンロード",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "site_id": {
                            "type": "string",
                            "description": "サイト ID",
                        },
                        "output_dir": {
                            "type": "string",
                            "description": "出力ディレクトリ",
                            "default": "downloads",
                        },
                    },
                    "required": ["site_id"],
                },
            },
        },
    ]

    messages = [
        {"role": "user", "content": "NHK ラジオの全番組を表示してください"}
    ]

    # GPT-4 に処理を依頼
    response = client.chat.completions.create(
        model="gpt-4-turbo",
        messages=messages,
        tools=tools,
        tool_choice="auto",
    )

    # ツール呼び出しを処理
    while response.choices[0].finish_reason == "tool_calls":
        tool_call = response.choices[0].message.tool_calls[0]
        tool_name = tool_call.function.name
        tool_args = json.loads(tool_call.function.arguments)

        # MCP ツールを呼び出し
        result = call_mcp_tool(tool_name, tool_args)

        # メッセージを追加
        messages.append({"role": "assistant", "content": response.choices[0].message.content})
        messages.append(
            {
                "role": "tool",
                "tool_call_id": tool_call.id,
                "content": result,
            }
        )

        # 再度 GPT-4 に処理を依頼
        response = client.chat.completions.create(
            model="gpt-4-turbo",
            messages=messages,
            tools=tools,
            tool_choice="auto",
        )

    # 最終的な応答を表示
    print(response.choices[0].message.content)


if __name__ == "__main__":
    main()
```

**実行:**

```bash
python wrapper.py
```

---

#### **その他の AI プラットフォーム**

**Anthropic Claude API (直接):

```python
from anthropic import Anthropic

client = Anthropic()

# MCP サーバーの機能を SDK で統合
response = client.messages.create(
    model="claude-3-5-sonnet-20241022",
    max_tokens=1024,
    system="You have access to NHK Radio tools.",
    messages=[
        {
            "role": "user",
            "content": "Search for 朝ドラ in NHK radio programs",
        }
    ],
)
```

**Vertex AI (Google Cloud):

```python
import vertexai
from vertexai.generative_models import GenerativeModel

vertexai.init(project="your-project-id", location="us-central1")

model = GenerativeModel("gemini-1.5-pro")

# ツール定義
tools = [
    {
        "type": "function_declarations",
        "function_declarations": [
            {
                "name": "list_nhk_programs",
                "description": "List all available NHK radio programs",
            }
        ],
    }
]

response = model.generate_content(
    "Show me all NHK radio programs",
    tools=tools,
)

print(response.text)
```

## 利用可能なツール

### 1. `list_programs`

利用可能な全ての番組を一覧表示します。

**入力:**
- `service` (optional): サービス指定 (`all`, `g1`, `g2`, `fm`) - デフォルト: `all`

**出力:**
- 利用可能な番組のリスト（JSON 形式）

**例:**
```
Claude: 「g1 サービスの全番組を表示して」
→ list_programs を service: "g1" で実行
```

### 2. `search_programs`

キーワードで番組を検索します。

**入力:**
- `query` (required): 検索キーワード
- `service` (optional): サービス指定 - デフォルト: `all`

**出力:**
- マッチした番組のリスト

**例:**
```
Claude: 「『朝ドラ』を検索して」
→ search_programs を query: "朝ドラ" で実行
```

### 3. `get_program_info`

特定の番組の詳細情報を取得します。

**入力:**
- `program_id` (required): 番組 ID

**出力:**
- 番組の詳細情報（タイトル、説明、放送日など）

**例:**
```
Claude: 「番組 abc123 の詳細情報をください」
→ get_program_info を program_id: "abc123" で実行
```

### 4. `download_program`

番組をダウンロードします。

**入力:**
- `program_id` (required): 番組 ID
- `output_dir` (optional): 出力ディレクトリ - デフォルト: `downloads`

**出力:**
- ダウンロード開始の確認

**例:**
```
Claude: 「番組 abc123 をダウンロードして」
→ download_program を program_id: "abc123" で実行
```

## 実装の詳細

### MCP サーバーの構造

```
nhk_radio/
├── mcp.py           # MCP サーバー実装
├── cli.py           # CLI コマンド（MCP と共通使用）
├── core.py          # コア機能
└── ...
```

### NHKRadioMCPServer クラス

- **`setup_tools()`**: MCP ツールを登録
- **`handle_*`**: 各ツールのハンドラー実装
- **`run()`**: サーバーの実行ループ

### ツール実行フロー

```
AI Client (Claude)
      ↓
  MCP Server
      ↓
  Tool Handler
      ↓
  NHKRadioClient
      ↓
  NHK Radio API
```

## 開発とテスト

### サーバーの手動起動

```bash
python -m nhk_radio.mcp
```

### MCP インスペクタを使用した検証

```bash
# MCP Inspector のインストール
npm install -g @modelcontextprotocol/inspector

# サーバーをインスペクタで起動
mcp-inspector python -m nhk_radio.mcp
```

## トラブルシューティング

### サーバーが起動しない

1. `mcp` ライブラリがインストールされているか確認
   ```bash
   pip list | grep mcp
   ```

2. Python バージョンを確認（3.13 以上推奨）
   ```bash
   python --version
   ```

### ツールが呼び出されない

1. Claude Desktop/クライアントの設定ファイルが正しいか確認
2. サーバーログを確認
   ```bash
   # サーバーを詳細ログで起動
   LOGLEVEL=DEBUG python -m nhk_radio.mcp
   ```

3. MCP インスペクタでツール登録を確認

## セキュリティに関する注意

- MCP サーバーはローカルシステムでのみ実行してください
- NHK サイトへのアクセスは利用規約を遵守してください
- ダウンロードデータの著作権については、NHK の利用規約に従ってください

## 拡張機能

今後の拡張計画：

- [ ] ダウンロード進捗のリアルタイム通知
- [ ] スケジュール設定機能
- [ ] フィルタリング・カテゴリー分類
- [ ] クラウドストレージ連携
- [ ] 字幕データの取得

## 参考資料

- [MCP 公式ドキュメント](https://modelcontextprotocol.io/)
- [Claude Desktop 設定ガイド](https://claude.ai/resources/claude-desktop)
- [NHK ラジオ聞き逃し API ドキュメント](https://www.nhk.or.jp/)
