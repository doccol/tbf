"""Unit and live subset E2E tests for `tbf.bench` LLM RTL benchmark harness."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from _tbf_cli_util import REPO
from tbf.bench import (
    ScenarioResult,
    SideMetrics,
    aggregate_benchmark,
    format_markdown_table,
    run_benchmark,
)


def _ensure_nvc() -> str | None:
    cand = REPO.parent / "nvc" / "build" / "bin"
    if cand.is_dir() and str(cand) not in os.environ.get("PATH", ""):
        os.environ["PATH"] = str(cand) + os.pathsep + os.environ.get("PATH", "")
    return shutil.which("nvc")


def test_aggregate_benchmark_and_markdown_table() -> None:
    results = [
        ScenarioResult(
            name="bug_one",
            category="compile",
            expects_detection=True,
            baseline=SideMetrics(
                rc=1,
                detected=True,
                false_positive=False,
                has_file_line=True,
                has_snippet=False,
                has_hint_or_root_cause=False,
                output_bytes=400,
                approx_tokens=100,
                output_lines=8,
                wall_ms=30,
                summary="raw fail",
            ),
            tbf=SideMetrics(
                rc=2,
                detected=True,
                false_positive=False,
                has_file_line=True,
                has_snippet=True,
                has_hint_or_root_cause=True,
                output_bytes=320,
                approx_tokens=80,
                output_lines=6,
                wall_ms=40,
                summary="tbf fail",
            ),
        ),
        ScenarioResult(
            name="bug_two",
            category="cdc",
            expects_detection=True,
            baseline=SideMetrics(
                rc=0,
                detected=False,
                false_positive=False,
                has_file_line=False,
                has_snippet=False,
                has_hint_or_root_cause=False,
                output_bytes=80,
                approx_tokens=20,
                output_lines=2,
                wall_ms=25,
                summary="raw miss",
            ),
            tbf=SideMetrics(
                rc=1,
                detected=True,
                false_positive=False,
                has_file_line=True,
                has_snippet=False,
                has_hint_or_root_cause=True,
                output_bytes=200,
                approx_tokens=50,
                output_lines=4,
                wall_ms=60,
                summary="tbf cdc",
            ),
        ),
        ScenarioResult(
            name="clean_one",
            category="clean",
            expects_detection=False,
            baseline=SideMetrics(
                rc=0,
                detected=False,
                false_positive=False,
                has_file_line=False,
                has_snippet=False,
                has_hint_or_root_cause=False,
                output_bytes=40,
                approx_tokens=10,
                output_lines=1,
                wall_ms=20,
                summary="ok",
            ),
            tbf=SideMetrics(
                rc=0,
                detected=False,
                false_positive=False,
                has_file_line=False,
                has_snippet=False,
                has_hint_or_root_cause=False,
                output_bytes=160,
                approx_tokens=40,
                output_lines=3,
                wall_ms=120,
                summary="SIGNOFF PASS",
            ),
        ),
        ScenarioResult(name="skipped_sc", category="eq", expects_detection=True, skipped=True, skip_reason="no z3"),
    ]

    agg = aggregate_benchmark(results)
    assert agg["total_scenarios"] == 4
    assert agg["skipped"] == 1
    assert agg["baseline"]["bugs_detected"] == 1
    assert agg["baseline"]["detection_rate_pct"] == 50.0
    assert agg["baseline"]["false_positives"] == 0
    assert agg["tbf"]["bugs_detected"] == 2
    assert agg["tbf"]["detection_rate_pct"] == 100.0
    assert agg["tbf"]["hint_or_root_cause_pct"] == 100.0
    assert agg["tbf"]["median_tokens"] == 50

    report = {
        "schema_version": 1,
        "aggregate": agg,
        "scenarios": [
            {
                "name": r.name,
                "category": r.category,
                "expects_detection": r.expects_detection,
                "skipped": r.skipped,
                "skip_reason": r.skip_reason,
                "baseline": None if r.baseline is None else r.baseline.__dict__,
                "tbf": None if r.tbf is None else r.tbf.__dict__,
            }
            for r in results
        ],
    }
    md = format_markdown_table(report)
    assert "bug_one" in md
    assert "bug_two" in md
    assert "clean_one" in md
    assert "skipped_sc" in md
    assert "100.0%" in md


@pytest.mark.skipif(not (_ensure_nvc() and shutil.which("forkline") and shutil.which("z3")), reason="nvc, forkline, z3 required")
def test_live_benchmark_subset(tmp_path: Path) -> None:
    report = run_benchmark(
        [
            "compile_missing_import_and_port_typo",
            "cdc_unsynchronized_crossing",
            "clean_signoff_pass",
        ],
        work_root=tmp_path / "bench_sub",
    )
    agg = report["aggregate"]
    assert agg["skipped"] == 0
    assert agg["tbf"]["bugs_detected"] == 2
    assert agg["tbf"]["false_positives"] == 0
    assert agg["tbf"]["file_line_pct"] == 100.0
    by_name = {s["name"]: s for s in report["scenarios"]}
    assert by_name["clean_signoff_pass"]["tbf"]["rc"] == 0
    assert by_name["cdc_unsynchronized_crossing"]["tbf"]["has_file_line"] is True
