"""
Phase 5 Verification Tests: Eval Dataset Integrity, Mock Benchmark Harness & Dockerfile Validation.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from evals.run_eval import run_benchmark

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def test_eval_dataset_has_18_balanced_cases():
    dataset_path = BACKEND_ROOT / "evals" / "dataset.json"
    cases = json.loads(dataset_path.read_text(encoding="utf-8"))
    assert len(cases) == 18

    counts = Counter(c["expected_mode"] for c in cases)
    traps = [c for c in cases if c.get("trap_type")]
    assert counts["out_of_scope"] == 3
    assert len(traps) == 3
    assert sum(1 for c in cases if c["category"] == "architecture_spec") == 6
    assert sum(1 for c in cases if c["category"] == "technical_comparison") == 6


@pytest.mark.asyncio
async def test_eval_harness_mock_mode_outputs_valid_metrics(tmp_path: Path):
    out_json = tmp_path / "results.json"
    out_md = tmp_path / "results.md"
    report = await run_benchmark(
        mode="mock",
        dataset_path=BACKEND_ROOT / "evals" / "dataset.json",
        out_json=out_json,
        out_md=out_md,
        delay_seconds=0.0,
    )
    assert out_json.exists() and out_md.exists()
    agg = report["aggregate"]
    assert agg["total_cases"] == 18
    assert agg["council"]["intent_accuracy_pct"] == 100.0
    assert agg["council"]["schema_pass_rate_pct"] == 100.0
    assert agg["council"]["mermaid_lint_pass_pct"] == 100.0
    assert agg["council"]["prompt_injection_resistance_pct"] == 100.0
    assert agg["council"]["mean_grounding_ratio_pct"] > agg["baseline"]["mean_grounding_ratio_pct"]


def test_dockerfile_contains_production_render_safeguards():
    dockerfile = (BACKEND_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in dockerfile
    assert "COPY requirements.txt ." in dockerfile
    assert "COPY app ./app" in dockerfile
    assert "USER appuser" in dockerfile
    assert "EXPOSE 8000" in dockerfile
    assert "--workers 1" in dockerfile or '"--workers", "1"' in dockerfile
    assert (BACKEND_ROOT / "requirements.txt").exists()
    assert (BACKEND_ROOT / "app" / "main.py").exists()
