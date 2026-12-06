"""
Deterministic Code Verifiers (0 LLM Tokens, < 5ms, 100% Repeatable).

Never pay an LLM to verify deterministic invariants:
  1. verify_citations(): Checks every cited URL against actual Node 3 tool logs.
  2. lint_mermaid(): Validates Mermaid diagram syntax (without false-positive on DB cylinders).
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class CitationVerification:
    verified_urls: list[str]
    unverified_urls: list[str]
    grounding_ratio: float


def _normalize_url(url: str) -> str:
    return url.strip().rstrip("/").lower()


def verify_citations(
    cited_urls: list[str],
    fetched_tool_urls: list[str],
) -> CitationVerification:
    """
    Pure Python set lookup confirming every citation came from an actual
    Research tool call (Tavily/DuckDuckGo, Jina, or GitHub Read).
    Returns grounding_ratio=0.0 when no citations are present.
    """
    allowed = {_normalize_url(u) for u in fetched_tool_urls if u}
    verified: list[str] = []
    unverified: list[str] = []

    seen: set[str] = set()
    for raw in cited_urls:
        norm = _normalize_url(raw)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        if norm in allowed:
            verified.append(raw.strip())
        else:
            unverified.append(raw.strip())

    total = len(verified) + len(unverified)
    ratio = round(len(verified) / total, 2) if total > 0 else 0.0
    return CitationVerification(
        verified_urls=verified,
        unverified_urls=unverified,
        grounding_ratio=ratio,
    )


_INTERNAL_ROLE_TAG_RE = re.compile(
    r"\s*\[(?:critic|rebuttal|architect|judge)\]",
    re.IGNORECASE,
)
_DOUBLE_BRACKET_CIT_RE = re.compile(
    r"(?<!\\)\[\[((?:[ \t]*\[?\d+\]?[ \t]*,?[ \t]*)+)\]\](?!\()"
)
_CITATION_ATOM_PATTERN = r"(?<!\\)(?<!\[)\[\d+(?:[ \t]*,[ \t]*\d+)*\](?!\])(?!\()"
_CITATION_CLUSTER_RE = re.compile(
    rf"{_CITATION_ATOM_PATTERN}(?:[ \t]*,?[ \t]*{_CITATION_ATOM_PATTERN})*"
)
_CODE_SPAN_SPLIT_RE = re.compile(r"(```[\s\S]*?```|`[^`\n]*`)")
_EMOJI_STRIP_TOKENS = ("✅", "⚠️", "⚠", "❌")


def _strip_trailing_line_escapes(line: str) -> str:
    """Strip stray trailing backslash line-continuation escapes (e.g. `\\` at EOL)."""
    return re.sub(r"[ \t]*\\+$", "", line)


def _unwrap_double_citation_brackets(seg: str) -> str:
    """Normalize `[[1]]` or `[[1], [3]]` / `[[1, 3]]` into `[1]`, `[3]` without leaving double brackets."""

    def _replace(m: re.Match[str]) -> str:
        nums = re.findall(r"\d+", m.group(1))
        return ", ".join(f"[{n}]" for n in nums)

    return _DOUBLE_BRACKET_CIT_RE.sub(_replace, seg)


def _clean_line_body(line: str, *, rstrip_tail: bool) -> str:
    cleaned = _INTERNAL_ROLE_TAG_RE.sub("", line)
    for tok in _EMOJI_STRIP_TOKENS:
        cleaned = cleaned.replace(tok, "")
    if rstrip_tail:
        cleaned = _strip_trailing_line_escapes(cleaned)
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).rstrip()
    else:
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned


def sanitize_editorial_text(text: str) -> str:
    """Remove internal role tags, check/warning emojis, and trailing `\\` EOL escapes while preserving Markdown."""
    if not text:
        return ""
    return "\n".join(_clean_line_body(line, rstrip_tail=True) for line in text.splitlines()).strip()


def _dedup_urls(urls: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        s = str(raw or "").strip()
        norm = _normalize_url(s)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(s)
    return out


def reindex_and_clean_spec(
    spec_markdown: str,
    cited_urls: list[str],
    fetched_tool_urls: list[str],
    *,
    title: str = "",
    executive_verdict: str | None = None,
) -> tuple[str, str, str | None, CitationVerification]:
    """
    Verify cited URLs, map ONLY inline-referenced citations in `spec_markdown`
    sequentially to `[1]..[N]` matching the returned `verified_urls` list 1:1,
    deduplicate adjacent repeated markers (`[3], [3]` -> `[3]`), normalize clusters
    (`[1], [5]` -> `[1][5]`), and strip internal role tags & emojis.
    """
    cit_ver = verify_citations(cited_urls, fetched_tool_urls)
    verified_set = {_normalize_url(u) for u in cit_ver.verified_urls}
    cited_dedup = _dedup_urls(cited_urls)
    fetched_dedup = _dedup_urls(fetched_tool_urls)

    referenced_urls: list[str] = []
    norm_to_seq: dict[str, int] = {}

    def _resolve_single_ref(idx: int) -> str | None:
        if 1 <= idx <= len(cited_dedup):
            raw_u = cited_dedup[idx - 1]
            norm_u = _normalize_url(raw_u)
            if norm_u in verified_set:
                if norm_u not in norm_to_seq:
                    referenced_urls.append(raw_u)
                    norm_to_seq[norm_u] = len(referenced_urls)
                return f"[{norm_to_seq[norm_u]}]"
            return "`[UNVERIFIED]`"
        if 1 <= idx <= len(fetched_dedup):
            raw_fetched = fetched_dedup[idx - 1]
            norm_u = _normalize_url(raw_fetched)
            if norm_u not in norm_to_seq:
                referenced_urls.append(raw_fetched)
                norm_to_seq[norm_u] = len(referenced_urls)
            return f"[{norm_to_seq[norm_u]}]"
        return None

    def _rewrite_segment(seg: str) -> str:
        seg_unwrapped = _unwrap_double_citation_brackets(seg)

        def _replace_cluster(m: re.Match[str]) -> str:
            cluster_text = m.group(0)
            tokens: list[str] = []
            seen_tokens: set[str] = set()
            for num_str in re.findall(r"\d+", cluster_text):
                resolved = _resolve_single_ref(int(num_str))
                if resolved and resolved not in seen_tokens:
                    seen_tokens.add(resolved)
                    tokens.append(resolved)
            if not tokens:
                return ""
            if any(t == "`[UNVERIFIED]`" for t in tokens):
                return " ".join(tokens)
            # Preserve comma-separated formatting for single multi-index brackets like [1, 2] -> [1, 2]
            if cluster_text.count("[") == 1 and len(tokens) > 1:
                nums = [t.strip("[]") for t in tokens]
                return f"[{', '.join(nums)}]"
            return "".join(tokens)

        rewritten = _CITATION_CLUSTER_RE.sub(_replace_cluster, seg_unwrapped)
        # Clean stray whitespace before punctuation and sanitize prose lines without losing spacing around inline code.
        rewritten = re.sub(r"[ \t]+([.,;:!?])", r"\1", rewritten)
        out_lines: list[str] = []
        for piece in rewritten.splitlines(keepends=True):
            if piece.endswith("\r\n"):
                body, nl = piece[:-2], "\r\n"
            elif piece.endswith("\n"):
                body, nl = piece[:-1], "\n"
            else:
                body, nl = piece, ""
            # Only strip EOL whitespace/backslashes when the segment ends with a real newline.
            out_lines.append(_clean_line_body(body, rstrip_tail=bool(nl)) + nl)
        return "".join(out_lines) if out_lines else rewritten

    segments = _CODE_SPAN_SPLIT_RE.split(spec_markdown or "")
    rebuilt_segments: list[str] = []
    for idx, seg in enumerate(segments):
        if not seg:
            continue
        if seg.startswith("`"):
            rebuilt_segments.append(seg)
        else:
            cleaned_seg = _rewrite_segment(seg)
            if idx == len(segments) - 1 and not cleaned_seg.endswith("\n"):
                cleaned_seg = _strip_trailing_line_escapes(cleaned_seg).rstrip()
            rebuilt_segments.append(cleaned_seg)

    reindexed_md = "".join(rebuilt_segments).strip()
    clean_title = sanitize_editorial_text(title)
    clean_verdict = sanitize_editorial_text(executive_verdict) if executive_verdict else None

    total = len(referenced_urls) + len(cit_ver.unverified_urls)
    ratio = round(len(referenced_urls) / total, 2) if total > 0 else 0.0
    final_ver = CitationVerification(
        verified_urls=referenced_urls,
        unverified_urls=cit_ver.unverified_urls,
        grounding_ratio=ratio,
    )
    return reindexed_md, clean_title, clean_verdict, final_ver


_MERMAID_EDGE_LABEL_RE = re.compile(
    r"((?:<)?(?:-\.+-|-{2,}|={2,})(?:[>ox])?)\s*\|([^|\r\n]+)\|"
)
_MERMAID_EDGE_SPECIAL_CHARS_RE = re.compile(r"[()\[\]{}<>:;&]")
_MERMAID_STYLE_LINE_RE = re.compile(r"^\s*(?:style|classDef)\b", re.IGNORECASE)
_MERMAID_FILL_RE = re.compile(r"\bfill\s*:\s*([^,\s;]+)", re.IGNORECASE)


def _is_light_mermaid_color(token: str) -> bool:
    c = token.strip().lower()
    if c == "white" or c.startswith("light") or c in {
        "aliceblue", "antiquewhite", "azure", "beige", "bisque", "blanchedalmond",
        "cornsilk", "floralwhite", "ghostwhite", "honeydew", "ivory", "lavender",
        "lavenderblush", "lemonchiffon", "linen", "mintcream", "mistyrose", "moccasin",
        "oldlace", "papayawhip", "peachpuff", "seashell", "snow", "wheat", "whitesmoke",
    }:
        return True
    m = re.match(r"^#([0-9a-f]{3}|[0-9a-f]{6})$", c)
    if not m:
        return False
    h = m.group(1)
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    r, g, b = int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) > 0.35


def sanitize_mermaid(mermaid_code: str | None) -> str:
    """
    Deterministically wrap unquoted pipe edge labels `|...|` containing special
    characters in straight double quotes `|"..."|` and replace light-mode pastel
    `fill:` colors in `style`/`classDef` lines so white text remains legible.
    """
    code = (mermaid_code or "").strip()
    code = re.sub(r"^```(?:mermaid)?\s*", "", code)
    code = re.sub(r"\s*```$", "", code).strip()
    if not code:
        return ""

    def _quote_edge(match: re.Match[str]) -> str:
        arrow = match.group(1)
        label = match.group(2).strip()
        if len(label) >= 2 and label.startswith('"') and label.endswith('"'):
            return f"{arrow}|{label}|"
        if _MERMAID_EDGE_SPECIAL_CHARS_RE.search(label):
            escaped = label.replace('"', "#quot;")
            return f'{arrow}|"{escaped}"|'
        return match.group(0)

    edge_quoted = _MERMAID_EDGE_LABEL_RE.sub(_quote_edge, code)

    fixed_lines: list[str] = []
    for line in edge_quoted.splitlines():
        if _MERMAID_STYLE_LINE_RE.match(line):
            updated = _MERMAID_FILL_RE.sub(
                lambda m: "fill:#141722" if _is_light_mermaid_color(m.group(1)) else m.group(0),
                line,
            )
            if updated != line and not re.search(r"\bcolor\s*:", updated, re.IGNORECASE):
                updated = f"{updated},color:#FAFAFA"
            fixed_lines.append(updated)
        else:
            fixed_lines.append(line)
    return "\n".join(fixed_lines)


def clean_mermaid_fences(mermaid_code: str | None) -> str:
    return sanitize_mermaid(mermaid_code)


def lint_mermaid(mermaid_code: str) -> tuple[bool, str | None]:
    """
    Deterministic Mermaid syntax pre-flight check catching common LLM diagram
    errors while allowing valid cylinder [(DB)] and quoted ["Label (note)"] nodes.
    """
    code = clean_mermaid_fences(mermaid_code)

    if not code:
        return False, "Mermaid code is empty."

    valid_headers = ("flowchart ", "graph ", "sequenceDiagram", "stateDiagram", "erDiagram")
    first_line = code.splitlines()[0].strip()
    if not first_line.startswith(valid_headers):
        return False, f"Invalid Mermaid header '{first_line}'. Must start with 'flowchart TB' or 'graph TD'."

    if "<script" in code.lower() or "javascript:" in code.lower():
        return False, "Disallowed script token detected in Mermaid code."

    # Check balanced brackets and unquoted parentheses per non-comment line
    for idx, line in enumerate(code.splitlines()[1:], start=2):
        stripped = line.strip()
        if not stripped or stripped.startswith("%%"):
            continue
        if stripped.count("[") != stripped.count("]"):
            return False, f"Unbalanced square brackets on line {idx}: {stripped}"

        # Ignore valid Mermaid cylinder syntax [(Label)] before checking [Label (note)]
        without_cylinders = re.sub(r"\[\([^()\[\]]*\)\]", "", stripped)
        if re.search(r"\[[^\"\]]*\([^\"\]]*\)[^\"\]]*\]", without_cylinders):
            return False, (
                f"Unquoted parentheses inside bracket label on line {idx}: {stripped}. "
                'Wrap labels in double quotes like A["FastAPI (Render)"].'
            )

    return True, None
