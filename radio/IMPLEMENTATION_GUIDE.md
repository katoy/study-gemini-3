# NHK ラジオダウンローダー リファクタリング実装ガイド

## 概要

このドキュメントは REFACTORING_PLAN.json に記載された5つの改善項目を実装するための具体的なコード例とステップバイステップガイドです。

---

## Item 1: エラー処理・例外処理の統一

### 現在のコード（問題例）

**core.py**
```python
except yt_dlp.utils.DownloadError as e:
    err_msg = _describe_ytdlp_error(str(e))
    logger.error(err_msg)
    raise RuntimeError(err_msg) from e
except Exception as e:
    logger.error(f"予期しないエラーが発生しました: {e}")
    raise RuntimeError(f"エピソード取得失敗: {e}") from e
```

**問題点:**
- RuntimeError は意味が不明確
- エラーメッセージの形式が統一されていない
- 呼び出し元で例外タイプの判定ができない

### 改善後のコード

**src/nhk_radio/exceptions.py (新規作成)**
```python
"""Custom exceptions for NHK Radio downloader."""

class NHKRadioError(Exception):
    """Base exception for NHK Radio downloader."""
    
    def __init__(self, message: str, error_code: str | None = None, details: dict | None = None):
        self.message = message
        self.error_code = error_code
        self.details = details or {}
        super().__init__(self.message)

class NetworkError(NHKRadioError):
    """Network-related errors (HTTP, timeouts, DNS)."""
    pass

class CacheError(NHKRadioError):
    """Cache read/write/corruption errors."""
    pass

class DownloadError(NHKRadioError):
    """Download and processing errors (yt-dlp, ffmpeg)."""
    pass

class ValidationError(NHKRadioError):
    """Input validation errors (URL, program, episode)."""
    pass
```

**core.py (改善後)**
```python
from .exceptions import DownloadError, NetworkError

def fetch_episodes(program: Program) -> list[Episode]:
    """yt-dlp Python API を使って番組のエピソード一覧を取得する。"""
    logger.info(f"エピソード一覧を取得中: {program.url}")
    
    ydl_opts = {
        "extract_flat": "in_playlist",
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": YTDLP_SOCKET_TIMEOUT,
    }

    episodes: list[Episode] = []
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(program.url, download=False)
        if info is not None:
            entries = info.get("entries", [])
            episodes = [_parse_episode_info(entry) for entry in entries if entry]
            logger.info(f"{len(episodes)} 件のエピソードを取得しました。")
    except yt_dlp.utils.DownloadError as e:
        err_msg = _describe_ytdlp_error(str(e))
        logger.error(f"エピソード取得エラー: {err_msg}")
        raise DownloadError(err_msg, error_code="YTDLP_ERROR") from e
    except Exception as e:
        logger.error(f"予期しないエラー: {e}")
        raise DownloadError(f"エピソード取得失敗: {e}", error_code="UNKNOWN_ERROR") from e

    if info is None:
        msg = "番組情報の取得に失敗しました。番組が終了しているか、一時的にアクセスできない可能性があります。"
        logger.error(f"エピソード取得失敗: {msg}")
        raise DownloadError(msg, error_code="PROGRAM_INFO_MISSING")

    return episodes
```

**cli.py (改善後)**
```python
from .exceptions import DownloadError, NHKRadioError

try:
    success = download_episode(...)
except KeyboardInterrupt:
    logger.info("ダウンロードが中断されました。")
    raise
except DownloadError as e:
    logger.error(f"ダウンロード失敗: {e.message} ({e.error_code})")
    failed_count += 1
except NHKRadioError as e:
    logger.error(f"エラー: {e}")
    failed_count += 1
```

### 実装手順

1. **exceptions.py を作成** (10分)
2. **core.py の import を追加**
3. **fetch_episodes() の例外処理を更新**
4. **refresh_episode_list() の例外処理を更新**
5. **cli.py の例外処理を更新**
6. **downloads/runner.py の例外処理を更新**
7. **既存テストが通るか確認**

---

## Item 2: HTTP リトライロジックの統一

### 現在のコード（問題例）

