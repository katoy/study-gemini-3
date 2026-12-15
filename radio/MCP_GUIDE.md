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

---

#### **GitHub Copilot**

GitHub Copilot で MCP サーバーを統合します。

**セットアップ:**

```bash
# GitHub Copilot CLI をインストール
npm install -g @github/copilot-cli

# または Copilot コマンドラインツール
pip install github-copilot
```

**VSCode での設定 (`.vscode/settings.json`):**

```json
{
  "github.copilot.advanced": {
    "debug.overrideChatApiProxyUrl": "http://localhost:3000",
    "debug.useCustomHeaders": false,
    "language-server.disabled": false
  },
  "copilot.advanced": {
    "mcp_servers": {
      "nhk-radio": {
        "command": "python",
        "args": ["-m", "nhk_radio.mcp"],
        "disabled": false
      }
    }
  }
}
```

**Copilot CLI での設定 (`~/.copilot/config.json`):**

```json
{
  "mcp_servers": {
    "nhk-radio": {
      "command": "python",
      "args": ["-m", "nhk_radio.mcp"],
      "description": "NHK ラジオダウンローダー MCP サーバー",
      "disabled": false
    }
  },
  "chat": {
    "model": "gpt-4",
    "temperature": 0.7
  }
}
```

**Copilot Chat での使用:**

VSCode で Copilot Chat を開いて以下のように入力：

```
@nhk-radio NHK ラジオの全番組を表示して

または

/nhk-radio list_programs
```

**Copilot CLI での使用:**

```bash
# コマンドラインから直接使用
copilot chat "NHK ラジオの番組を検索して：朝ドラ"

# プロンプトファイルから実行
copilot chat -f prompt.txt

# MCP ツールを明示的に指定
copilot chat --mcp nhk-radio "利用可能な全番組を表示"
```

**プロンプトファイル例 (`prompt.txt`):**

```
You are an NHK Radio assistant with access to the nhk-radio MCP server.

User Request: Show me all available NHK radio programs

Available Tools:
- list_programs: List all available programs
- search_programs: Search programs by keyword
- get_program_info: Get detailed program information
- download_program: Download a program

Please use the appropriate tool and provide a helpful response.
```

**GitHub Copilot in JetBrains IDE での設定:**

JetBrains IDE (IntelliJ IDEA, PyCharm など) では、プラグイン設定ファイルで MCP を設定：

```xml
<!-- ~/.config/JetBrains/[IDE-Name]/copilot-mcp.xml -->
<?xml version="1.0" encoding="UTF-8"?>
<CopilotMCPServers>
  <Server>
    <Name>nhk-radio</Name>
    <Command>python</Command>
    <Args>
      <Arg>-m</Arg>
      <Arg>nhk_radio.mcp</Arg>
    </Args>
    <Description>NHK ラジオダウンローダー MCP サーバー</Description>
    <Enabled>true</Enabled>
  </Server>
</CopilotMCPServers>
```

**GitHub.com (Web) での Copilot の設定:**

