"""Unit tests for deterministic citation deduplication, sequential re-indexing, and Judge prompts."""

from __future__ import annotations

from app.prompts.registry import get_prompt
from app.verifiers import reindex_and_clean_spec


def test_deduplicates_repeated_adjacent_citations_and_preserves_code_spans():
    fetched = [
        "https://docs.example.com/a",
        "https://docs.example.com/b",
        "https://docs.example.com/c",
    ]
    cited = list(fetched)
    md = (
        "## Architecture\n"
        "First service [1], middle cache [2], and worker [3], [3].\n"
        "Repeated with space [3] [3] and adjacent [3][3].\n"
        "Example slice `[3], [3]` stays untouched inside code.\n"
    )
    cleaned_md, _, _, ver = reindex_and_clean_spec(md, cited, fetched)

    assert ver.verified_urls == fetched
    assert "[3], [3]" not in cleaned_md.replace("`[3], [3]`", "")
    assert "[3] [3]" not in cleaned_md
    assert "[3][3]" not in cleaned_md
    assert "worker [3]." in cleaned_md
    assert "`[3], [3]`" in cleaned_md


def test_sequential_reindexing_1_3_5_maps_to_1_2_3_and_matches_citations_1_to_1():
    fetched = [f"https://docs.example.com/src{i}" for i in range(1, 6)]
    cited = list(fetched)
    md = (
        "## Overview\n"
        "Ingest tier relies on SSE [1] and Neon connection pooling [3], [3].\n"
        "See combined benchmarks [1], [5] for throughput targets.\n"
    )
    cleaned_md, _, _, ver = reindex_and_clean_spec(md, cited, fetched)

    # Unreferenced citations (src2, src4) are excluded so returned list matches [1]..[3] 1:1
    assert ver.verified_urls == [
        "https://docs.example.com/src1",
        "https://docs.example.com/src3",
        "https://docs.example.com/src5",
    ]
    assert ver.grounding_ratio == 1.0
    assert "[1]" in cleaned_md
    assert "[2]" in cleaned_md
    assert "[3]" in cleaned_md
    assert "[5]" not in cleaned_md
    assert "[4]" not in cleaned_md
    assert "pooling [2]." in cleaned_md
    assert "benchmarks [1][3] for" in cleaned_md


def test_double_bracket_citations_and_trailing_backslash_escapes_stripped():
    fetched = [f"https://docs.example.com/r{i}" for i in range(1, 5)]
    cited = list(fetched)
    md = (
        "## Architecture Overview \\\n"
        "Primary gateway uses SSE [[1]] and Redis [[3]], [[3]] for Pub/Sub. \\\n"
        "Preserve spacing around `[[1]]` and `[3], [3]` inline code.\n"
        "```bash\ncurl -s https://docs.example.com/r1 \\\n  -H 'Accept: text/event-stream'\n```\n"
        "Standalone [[1], [4]] combined ref and stray trailing slash \\\n"
    )
    cleaned_md, _, _, ver = reindex_and_clean_spec(md, cited, fetched)

    assert ver.verified_urls == [
        "https://docs.example.com/r1",
        "https://docs.example.com/r3",
        "https://docs.example.com/r4",
    ]
    assert "[[" not in cleaned_md.replace("`[[1]]`", "")
    assert "]]" not in cleaned_md.replace("`[[1]]`", "")
    assert "SSE [1] and Redis [2] for Pub/Sub." in cleaned_md
    assert "Preserve spacing around `[[1]]` and `[3], [3]` inline code." in cleaned_md
    assert "Standalone [1][3] combined ref and stray trailing slash" in cleaned_md
    assert "Overview \\" not in cleaned_md
    # Fenced bash block keeps shell continuation backslash intact
    assert "https://docs.example.com/r1 \\\n" in cleaned_md


def test_comma_separated_multi_citation_groups_reindexed_and_invalid_dropped():
    fetched = [f"https://docs.example.com/p{i}" for i in range(1, 9)]
    cited = list(fetched)
    md = (
        "## Tradeoffs\n"
        "Primary design uses [1, 2] and secondary [7, 8].\n"
        "Partial invalid ref [1, 99] keeps valid index.\n"
        "All invalid [98, 99] removed cleanly.\n"
        "Duplicate inside group [7, 7, 8] deduplicates cleanly.\n"
    )
    cleaned_md, _, _, ver = reindex_and_clean_spec(md, cited, fetched)

    assert ver.verified_urls == [
        "https://docs.example.com/p1",
        "https://docs.example.com/p2",
        "https://docs.example.com/p7",
        "https://docs.example.com/p8",
    ]
    assert ver.grounding_ratio == 1.0
    assert "Primary design uses [1, 2] and secondary [3, 4]." in cleaned_md
    assert "Partial invalid ref [1] keeps valid index." in cleaned_md
    assert "All invalid removed cleanly." in cleaned_md
    assert "[]" not in cleaned_md
    assert "Duplicate inside group [3, 4] deduplicates cleanly." in cleaned_md


def test_judge_prompts_enforce_binding_directives_security_and_domain_mermaid():
    spec_prompt = get_prompt("judge_spec").system_prompt
    cmp_prompt = get_prompt("judge_comparison").system_prompt

    for p in (spec_prompt, cmp_prompt):
        assert "BINDING USER DIRECTIVES" in p
        assert "Steering Conflict" in p
        assert "Failure Modes" in p
        assert "Security" in p
        assert "SSRF" in p
        assert "prompt injection" in p
        assert "900 words" in p

    assert "CONSTRAINT AUDIT" in spec_prompt
    assert "SCHEMA-TO-PROSE PARITY" in spec_prompt
    assert "user_id" in spec_prompt

    for section in (
        "Architecture Overview",
        "Component Breakdown",
        "Data Model Schemas",
        "Tradeoffs & Risks",
        "Failure Modes",
        "Security",
    ):
        assert section in spec_prompt
    assert "@neondatabase/serverless" in spec_prompt
    assert "HITL" in spec_prompt
    assert "Client -> API -> DB" in spec_prompt