**core.py**
```python
async def http_get_json_async(client: httpx.AsyncClient, url: str, timeout: int = HTTP_TIMEOUT_SECONDS) -> dict | list:
    last_exc: Exception | None = None
    for attempt in range(HTTP_RETRY_COUNT):
        try:
            resp = await client.get(url, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status == 429:
                retry_after = _parse_retry_after(e.response.headers.get("Retry-After"), time.time())
                delay = _backoff_delay(attempt) if retry_after is None else min(retry_after, HTTP_RETRY_MAX_DELAY)
                # ... 20行以上のネストされたロジック
        except httpx.RequestError as e:
            if attempt < HTTP_RETRY_COUNT - 1:
                delay = _backoff_delay(attempt)
                # ... 重複したロジック
```

**問題点:**
- ネストが深く読みにくい
- 429 と 5xx のハンドリングが異なる
- バックオフ計算が重複している

### 改善後のコード

**src/nhk_radio/retry_utils.py (新規作成)**
```python
"""Unified retry logic for HTTP and subprocess operations."""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Callable, TypeVar, Generic

from .exceptions import NetworkError
from .constants import HTTP_RETRY_COUNT, HTTP_RETRY_BASE_DELAY, HTTP_RETRY_MAX_DELAY

logger = logging.getLogger(__name__)

T = TypeVar('T')

@dataclass
class RetryConfig:
    """Retry configuration."""
    max_attempts: int = HTTP_RETRY_COUNT
    base_delay: float = HTTP_RETRY_BASE_DELAY
    max_delay: float = HTTP_RETRY_MAX_DELAY
    backoff_multiplier: float = 2.0

class BackoffStrategy:
    """Exponential backoff strategy."""
    
    def __init__(self, config: RetryConfig):
        self.config = config
    
    def calculate_delay(self, attempt: int) -> float:
        """Calculate delay in seconds for the given attempt number (0-based)."""
        delay = self.config.base_delay * (self.config.backoff_multiplier ** attempt)
        return min(delay, self.config.max_delay)
    
    def should_retry(self, attempt: int) -> bool:
        """Check if we should retry."""
        return attempt < self.config.max_attempts - 1

def retry_async[T](config: RetryConfig | None = None) -> Callable:
    """Decorator for async functions with retry logic."""
    _config = config or RetryConfig()
    backoff = BackoffStrategy(_config)
    
    def decorator(func: Callable) -> Callable:
        async def wrapper(*args, **kwargs) -> T:
            last_exc: Exception | None = None
            for attempt in range(_config.max_attempts):
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    last_exc = e
                    if backoff.should_retry(attempt):
                        delay = backoff.calculate_delay(attempt)
                        logger.warning(
                            f"リトライします ({attempt + 1}/{_config.max_attempts}): "
                            f"{e.__class__.__name__} — {delay:.1f}秒待機"
                        )
                        await asyncio.sleep(delay)
                    else:
                        logger.error(f"リトライ上限到達: {e}")
                        raise
            assert last_exc is not None
            raise last_exc
        return wrapper
    return decorator

def retry_sync[T](config: RetryConfig | None = None) -> Callable:
    """Decorator for sync functions with retry logic."""
    _config = config or RetryConfig()
    backoff = BackoffStrategy(_config)
    
    def decorator(func: Callable) -> Callable:
        def wrapper(*args, **kwargs) -> T:
            last_exc: Exception | None = None
            for attempt in range(_config.max_attempts):
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    last_exc = e
                    if backoff.should_retry(attempt):
                        delay = backoff.calculate_delay(attempt)
                        logger.warning(
                            f"リトライします ({attempt + 1}/{_config.max_attempts}): "
                            f"{e.__class__.__name__} — {delay:.1f}秒待機"
                        )
                        time.sleep(delay)
                    else:
                        logger.error(f"リトライ上限到達: {e}")
                        raise
            assert last_exc is not None
            raise last_exc
        return wrapper
    return decorator
```

**core.py (改善後)**
```python
from .retry_utils import retry_async, RetryConfig
from .exceptions import NetworkError

@retry_async(config=RetryConfig(max_attempts=HTTP_RETRY_COUNT))
async def http_get_json_async(
    client: httpx.AsyncClient, url: str, timeout: int = HTTP_TIMEOUT_SECONDS
) -> dict | list:
    """HTTP GET で JSON を取得する。失敗時は自動リトライ（decorator 経由）。"""
    resp = await client.get(url, timeout=timeout)
    resp.raise_for_status()
    return resp.json()
```

### 実装手順

1. **retry_utils.py を作成** (20分)
   - BackoffStrategy クラス
   - retry_async decorator
   - retry_sync decorator
2. **core.py を更新** 
   - 新しい http_get_json_async に変更
   - refresh_episode_list で retry_sync を使用
3. **テスト実行**

---

