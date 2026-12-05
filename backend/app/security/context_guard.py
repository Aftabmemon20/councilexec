"""
Context Guard: SSRF URL Defense & Untrusted Source Prompt-Injection Isolation.

Guarantees:
  1. Blocks non-http/https schemes, localhost, 127.0.0.1, 169.254.169.254 (cloud metadata),
     private RFC1918 / link-local / loopback / multicast / reserved IPs (including decimal & IPv4-mapped IPv6).
  2. Neutralizes any injected <untrusted_source ...> / </untrusted_source> tags case-insensitively
     and truncates EACH source individually BEFORE wrapping in <untrusted_source id="..." url="...">...</untrusted_source>.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
from urllib.parse import urlparse

_TAG_STRIP_RE = re.compile(r"</?untrusted_source\b[^>]*>", re.IGNORECASE)
_BLOCKED_HOSTS = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "127.0.0.1",
        "0.0.0.0",
        "::1",
        "169.254.169.254",
        "metadata.google.internal",
    }
)


def _is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        if _is_disallowed_ip(ip.ipv4_mapped):
            return True
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def is_safe_public_url(url: str) -> bool:
    """Strict SSRF guard validating scheme, hostname, and IP class."""
    try:
        parsed = urlparse((url or "").strip())
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            return False

        host = parsed.hostname.lower().rstrip(".")
        if not host:
            return False
        if host in _BLOCKED_HOSTS or host.endswith(".local") or host.endswith(".internal"):
            return False

        # Reject integer-encoded IPv4 hosts like http://2130706433 or http://2852039166
        if host.isdigit():
            try:
                int_ip = ipaddress.ip_address(int(host))
                if _is_disallowed_ip(int_ip):
                    return False
            except ValueError:
                return False

        try:
            ip = ipaddress.ip_address(host)
            if _is_disallowed_ip(ip):
                return False
        except ValueError:
            # Domain name (require at least one dot for public hostnames)
            if "." not in host:
                return False

        return True
    except Exception:
        return False


def sanitize_untrusted_source(
    url: str,
    raw_text: str,
    max_chars: int = 1600,
    source_id: str | None = None,
) -> str:
    """
    Escape tag spoofing and truncate individual source content BEFORE wrapping
    inside `<untrusted_source id="..." url="...">...</untrusted_source>`.
    """
    safe_url = (url or "").replace('"', "%22").replace("<", "").replace(">", "").strip()
    if source_id is None:
        digest = hashlib.sha256(safe_url.encode("utf-8")).hexdigest()[:8]
        safe_id = f"src_{digest}"
    else:
        safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", source_id).strip("_") or "src"

    cleaned = _TAG_STRIP_RE.sub("[blocked_tag]", raw_text or "").strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "... [truncated]"
    return f'<untrusted_source id="{safe_id}" url="{safe_url}">\n{cleaned}\n</untrusted_source>'
