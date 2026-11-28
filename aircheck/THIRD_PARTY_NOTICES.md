# サードパーティ ライセンス

AirCheck 本体は MIT License です（[LICENSE](LICENSE)）。実行時に以下のソフトウェアを利用します。
バージョンは `uv.lock` の固定値（2026-11-28 時点）です。

## Python パッケージ（実行時依存）

| パッケージ | バージョン | ライセンス | 入手先 |
|---|---|---|---|
| PySide6 / PySide6-Essentials / PySide6-Addons / shiboken6 | 6.12.0 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | https://www.qt.io/qt-for-python |
| httpx | 0.28.1 | BSD-3-Clause | https://github.com/encode/httpx |
| httpcore | 1.0.9 | BSD-3-Clause | https://github.com/encode/httpcore |
| h11 | 0.16.0 | MIT | https://github.com/python-hyper/h11 |
| anyio | 4.16.0 | MIT | https://github.com/agronholm/anyio |
| idna | 3.20 | BSD-3-Clause | https://github.com/kjd/idna |
| certifi | 2026.11.20 | MPL-2.0 | https://github.com/certifi/python-certifi |
| keyring | 25.7.0 | MIT | https://github.com/jaraco/keyring |
| jaraco.classes / jaraco.context / jaraco.functools | 3.4.0 / 6.1.2 / 4.6.0 | MIT | https://github.com/jaraco |
| more-itertools | 11.2.1 | MIT | https://github.com/more-itertools/more-itertools |

### Qt for Python（LGPLv3）について

AirCheck は PySide6 / Qt を **LGPLv3** の条件で、改変せず動的リンクで利用しています。
利用者は PySide6 を互換性のある別バージョンに差し替えることができます（`uv` 環境で `PySide6` を入れ替える）。
Qt および PySide6 のソースコードは https://download.qt.io/ および https://code.qt.io/ から入手できます。
LGPLv3 の全文: https://www.gnu.org/licenses/lgpl-3.0.html

## 外部プログラム（同梱しない）

以下は AirCheck に **同梱せず**、利用者が別途インストールしたものを呼び出します。

| プログラム | 用途 | ライセンス |
|---|---|---|
| FFmpeg（ffmpeg / ffplay） | 録音・再生 | LGPL-2.1+（ビルド構成により GPL） |
| VLC / IINA / mpv（任意） | 外部プレイヤー | GPL / LGPL |

## 配信サービスについて

radiko は株式会社radiko、NHK らじる★らじるは日本放送協会の商標またはサービス名です。
AirCheck はこれらの事業者とは関係のない非公式ツールです。各サービスの利用規約の範囲内で、個人的な用途に限ってご利用ください。