## Item 3: キャッシュ処理の統一

### 現在のコード（問題例）

**cache.py**
```python
def _load_json_ttl_cache(cache_path: Path, data_key: str, ttl_seconds: int) -> list[dict] | None:
    if not cache_path.exists():
        return None
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except OSError as e:
        logger.debug(f"キャッシュファイルの読み込みエラー: {cache_path} ({e})")
        return None
    except json.JSONDecodeError as e:
        logger.debug(f"キャッシュファイルの JSON デコードエラー: {cache_path} ({e})")
        return None
    # ... 15行以上の検証ロジック
    return items

def _load_dataclass_list[T](...) -> list[T] | None:
    items = _load_json_ttl_cache(cache_path, data_key, ttl_seconds)
    if items is None:
        return None
    try:
        return [cls(**_filter_dataclass_kwargs(cls, item)) for item in items]
    except (TypeError, ValueError) as e:
        logger.debug(f"{label}の復元に失敗: {e}")
        return None
```

**問題点:**
- 2段階の読み込み処理
- 検証ロジックが分散している
- エラーハンドリングが多い

### 改善後のコード

**src/nhk_radio/cache_store.py (新規作成)**
```python
"""Abstract cache storage layer."""

import json
import logging
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, fields
from pathlib import Path
from typing import Generic, TypeVar

from .exceptions import CacheError
from .constants import CACHE_TTL_SECONDS, CACHE_SCHEMA_VERSION

logger = logging.getLogger(__name__)

T = TypeVar('T')

class CacheValidator:
    """Validates cache entries."""
    
    @staticmethod
    def validate_schema_version(payload: dict, expected_version: int) -> bool:
        return payload.get("schema_version") == expected_version
    
    @staticmethod
    def validate_ttl(fetched_at: float, ttl_seconds: int) -> bool:
        return time.time() - fetched_at <= ttl_seconds
    
    @staticmethod
    def validate_payload_structure(payload: dict, data_key: str) -> bool:
        return isinstance(payload.get("fetched_at"), (int, float)) and isinstance(payload.get(data_key), list)

class JSONCacheStore(Generic[T]):
    """JSON file-based cache store."""
    
    def __init__(self, cache_path: Path, schema_version: int = CACHE_SCHEMA_VERSION):
        self.cache_path = cache_path
        self.schema_version = schema_version
        self.validator = CacheValidator()
    
    def load(self, data_key: str, cls: type[T] | None = None, ttl_seconds: int = CACHE_TTL_SECONDS) -> list[T] | None:
        """Load cache and deserialize to dataclass instances."""
        try:
            if not self.cache_path.exists():
                return None
            
            payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
            
            if not isinstance(payload, dict):
                raise CacheError("Payload is not a dictionary", "INVALID_STRUCTURE")
            
            if not self.validator.validate_schema_version(payload, self.schema_version):
                logger.debug(f"Schema version mismatch: {self.cache_path}")
                return None
            
            fetched_at = payload.get("fetched_at")
            if not self.validator.validate_ttl(float(fetched_at), ttl_seconds):
                logger.debug(f"Cache expired: {self.cache_path}")
                return None
            
            items = payload.get(data_key, [])
            if not isinstance(items, list):
                raise CacheError(f"Data key '{data_key}' is not a list", "INVALID_STRUCTURE")
            
            if cls is None:
                return items
            
            return [self._deserialize(cls, item) for item in items]
        
        except json.JSONDecodeError as e:
            raise CacheError(f"JSON decode error: {e}", "DECODE_ERROR") from e
        except OSError as e:
            raise CacheError(f"File read error: {e}", "READ_ERROR") from e
    
    def save(self, data_key: str, items: list, metadata: dict | None = None) -> None:
        """Save cache with schema version."""
        try:
            payload = {
                "schema_version": self.schema_version,
                "fetched_at": time.time(),
                data_key: items,
                **(metadata or {})
            }
            
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            
            # Atomic write using temp file
            import tempfile
            fd, tmp_path = tempfile.mkstemp(dir=self.cache_path.parent, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, indent=None)
                Path(tmp_path).replace(self.cache_path)
            except:
                os.unlink(tmp_path)
                raise
        
        except OSError as e:
            raise CacheError(f"File write error: {e}", "WRITE_ERROR") from e
        except (TypeError, ValueError) as e:
            raise CacheError(f"JSON serialization error: {e}", "SERIALIZE_ERROR") from e
    
    @staticmethod
    def _deserialize(cls: type[T], data: dict) -> T:
        """Deserialize dict to dataclass instance."""
        # Filter to only valid fields
        valid_keys = {f.name for f in fields(cls)}
        filtered = {k: v for k, v in data.items() if k in valid_keys}
        return cls(**filtered)
```

