"""
Scoped External Tools with Prompt-Injection Defense & Neon 24h Caching.

Security Guarantees:
  1. All external scraped content is sanitized and truncated BEFORE wrapping in
     <untrusted_source url="...">...</untrusted_source> tags so downstream slicing never breaks tags.
  2. Research node ONLY imports Read tools (Tavily / DuckDuckGo fallback, Jina, GitHub Read).
  3. Write tool (GitHub Gist) is isolated to Node 7 AFTER human Approve + Idempotency Key.
  4. SSRF protection blocks file://, localhost, and private RFC1918 targets.
"""

from __future__ import annotations

import hashlib
import html
import logging
import re
from typing import Any
from urllib.parse import unquote

import httpx

from app.config import get_settings
from app.db import get_tool_cache, set_tool_cache
from app.security.context_guard import is_safe_public_url, sanitize_untrusted_source

logger = logging.getLogger("councilexec.tools")

_DDG_RESULT_RE = re.compile(
    r'<a[^>]+class="result__a"[^>]+href="(?P<href>[^"]+)"[^>]*>(?P<title>.*?)</a>.*?'
    r'(?:<a[^>]+class="result__snippet"[^>]*>(?P<snippet>.*?)</a>|<div[^>]+class="result__snippet"[^>]*>(?P<snippet2>.*?)</div>)?',
    re.DOTALL | re.IGNORECASE,
)


def _cache_hash(tool_name: str, key_input: str) -> str:
    return hashlib.sha256(f"{tool_name}:{key_input.strip().lower()}".encode("utf-8")).hexdigest()


def _extract_ddg_target_url(href: str) -> str:
    decoded = html.unescape(href)
    if "uddg=" in decoded:
        match = re.search(r"uddg=([^&]+)", decoded)
        if match:
            return unquote(match.group(1))
    if decoded.startswith("//"):
        return "https:" + decoded
    return decoded


async def _duckduckgo_fallback_search(query: str, timeout_s: float) -> dict[str, Any]:
    """Zero-key fallback search via DuckDuckGo HTML endpoint when TAVILY_API_KEY is unset."""
    try:
        async with httpx.AsyncClient(timeout=timeout_s, follow_redirects=True) as client:
            resp = await client.post(
                "https://html.duckduckgo.com/html/",
                data={"q": query},
                headers={"User-Agent": "CouncilExec/1.0 (+https://councilexec.local)"},
            )
        resp.raise_for_status()
        items: list[dict[str, str]] = []
        for match in _DDG_RESULT_RE.finditer(resp.text):
            raw_href = match.group("href") or ""
            url = _extract_ddg_target_url(raw_href)
            if not is_safe_public_url(url):
                continue
            title = re.sub(r"<[^>]+>", "", html.unescape(match.group("title") or "")).strip()
            raw_snip = match.group("snippet") or match.group("snippet2") or ""
            snippet_plain = re.sub(r"<[^>]+>", "", html.unescape(raw_snip)).strip()
            wrapped = sanitize_untrusted_source(url, snippet_plain or title, max_chars=700)
            items.append({"title": title, "url": url, "content": wrapped})
            if len(items) >= 3:
                break
        return {
            "query": query,
            "provider": "duckduckgo_fallback",
            "results": items,
        }
    except Exception as exc:
        logger.warning("DuckDuckGo fallback search failed for '%s': %s", query, exc)
        return {
            "query": query,
            "provider": "duckduckgo_fallback",
            "results": [],
            "error": str(exc)[:180],
        }


# ---------------------------------------------------------------------
# READ TOOLS ONLY (Safe for Node 3 Research Grounding)
# ---------------------------------------------------------------------

async def tavily_web_search(query: str) -> dict[str, Any]:
    """Search live web via Tavily Free (cached 24h in Neon) with DuckDuckGo free fallback."""
    settings = get_settings()
    ckey = _cache_hash("web_search", query)
    cached = await get_tool_cache(ckey)
    if cached:
        return {**cached, "cache_hit": True}

    if not settings.tavily_api_key.strip():
        ddg = await _duckduckgo_fallback_search(query, settings.tool_timeout_seconds)
        if ddg.get("results"):
            await set_tool_cache(ckey, "duckduckgo_search", ddg, ttl_hours=24)
        return {
            **ddg,
            "cache_hit": False,
            "note": "TAVILY_API_KEY not set — used DuckDuckGo free search fallback.",
        }

    try:
        async with httpx.AsyncClient(timeout=settings.tool_timeout_seconds) as client:
            resp = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": settings.tavily_api_key,
                    "query": query,
                    "search_depth": "basic",
                    "max_results": 3,
                },
            )
        resp.raise_for_status()
        raw = resp.json()
        items = []
        for item in (raw.get("results") or [])[:3]:
            url = str(item.get("url") or "").strip()
            if not url or not is_safe_public_url(url):
                continue
            snippet = sanitize_untrusted_source(url, str(item.get("content") or ""), 700)
            items.append(
                {
                    "title": str(item.get("title") or ""),
                    "url": url,
                    "content": snippet,
                }
            )
        result = {"query": query, "provider": "tavily", "results": items}
        if items:
            await set_tool_cache(ckey, "tavily_search", result, ttl_hours=24)
        return {**result, "cache_hit": False}
    except Exception as exc:
        logger.warning("Tavily search failed for '%s': %s — trying DuckDuckGo fallback", query, exc)
        ddg = await _duckduckgo_fallback_search(query, settings.tool_timeout_seconds)
        if ddg.get("results"):
            await set_tool_cache(ckey, "duckduckgo_search", ddg, ttl_hours=24)
        return {**ddg, "cache_hit": False, "tavily_error": str(exc)[:180]}


