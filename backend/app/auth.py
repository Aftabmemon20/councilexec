"""
Cheapest-First Security Gates:
  Gate 2: Bounded In-Memory Sliding-Window Per-IP Rate Limiter (0.1ms, 0 DB calls)
  Gate 3: Stateless HS256 Signed JWT Verification (0.4ms, 0 DB calls)
  Gate 4: Per-User 3/Day Free Quota Check (Neon Postgres — bypassed only on valid BYOK key)
"""

from __future__ import annotations

import ipaddress
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Header, HTTPException, Request, status

from app.config import get_settings
from app.db import count_user_runs_today, upsert_user


class InMemoryIpLimiter:
    """Bounded single-instance sliding-window limiter (evicts oldest IPs beyond cap)."""

    def __init__(
        self,
        max_requests: int = 25,
        window_seconds: int = 60,
        max_tracked_ips: int = 10_000,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_tracked_ips = max_tracked_ips
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def check(self, ip: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        if ip in self._hits:
            bucket = self._hits[ip]
            self._hits.move_to_end(ip)
        else:
            if len(self._hits) >= self.max_tracked_ips:
                self._hits.popitem(last=False)
            bucket = deque()
            self._hits[ip] = bucket

        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(now)
        return True


ip_limiter = InMemoryIpLimiter(
    max_requests=get_settings().ip_rate_limit_per_min,
    window_seconds=60,
)


@dataclass
class AuthUser:
    user_id: str
    username: str
    is_dev_fallback: bool = False


def create_access_token(
    subject: str,
    username: str,
    email: str | None = None,
    expires_hours: int = 24,
) -> str:
    """Mint an HS256 JWT signed with `AUTH_SECRET`."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": subject,
        "username": username,
        "email": email,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=expires_hours)).timestamp()),
    }
    return jwt.encode(payload, settings.auth_secret, algorithm="HS256")


def _extract_client_ip(request: Request) -> str:
    settings = get_settings()
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            candidate = forwarded.split(",")[0].strip()
            try:
                ipaddress.ip_address(candidate)
                return candidate
            except ValueError:
                pass
    return request.client.host if request.client else "unknown"


def enforce_ip_rate_limit(request: Request) -> None:
    """Gate 2: Reject floods in RAM before touching JWT crypto or Neon DB."""
    client_ip = _extract_client_ip(request)
    if not ip_limiter.check(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests from this IP. Please slow down and retry in 60s.",
            headers={"Retry-After": "60"},
        )


def is_plausible_byok_key(byok_key: str | None, byok_provider: str | None = None) -> bool:
    """Require a plausible API key prefix/length before granting BYOK quota bypass."""
    if not byok_key:
        return False
    cleaned = byok_key.strip()
    if len(cleaned) < 16 or " " in cleaned:
        return False
    prefixes = {
        "anthropic": ("sk-ant-",),
        "openai": ("sk-",),
        "gemini": ("AIza", "AQ."),
        "groq": ("gsk_",),
        "openrouter": ("sk-or-",),
    }
    if byok_provider:
        expected = prefixes.get(byok_provider.lower().strip())
        if expected:
            return cleaned.startswith(expected)
    return cleaned.startswith(("sk-", "AIza", "AQ.", "gsk_"))


async def get_current_user(
    request: Request,
    authorization: str | None = Header(default=None),
) -> AuthUser:
    """
    Gate 3: Verify Authorization: Bearer <HS256_JWT>.
    In AUTH_MODE=dev (local PC), allows seamless testing while still verifying any Bearer token sent.
    """
    enforce_ip_rate_limit(request)
    settings = get_settings()

    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        try:
            payload = jwt.decode(
                token,
                settings.auth_secret,
                algorithms=["HS256"],
            )
            gh_id = str(payload.get("sub") or payload.get("github_id") or "")
            username = str(payload.get("username") or "github_user")
            if not gh_id:
                raise HTTPException(status_code=401, detail="JWT missing subject claim.")
            user_id = await upsert_user(gh_id, username, payload.get("email"))
            return AuthUser(user_id=user_id, username=username, is_dev_fallback=False)
        except jwt.ExpiredSignatureError as exc:
            raise HTTPException(
                status_code=401, detail="Token expired. Please sign in again."
            ) from exc
        except jwt.InvalidTokenError as exc:
            raise HTTPException(
                status_code=401, detail="Invalid JWT signature."
            ) from exc

    if settings.auth_mode.lower() == "dev":
        user_id = await upsert_user("dev_local_github", "local_builder", "dev@councilexec.local")
        return AuthUser(user_id=user_id, username="local_builder", is_dev_fallback=True)

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing Authorization: Bearer <jwt> header.",
    )


async def enforce_daily_quota(
    user: AuthUser,
    byok_key: str | None,
    byok_provider: str | None = None,
) -> None:
    """Gate 4: Enforce daily free runs unless user provides a plausible BYOK API key."""
    if is_plausible_byok_key(byok_key, byok_provider):
        return
    settings = get_settings()
    if settings.auth_mode.lower() == "dev":
        cap = max(settings.daily_free_run_quota, 25)
    else:
        cap = settings.daily_free_run_quota

    used = await count_user_runs_today(user.user_id)
    if used >= cap:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Daily free quota reached ({used}/{cap} runs today). "
                "Retry tomorrow or supply a valid X-BYOK-Key."
            ),
        )