**cache.py (改善後)**
```python
from .cache_store import JSONCacheStore
from .exceptions import CacheError

def load_program_cache(genre: str | None, ttl_seconds: int = CACHE_TTL_SECONDS) -> list[Program] | None:
    try:
        store = JSONCacheStore[Program](_program_cache_path(genre))
        result = store.load(data_key="programs", cls=Program, ttl_seconds=ttl_seconds)
        if result is not None:
            logger.debug(f"番組キャッシュから読み込み: {len(result)} 件 (ジャンル: {genre or '全て'})")
        return result
    except CacheError as e:
        logger.warning(f"キャッシュ読み込みエラー: {e.message}")
        return None

def save_program_cache(genre: str | None, programs: list[Program]) -> None:
    try:
        store = JSONCacheStore[Program](_program_cache_path(genre))
        program_dicts = [asdict(p) for p in programs]
        store.save(data_key="programs", items=program_dicts, metadata={"genre": genre})
        logger.debug(f"番組キャッシュを保存: {len(programs)} 件 (ジャンル: {genre or '全て'})")
    except CacheError as e:
        logger.warning(f"キャッシュ保存エラー: {e.message}")
```

### 実装手順

1. **cache_store.py を作成** (25分)
2. **cache.py を更新** (15分)
3. **テスト実行**

---

## Item 4: ログ処理の改善

### ログレベル基準

```
DEBUG  - 処理の詳細な流れ、変数の値（開発者向け、本番では出力されない）
INFO   - 重要な処理の開始・完了、ユーザーに通知すべき情報
WARNING - 望ましくない状況だが処理を継続（キャッシュ破損、フォールバック使用、リトライ）
ERROR  - エラーが発生した、処理を中止する必要がある
```

### 改善例

**before (cache.py)**
```python
except OSError as e:
    logger.debug(f"キャッシュファイルの読み込みエラー: {cache_path} ({e})")  # ❌ debug は低すぎる
    return None
```

**after (cache.py)**
```python
except OSError as e:
    logger.warning(f"キャッシュ読み込み失敗: {cache_path} ({e})")  # ✅ warning に統一
    return None
```

---

## Item 5: 推奨される新規モジュール構成

```
src/nhk_radio/
├── exceptions.py          # 新規: 例外クラス (40行)
├── log_config.py          # 新規: ログ設定 (60行)
├── validation.py          # 新規: 入力値検証 (80行)
├── retry_utils.py         # 新規: リトライロジック (120行)
├── cache_store.py         # 新規: キャッシュ抽象化 (150行)
├── core.py                # 修正: API取得に特化 (450行)
├── cache.py               # 修正: CacheStore利用 (130行)
├── cli.py                 # 修正: 例外・ログ統一 (425行)
└── downloads/runner.py    # 修正: 例外・ログ統一 (350行)
```

---

## 実装チェックリスト

### Phase 1: 基礎モジュール (Day 1-2)

- [ ] exceptions.py 作成・テスト
- [ ] log_config.py 作成・テスト
- [ ] validation.py 作成・テスト
- [ ] 既存テスト通過確認

### Phase 2: ユーティリティ (Day 3-5)

- [ ] retry_utils.py 作成・テスト
- [ ] cache_store.py 作成・テスト
- [ ] 既存テスト通過確認

### Phase 3: 統合 (Day 6-9)

- [ ] core.py をリファクタ
- [ ] cache.py をリファクタ
- [ ] downloads/runner.py をリファクタ
- [ ] cli.py をリファクタ
- [ ] 既存テスト通過確認
- [ ] GUI・CLI 動作確認

### Phase 4: 検証 (Day 10-11)

- [ ] 単体テスト全実行
- [ ] 統合テスト全実行
- [ ] マニュアルテスト（GUI・CLI）
- [ ] パフォーマンス確認

---

## よくある質問

**Q: 既存コードに影響があるか？**
A: 新規モジュール追加なので、既存 API は変わりません。内部実装のみの変更です。

**Q: リリース前の検証は？**
A: 全既存テスト実行 + 本番環境で 1 週間安定動作確認が必要です。

**Q: ロールバック方法は？**
A: 新規モジュール削除 + 既存コード復元で対応できます。

