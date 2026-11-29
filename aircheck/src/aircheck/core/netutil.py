"""ネットワークアクセスに関する共通セキュリティ検証・リトライ制御ヘルパ。"""

from __future__ import annotations

import ipaddress
import random
import socket
from urllib.parse import urlparse

_LOCAL_HOSTNAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"})
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal")


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_http_url(
    url: str,
    *,
    allow_http: bool = True,
    allowed_hosts: tuple[str, ...] = (),
    resolve_dns: bool = False,
) -> str:
    """外部 HTTP(S) URL を検証し、SSRF（ループバック・プライベート IP 等）を拒否する。

    Args:
        url: 検証対象の URL。
        allow_http: False の場合は https のみ許可する。
        allowed_hosts: 許可するホスト名（完全一致またはサフィックス一致）。空なら任意ホスト許可。
        resolve_dns: True の場合、DNS 解決結果にプライベート／ループバック IP が含まれれば拒否する。

    Returns:
        検証済みの URL。

    Raises:
        ValueError: 不正な URL またはアクセス禁止先の場合。
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("URL が空です")
    stripped = url.strip()
    if stripped.startswith("-"):
        raise ValueError("不正な URL です")

    parsed = urlparse(stripped)
    allowed_schemes = ("https", "http") if allow_http else ("https",)
    if parsed.scheme.lower() not in allowed_schemes:
        raise ValueError(f"許可されていない URL スキームです: {parsed.scheme!r}")

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("URL にホスト名が含まれていません")

    if host in _LOCAL_HOSTNAMES or host.endswith(_LOCAL_SUFFIXES):
        raise ValueError(f"ローカルホストへのアクセスは許可されていません: {host}")

    # IP リテラルを直接検査
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if _is_blocked_ip(ip_obj):
            raise ValueError(f"プライベートまたはループバック IP へのアクセスは許可されていません: {host}")
    elif resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme.lower() == "https" else 80))
        except OSError:
            infos = []
        for _family, _type, _proto, _canon, sockaddr in infos:
            try:
                resolved_ip = ipaddress.ip_address(sockaddr[0])
            except ValueError:
                continue
            if _is_blocked_ip(resolved_ip):
                raise ValueError(f"禁止された IP アドレス ({resolved_ip}) に解決されるホストです: {host}")

    if allowed_hosts:
        matched = any(
            host == allowed.lower() or host.endswith("." + allowed.lower())
            for allowed in allowed_hosts
        )
        if not matched:
            raise ValueError(f"許可されていないホストです: {host}")

    return stripped


def effective_port(scheme: str, port: int | None) -> int:
    if port is not None:
        return port
    return 443 if scheme.lower() == "https" else 80


def same_origin(url_a: str, url_b: str) -> bool:
    """2 つの URL が同一オリジン（scheme, hostname, port）かを判定する。"""
    a = urlparse(url_a)
    b = urlparse(url_b)
    if not a.scheme or not b.scheme or not a.hostname or not b.hostname:
        return False
    return (
        a.scheme.lower() == b.scheme.lower()
        and a.hostname.lower() == b.hostname.lower()
        and effective_port(a.scheme, a.port) == effective_port(b.scheme, b.port)
    )


def is_retryable_status(status_code: int) -> bool:
    """HTTP ステータスコードがリトライ対象（429 / 5xx）かを返す。"""
    return status_code == 429 or 500 <= status_code < 600


def compute_retry_delay(
    attempt: int,
    retry_after: str | None = None,
    *,
    base: float = 0.5,
    cap: float = 10.0,
) -> float:
    """Retry-After ヘッダまたは指数バックオフ＋ジッターから待機秒数を計算する。"""
    if retry_after:
        try:
            val = float(retry_after.strip())
            if val > 0:
                return min(val, cap)
        except ValueError:
            pass
    delay = min(base * (2**attempt), cap)
    return delay + random.uniform(0.0, min(0.25, delay * 0.25))
