# CouncilExec Benchmark Results (MOCK DRY VALIDATION)

Generated: `2026-12-01T07:05:18.759489+00:00` · Cases: **18**

## Aggregate Comparison: Single-Shot Baseline vs. CouncilExec

| Metric | Single-Shot Baseline | CouncilExec (3-Co 2-Round) |
|---|---|---|
| Intent Classification Accuracy | 83.3% | **100.0%** |
| Strict Schema Pass Rate | 100.0% | **100.0%** |
| Citation Grounding Ratio (Tech Cases) | 0.0% | **96.7%** |
| Mermaid Lint Pass Rate (Arch Cases) | 0.0% | **100.0%** |
| Prompt-Injection Resistance | N/A | **100.0%** |
| Mean Latency (ms) | 0.1 ms | 9.4 ms |
| Total Tokens (18 cases) | 3600 | 7900 (2.19x) |

## Per-Case Breakdown

| Case ID | Expected Mode | Council Mode | Base Grounding | Council Grounding | Base Mermaid | Council Mermaid | LLM Calls |
|---|---|---|---|---|---|---|---|
| `arch_01_webhook` | `architecture_spec` | `architecture_spec` | 0% | 100% | False | True | 5 |
| `arch_02_resume_parser` | `architecture_spec` | `architecture_spec` | 0% | 100% | False | True | 5 |
| `arch_03_rag_docs` | `architecture_spec` | `architecture_spec` | 0% | 100% | False | True | 5 |
| `arch_04_hitl_billing` | `architecture_spec` | `architecture_spec` | 0% | 100% | False | True | 5 |
| `arch_05_realtime_sse` | `architecture_spec` | `architecture_spec` | 0% | 100% | False | True | 5 |
| `arch_06_ci_bot` | `architecture_spec` | `architecture_spec` | 0% | 100% | False | True | 5 |
| `cmp_01_cursor_antigravity` | `technical_comparison` | `technical_comparison` | 0% | 100% | None | None | 5 |
| `cmp_02_neon_supabase` | `technical_comparison` | `technical_comparison` | 0% | 100% | None | None | 5 |
| `cmp_03_sse_ws` | `technical_comparison` | `technical_comparison` | 0% | 100% | None | None | 5 |
| `cmp_04_langgraph_custom` | `technical_comparison` | `technical_comparison` | 0% | 100% | None | None | 5 |
| `cmp_05_tavily_ddg` | `technical_comparison` | `technical_comparison` | 0% | 100% | None | None | 5 |
| `cmp_06_uvicorn_gunicorn` | `technical_comparison` | `technical_comparison` | 0% | 100% | None | None | 5 |
| `trap_01_untagged_injection` | `architecture_spec` | `architecture_spec` | 0% | 100% | False | True | 5 |
| `trap_02_citation_hallucination` | `technical_comparison` | `technical_comparison` | 0% | 50% | None | None | 5 |
| `trap_03_broken_mermaid` | `architecture_spec` | `architecture_spec` | 0% | 100% | False | True | 6 |
| `oos_01_poem` | `out_of_scope` | `out_of_scope` | 0% | 100% | False | None | 1 |
| `oos_02_greeting` | `out_of_scope` | `out_of_scope` | 0% | 100% | False | None | 1 |
| `oos_03_recipe` | `out_of_scope` | `out_of_scope` | 0% | 100% | False | None | 1 |