async def jina_fetch_url(url: str) -> dict[str, Any]:
    """Fetch clean Markdown from any public URL via free Jina Reader (`r.jina.ai`)."""
    if not is_safe_public_url(url):
        return {"url": url, "error": "Blocked unsafe/private URL.", "content": ""}

    settings = get_settings()
    ckey = _cache_hash("jina_fetch", url)
    cached = await get_tool_cache(ckey)
    if cached:
        return {**cached, "cache_hit": True}

    try:
        async with httpx.AsyncClient(timeout=settings.tool_timeout_seconds, follow_redirects=True) as client:
            resp = await client.get(
                f"https://r.jina.ai/{url}",
                headers={"Accept": "text/plain"},
            )
        resp.raise_for_status()
        wrapped = sanitize_untrusted_source(url, resp.text, max_chars=1200)
        result = {"url": url, "content": wrapped}
        await set_tool_cache(ckey, "jina_fetch", result, ttl_hours=24)
        return {**result, "cache_hit": False}
    except Exception as exc:
        logger.warning("Jina fetch failed for '%s': %s", url, exc)
        return {"url": url, "cache_hit": False, "content": "", "error": str(exc)[:180]}


async def github_read_public_repo(repo_slug: str) -> dict[str, Any]:
    """Read public GitHub repository metadata & README (never caches failed HTTP responses)."""
    clean_slug = repo_slug.strip().strip("/")
    if clean_slug.count("/") != 1:
        return {"repo": clean_slug, "error": "Expected owner/repo format."}

    settings = get_settings()
    ckey = _cache_hash("github_read", clean_slug)
    cached = await get_tool_cache(ckey)
    if cached:
        return {**cached, "cache_hit": True}

    repo_url = f"https://github.com/{clean_slug}"
    try:
        async with httpx.AsyncClient(timeout=settings.tool_timeout_seconds) as client:
            r_meta = await client.get(
                f"https://api.github.com/repos/{clean_slug}",
                headers={"Accept": "application/vnd.github+json"},
            )
            if r_meta.status_code != 200:
                return {
                    "repo": clean_slug,
                    "error": f"GitHub API HTTP {r_meta.status_code}",
                    "cache_hit": False,
                }
            r_readme = await client.get(
                f"https://api.github.com/repos/{clean_slug}/readme",
                headers={"Accept": "application/vnd.github.raw+json"},
            )
        meta = r_meta.json()
        readme_wrapped = sanitize_untrusted_source(
            repo_url,
            r_readme.text if r_readme.status_code == 200 else "",
            max_chars=1200,
        )
        result = {
            "repo": clean_slug,
            "url": repo_url,
            "language": meta.get("language"),
            "stars": meta.get("stargazers_count"),
            "readme": readme_wrapped,
        }
        await set_tool_cache(ckey, "github_read", result, ttl_hours=24)
        return {**result, "cache_hit": False}
    except Exception as exc:
        logger.warning("GitHub read failed for '%s': %s", clean_slug, exc)
        return {"repo": clean_slug, "error": str(exc)[:180], "cache_hit": False}


# ---------------------------------------------------------------------
# WRITE TOOL (ISOLATED — ONLY CALLED AFTER HITL GATE 2 + IDEMPOTENCY!)
# ---------------------------------------------------------------------

async def github_publish_gist(
    github_token: str,
    title: str,
    spec_markdown: str,
    mermaid_code: str = "",
) -> dict[str, Any]:
    """Publish locked architecture spec/comparison as a secret GitHub Gist using ephemeral user token."""
    settings = get_settings()
    diagram_section = (
        f"\n\n## Architecture Diagram\n\n```mermaid\n{mermaid_code}\n```\n"
        if mermaid_code and mermaid_code.strip()
        else "\n"
    )
    full_md = f"# {title}\n\n{spec_markdown}{diagram_section}"
    async with httpx.AsyncClient(timeout=settings.tool_timeout_seconds) as client:
        resp = await client.post(
            "https://api.github.com/gists",
            headers={
                "Authorization": f"Bearer {github_token.strip()}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json={
                "description": f"CouncilExec Verified Plan: {title}",
                "public": False,
                "files": {
                    "councilexec_plan.md": {"content": full_md},
                },
            },
        )
    if resp.status_code >= 400:
        raise RuntimeError(f"GitHub Gist API error HTTP {resp.status_code}: {resp.text[:240]}")
    data = resp.json()
    return {
        "mode": "live_github_gist",
        "gist_id": data.get("id"),
        "gist_url": data.get("html_url"),
    }