[GitHub Settings - Copilot](https://github.com/settings/copilot) で：

1. **Copilot** セクションに移動
2. **Tools** タブをクリック
3. **MCP Servers** で **Add Server** をクリック
4. 以下の情報を入力：

```
Name: nhk-radio
Type: Custom
Command: python -m nhk_radio.mcp
Enabled: ON
```

**Python スクリプトから GitHub Copilot を利用:**

```python
#!/usr/bin/env python3
"""GitHub Copilot CLI と MCP の統合"""

import json
import subprocess
from typing import Optional


def run_copilot_with_mcp(query: str, server_name: str = "nhk-radio") -> str:
    """
    GitHub Copilot CLI を通じて MCP サーバーを利用

    Args:
        query: Copilot に送信するクエリ
        server_name: 使用する MCP サーバー名

    Returns:
        Copilot の応答
    """
    cmd = [
        "copilot",
        "chat",
        "--mcp",
        server_name,
        query,
    ]

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip()
    except subprocess.CalledProcessError as e:
        return f"Error: {e.stderr}"


def main():
    # NHK ラジオ番組を検索
    query = "朝ドラの最新エピソード情報を取得して"
    response = run_copilot_with_mcp(query)

    print("Query:", query)
    print("Response:", response)
    print()

    # 別のクエリも試す
    query2 = "全ての利用可能な NHK ラジオ番組を表示"
    response2 = run_copilot_with_mcp(query2)

    print("Query:", query2)
    print("Response:", response2)


if __name__ == "__main__":
    main()
```

**トラブルシューティング (GitHub Copilot):**

```bash
# Copilot CLI のバージョン確認
copilot --version

# MCP サーバーの状態確認
copilot mcp status

# MCP サーバーの再起動
copilot mcp restart nhk-radio

# ログの確認
copilot logs --mcp nhk-radio

# デバッグモードで実行
COPILOT_DEBUG=1 copilot chat "test query"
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

---

## 日本語プロンプト例

### Claude Desktop での使用例

**例 1: 全番組の一覧を取得**
```
「NHK ラジオの全番組を表示して」

応答:
MCP サーバーが list_programs ツールを実行し、
利用可能な番組の一覧をリストアップします。
```

**例 2: キーワード検索**
```
「『朝ドラ』に関連する NHK ラジオ番組を検索してください」

応答:
search_programs ツールが "朝ドラ" をキーワードに
マッチングする番組を検索して返します。
```

**例 3: 特定番組の詳細情報**
```
「NHK G1 の人気番組の詳細情報を教えてください」

応答:
人気番組の詳細情報（放送日時、説明、ジャンルなど）
を取得して表示します。
```

**例 4: ダウンロード要求**
```
「NHK ラジオの『朝ドラ』最新回をダウンロードして」

応答:
MCP サーバーがダウンロードプロセスを開始し、
進捗状況をリアルタイムで報告します。
```

---

### GitHub Copilot での使用例

**VSCode Copilot Chat:**

```
@nhk-radio NHK ラジオの今週の人気番組TOP5を表示してください

@nhk-radio 教育系の NHK ラジオ番組を全て表示して

@nhk-radio 「語学プログラム」という検索ワードで番組を探して

@nhk-radio g1 サービスから全ての番組情報を取得してください
```

**Copilot CLI コマンド:**

```bash
copilot chat "NHK ラジオの全番組を教えてください"

copilot chat "『大河ドラマ』関連の NHK ラジオ番組を検索"

copilot chat "NHK G2 サービスの今月のおすすめ番組は？"

copilot chat --mcp nhk-radio "エンターテインメント系の番組を探してください"
```

---

### Google Gemini での使用例

**Python スクリプト:**

```python
from anthropic import Anthropic

client = Anthropic()

# Gemini Agent にリクエスト
messages = [
    {
        "role": "user",
        "content": "NHK ラジオダウンローダーの MCP ツールを使って、"
                   "『朝ドラ』関連の番組を全て検索してください。"
    }
]

response = client.messages.create(
    model="claude-opus-5",
    max_tokens=2048,
    system="You are an NHK Radio assistant with access to MCP tools.",
    messages=messages,
)

print(response.content[0].text)
```

---

### OpenAI Codex での使用例

**プロンプト:**

```
NHK ラジオダウンローダーの MCP ツールを使用して、
以下の要求を処理してください：

1. NHK G1 と G2 の全番組を取得
2. 「教養」というキーワードで検索
3. 最初の3つの番組の詳細情報を表示

ツール:
- list_programs: 全番組取得
- search_programs: キーワード検索
- get_program_info: 詳細情報取得
```

**Wrapper.py スクリプトでの実行:**

```bash
python wrapper.py "NHK ラジオの全番組を詳細情報付きで表示してください"
```

---

### 実践的なプロンプトテンプレート

**番組検索テンプレート:**
```
「NHK ラジオで{ジャンル}に関連する番組を探してください。
特に{キーワード}に関心があります。
見つかった番組の詳細情報も提示してください。」

例：
「NHK ラジオで"語学学習"に関連する番組を探してください。
特に"中国語"に関心があります。
見つかった番組の詳細情報も提示してください。」
```

**ダウンロード要求テンプレート:**
```
「NHK ラジオの{番組名}を{出力先}にダウンロードしてください。
ダウンロード完了後、以下の情報を確認してください：
- ファイルサイズ
- ダウンロード時間
- 保存場所」

例：
「NHK ラジオの'朝ドラ'を~/downloads にダウンロードしてください。
ダウンロード完了後、以下の情報を確認してください：
- ファイルサイズ
- ダウンロード時間
- 保存場所」
```

**複合操作テンプレート:**
```
「以下の手順で NHK ラジオコンテンツを管理してください：

1. '{検索ワード}' で番組を検索
2. 見つかった番組の中から{条件}を満たすもを選択
3. 選択した番組の詳細情報を表示
4. 確認後、{出力先}にダウンロード
5. 完了時にレポートを作成」

例：
「以下の手順で NHK ラジオコンテンツを管理してください：

1. '教養番組' で番組を検索
2. 見つかった番組の中から'毎日放送'を満たすものを選択
3. 選択した番組の詳細情報を表示
4. 確認後、~/nhk_downloads にダウンロード
5. 完了時にダウンロードレポートを作成」
```

---

### 多言語プロンプト例

**英語版:**
```
"Show me all NHK Radio programs available in English learning category.
Please provide detailed information for each program."

"Search for NHK Radio programs related to '朝ドラ' and list the top 5 results."

"Download the latest episode of NHK Radio 'Asadora' to ~/downloads directory."
```

**中国語版:**
```
「显示所有 NHK 广播节目，特别是中文学习相关的节目」

「搜索与'晨间短剧'相关的 NHK 广播节目，并显示详细信息」

「将最新的 NHK 广播节目下载到我的下载文件夹」
```
