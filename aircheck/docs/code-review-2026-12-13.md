# 現行コード全体のレビュー（2026-12-13）

対象: `aircheck/` の現行 `main`、`410b198`。Python 実装、GUI、CLI、MCP、HLS、Google Drive、録音一覧マクロ、テスト、CI 設定を確認した。以下は修正前の指摘であり、このレビューでは実装を変更していない。

## 指摘事項

### P1: CI の必須カバレッジ条件を満たせない

- 根拠: [修正前の CI 設定](https://github.com/katoy/study-gemini-3/blob/410b198/aircheck/.github/workflows/ci.yml#L28) は `pytest --cov=aircheck --cov-fail-under=100` を必須としている。同じ条件のローカル実行は **101 passed、7 deselected、総カバレッジ 98.94%、終了コード 1**。未実行は 55 行で、`app.py`、`main_window.py`、`image_cache.py` などに分布する。
- 影響: 現行コードのままでは push / PR の `check` ジョブが失敗する。
- 対応: 閾値を維持するなら未到達の分岐に意味のあるテストを追加する。100% を必須にする意図がないなら、現実的な閾値へ CI 設定を変更する。

### P1: 同時録音で自動生成した出力ファイルを上書きし得る

- 根拠: [保存先生成](../src/aircheck/core/filename.py#L49) は `candidate.exists()` の確認だけでパスを返し、ファイルを予約しない。[録音開始](../src/aircheck/media/recorder.py#L261) は HLS プリフェッチ完了まで `ffmpeg` の起動を遅らせる。[ffmpeg コマンド](../src/aircheck/media/recorder.py#L62) は `-y` で既存ファイルを上書きする。
- 再現: 同じ局・番組・時刻で、ファイル作成前に `build_recording_path()` を 2 回呼ぶと同じパスが返ることを確認した。プリフェッチ中に同一番組の録音を再実行するとこの状態が起こる。
- 影響: 先の録音を後の録音が上書きし、片方または両方の出力が欠ける可能性がある。
- 対応: 録音開始時に出力名を排他的に確保し、同時ジョブ間で共有しない。明示的に指定された出力先の上書き方針も別途定める。

### P1: MCP の待機録音中は停止ツールを処理できない

- 根拠: [stdio ループ](../src/aircheck/mcp_server.py#L369) は要求を 1 件ずつ同期処理する。`record_timefree` と `record_ondemand` は [既定で `wait=True`](../src/aircheck/mcp_server.py#L542) と [なっており](../src/aircheck/mcp_server.py#L574)、[完了待機](../src/aircheck/mcp_server.py#L404) から戻るまで次の要求を読まない。
- 影響: 同じ MCP セッションから `stop_recording` を送っても、待機中の録音が終了するまで処理されない。長時間の取得や停止したい録音で操作不能になる。
- 対応: 録音開始ツールは即座にジョブ ID を返す構成にし、状態確認と停止を後続の要求で処理できるようにする。`wait` を残すなら並行要求処理を導入する。

### P1: MCP の任意 URL からプライベート IP へ到達できる余地がある

- 根拠: [`record_ondemand`](../src/aircheck/mcp_server.py#L574) はクライアント指定の任意 HTTP(S) URL を受け付ける。[共通 URL 検証](../src/aircheck/core/netutil.py#L25) は既定で `resolve_dns=False` なので、ホスト名がプライベート IP に解決されても拒否しない。[HLS の各リクエスト](../src/aircheck/media/hls_prefetch.py#L392) も同じ既定値で検証し、プリフェッチ失敗時は [ffmpeg 直接取得](../src/aircheck/media/recorder.py#L322) へ進む。
- 再現: DNS 解決を呼ぶと失敗するモック環境でも `validate_public_http_url('http://private-target.example/audio.m3u8')` が通ることを確認した。実際の内部ホストへの接続は試していない。
- 影響: 攻撃者が制御するドメインやリダイレクトを通じて、ローカルネットワークやメタデータサービスへのリクエストを誘導できる可能性がある。
- 対応: MCP の聴き逃し録音は取得済みエピソード URL または許可する配信元に限定し、リダイレクト先と接続先 IP まで検証する。事前の DNS 検査だけでは再解決時の差し替えを防げない。

### P2: 一部の正当な HLS VOD を壊れたプレイリストに変換する

- 根拠: [セグメント抽出](../src/aircheck/media/hls_prefetch.py#L101) は `#EXT-X-MAP`、`#EXT-X-BYTERANGE`、`#EXT-X-DISCONTINUITY` を拒否せず無視する。[ローカルプレイリスト生成](../src/aircheck/media/hls_prefetch.py#L343) は `#EXTINF` と URL だけを書き戻す。
- 再現: `#EXT-X-MAP:URI="init.mp4"` と `.m4s` セグメントを持つ VOD がプリフェッチ対象として受理される一方、生成されたプレイリストに `#EXT-X-MAP` が残らないことを確認した。
- 影響: fMP4 の初期化セグメントがなくなり、再生・録音に失敗する。バイト範囲指定のメディアでは範囲が失われ、意図しないデータを重複取得する。
- 対応: 未対応タグを検出したらプリフェッチを行わず元 URL を ffmpeg に渡す。対応を広げるなら初期化セグメントと範囲指定を含めて忠実にローカル化する。

### P2: 古い聴き逃し取得結果が現在の局画面を置き換える

- 根拠: [通常局への切替](../src/aircheck/gui/main_window.py#L328) は `_ondemand_series_req_id` を更新しない。遅れて返った [聴き逃し取得コールバック](../src/aircheck/gui/main_window.py#L386) は同じ要求 ID のまま [画面と局を再設定](../src/aircheck/gui/tabs/station_detail_tab.py#L422) する。
- 再現: 聴き逃し局の取得を保留し、通常局 TBS を開いた後で古いコールバックを実行すると、表示は `TBS` / 通常局画面から `od` / 聴き逃し画面に戻った。
- 影響: ユーザーが選択した局が予期せず切り替わる。聴き逃しエピソード取得と通常番組表の古い結果も、画面種別をまたぐ際に無効化されない。
- 対応: 詳細画面の対象局・画面種別が変わるたびに関連する要求をすべて無効化し、コールバックでは現在の局 ID と要求 ID の両方を確認する。

### P2: CLI / MCP 録音が設定済みの保存先処理を通らない

- 根拠: [GUI の録音](../src/aircheck/gui/main_window.py#L508) だけが `post_upload` または `on_recorded` を渡し、Google Drive アップロードと一覧更新を行う。[CLI の録音](../src/aircheck/cli.py#L188) と [MCP の録音](../src/aircheck/mcp_server.py#L528) はどちらもフックを渡さない。
- 影響: `save_target=gdrive` を設定していても CLI / MCP からの録音はローカルに残り、Google Drive へ送られない。ローカル保存でも README の「録音完了ごとに一覧を更新」が CLI / MCP では成立しない。
- 対応: 録音完了後の保存先処理を共通サービスにまとめ、GUI / CLI / MCP から同じ設定と処理を使う。明示的な `--output` / `output_path` の扱いは仕様として明確にする。

### P3: Google スプレッドシート再構築で同名ファイルの長さを取り違える

- 根拠: [既存の長さキャッシュ](../src/aircheck/resources/catalog_macro.gs#L120) は「ファイル名 → 長さ」のマップで、サブフォルダを記録しない。[再走査](../src/aircheck/resources/catalog_macro.gs#L145) は別の局フォルダにある同名ファイルにもその値を使い、再計測しない。
- 影響: 局ごとに同名の録音ファイルがあると、再構築後の「長さ」列が別ファイルの値になる。
- 対応: キャッシュキーを相対パスにする。既存シートにパス列がない場合は、同名ファイルのキャッシュ再利用を避ける。

## 確認結果と範囲

| 確認 | 結果 |
| --- | --- |
| `.venv/bin/python -m pytest -q` | 101 passed、7 deselected |
| `.venv/bin/ruff check src tests` | 成功 |
| `.venv/bin/mypy src` | 36 ファイル、問題なし |
| `.venv/bin/python -m pytest -q --cov=aircheck --cov-report=term-missing --cov-fail-under=100` | **98.94%、終了コード 1** |
| GUI の古いコールバック、HLS `EXT-X-MAP`、出力先衝突 | いずれもローカルの短い再現スクリプトで確認 |

実ネットワークを使う `live` テスト 7 件、Google Drive / rclone の実サービス連携、Excel / Apps Script の実行は今回行っていない。これらの環境固有の動作は未評価。

## 対応状況（2026-12-13）

上記は `410b198` の修正前レビューとして残す。今回、8 件に対して以下を実装した。

| 指摘 | 対応 |
| --- | --- |
| CI カバレッジ | 未実行行の失敗・競合経路をテストし、到達不能な再試行後の分岐を整理。必須閾値を 100% に復帰し、ワークフローをリポジトリ直下へ移動。 |
| 同時録音の上書き | 録音開始時に出力パスを排他的に確保。自動名は連番、明示名は既存時にエラー。 |
| MCP の停止不能 | 録音開始は常に即時応答し、後続の `list_recordings` / `stop_recording` を処理。 |
| MCP の任意 URL | 同一セッションで NHK エピソード一覧から取得した HTTPS URL に限定。 |
| HLS の未対応タグ | `MAP`、`BYTERANGE`、`DISCONTINUITY` などがある VOD は元プレイリストを ffmpeg へ渡す。 |
| GUI の古い取得結果 | 局詳細を開くたびに番組表・シリーズ・エピソードの要求 ID を無効化。 |
| CLI / MCP の保存処理 | GUI と共通の録音後処理でローカル一覧または Google Drive へのアップロードと一覧更新を実行。失敗はジョブのエラーとして返す。 |
| GAS の同名ファイル | 現在のフォルダに同名が複数ある場合はキャッシュを使わず個別に長さを取得。 |

MCP の URL 制限は、NHK のエピソード API が返す配信 URL を信頼する境界にしている。配信先やそのリダイレクト先の DNS 解決結果を接続時に固定する機構は未実装であり、NHK API または配信元が侵害された場合の接続先 IP 制限までは保証しない。

修正後の確認: オフラインテスト **124 passed、7 deselected、カバレッジ 100.00%（5275 行中 0 行未実行）**。`ruff check src tests`、`mypy src`、Apps Script の Node.js 構文検査、`git diff --check` は成功。実サービスに接続するテストは引き続き対象外。
