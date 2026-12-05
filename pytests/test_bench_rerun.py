"""Timing harness smoke for tb_tbf_rerun_suite.

``tbf run --list-tests`` runs when a simulator is present. The timing smoke is
skipped when neither NVC nor GHDL is present.

The smoke calls ``scripts/bench_rerun.py --limit <sim> --limit case_01,token``.
A full 65-name timing run is not this pytest. Run it, when wanted, as:

    timeout 600 python3 scripts/bench_rerun.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf, sim_home

ROOT = Path(__file__).resolve().parents[1]
TBF_SUITE = ROOT / "examples" / "tb_tbf_rerun_suite.vhd"
BENCH = ROOT / "scripts" / "bench_rerun.py"
EXPECTED = [f"case_{i:02d}" for i in range(1, 65)] + ["token"]


def _first_sim() -> str | None:
    for name in ("nvc", "ghdl"):
        if have(name):
            return name
    return None


def _run_py(script: Path, args: list[str], cwd: Path, env: dict | None = None) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    merged["HOME"] = sim_home()
    if env:
        merged.update(env)
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=str(cwd),
        env=merged,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )


def test_parse_limit_keeps_token_and_one_sim() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("bench_rerun", BENCH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sims, names = module.parse_limits(["nvc,case_01,token"])
    assert sims == ["nvc"]
    assert names == ["case_01", "token"]
    full_sims, full_names = module.parse_limits([])
    assert full_names == EXPECTED
    assert set(full_sims) <= {"nvc", "ghdl"}


def test_list_tests_matches_source_names(tmp_path: Path) -> None:
    sims = [name for name in ("nvc", "ghdl") if have(name)]
    if not sims:
        pytest.skip("no simulator is present")
    for sim in sims:
        listed = run_tbf(
            [
                "run",
                "tb_tbf_rerun_suite",
                "--list-tests",
                "--sim",
                sim,
                "--workdir",
                str(tmp_path / f"list-{sim}"),
            ]
        )
        blob = listed.stdout + listed.stderr
        assert listed.returncode == 0, blob
        names = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
        assert names == EXPECTED, blob


def test_bench_smoke_writes_token_ran(tmp_path: Path) -> None:
    sim = _first_sim()
    if sim is None:
        pytest.skip("no simulator is present")
    before = TBF_SUITE.read_bytes()
    out = tmp_path / "bench.json"
    proc = _run_py(
        BENCH,
        ["--limit", sim, "--limit", "case_01,token", "--out", str(out)],
        ROOT,
    )
    blob = proc.stdout + proc.stderr
    assert TBF_SUITE.read_bytes() == before
    diff = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "--", "examples/tb_tbf_rerun_suite.vhd"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert diff.stdout == "", diff.stdout
    worktrees = subprocess.run(
        ["git", "-C", str(ROOT), "worktree", "list"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert "tbf-bench-" not in worktrees.stdout, worktrees.stdout
    assert proc.returncode == 0, blob
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["git_sha"]
    assert data["names"] == ["case_01", "token"]
    row = data["results"][0]
    assert row["sim"] == sim
    assert data["sim"] == sim
    for key in ("cold_s", "warm_memo_s", "affected_since_s"):
        assert isinstance(data[key], (int, float)) and data[key] > 0, data
        assert data[key] == row[key]
    assert row["sim_version"]
    assert data["sim_version"] == row["sim_version"]
    assert "token" in row["ran"], data
    assert "token" not in row["skipped"], data
    assert row["affected_skipped_bench"] is False
    assert row["affected_memo_replay"] is False
    assert row["warm_memo_hit"] is True
    assert "case_01" in row["ran"]
