"""Seed spec parsing, parallel seeds, and fault-check."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from _tbf_cli_util import sim_home

from tbf.cli import parse_seeds
from tbf_cosim.sims import available_sims, tbf_lib_dir

REPO = repo_root()


def test_parse_seeds_range_list_and_mix():
    assert parse_seeds("1..4") == [1, 2, 3, 4]
    assert parse_seeds("8..8") == [8]
    assert parse_seeds("1,2,7") == [1, 2, 7]
    assert parse_seeds("1..3,42") == [1, 2, 3, 42]
    assert parse_seeds(" 1..2 , 9 ") == [1, 2, 9]


@pytest.mark.parametrize(
    "spec",
    ["", "   ", "1..", "..4", "a", "1,,2", "5..1", "1..2..3", "1.2", "1..x"],
)
def test_parse_seeds_bad_input(spec: str):
    with pytest.raises(ValueError):
        parse_seeds(spec)


def _run_tbf(args: list[str], workdir: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["HOME"] = sim_home()
    env["PYTHONPATH"] = str(tbf_lib_dir() / "py")
    cmd = [sys.executable, "-m", "tbf", *args]
    if workdir is not None:
        cmd.extend(["--workdir", str(workdir)])
    return subprocess.run(
        cmd,
        cwd=str(REPO),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


@pytest.mark.skipif("nvc" not in available_sims(), reason="nvc is not available")
def test_seeds_fifo_rand(tmp_path: Path):
    work = tmp_path / "seeds"
    proc = _run_tbf(
        ["run", "tb_tbf_fifo_rand", "--sim", "nvc", "--seeds", "1..8", "-j", "4"],
        work,
    )
    print(proc.stdout)
    print(proc.stderr, file=sys.stderr)
    assert proc.returncode == 0, proc.stderr
    assert "tbf: seeds 8/8 PASS tb_tbf_fifo_rand sim=nvc" in proc.stdout
    doc = json.loads((work / "seeds.json").read_text(encoding="utf-8"))
    rows = doc["seeds"]
    assert len(rows) == 8
    dirs = []
    for index, row in enumerate(rows, start=1):
        assert row["verdict"] == "PASS"
        assert row["seed"] == index
        assert Path(row["workdir"]).name == f"seed_{index}"
        dirs.append(row["workdir"])
        summary = json.loads((Path(row["workdir"]) / "tbf_summary.json").read_text(encoding="utf-8"))
        assert summary["seed"] == index
    assert len(set(dirs)) == 8


@pytest.mark.skipif("nvc" not in available_sims(), reason="nvc is not available")
def test_fault_check_fifo_rand(tmp_path: Path):
    proc = _run_tbf(
        ["run", "tb_tbf_fifo_rand", "--sim", "nvc", "--fault-check", "g_FAULT=1", "--workdir", str(tmp_path / "ok")],
    )
    print(proc.stdout)
    print(proc.stderr, file=sys.stderr)
    assert proc.returncode == 0, proc.stderr
    assert "tbf: fault-check ok g_FAULT=1" in proc.stdout


@pytest.mark.skipif("nvc" not in available_sims(), reason="nvc is not available")
def test_fault_check_that_cannot_fail(tmp_path: Path):
    work = tmp_path / "nofail"
    proc = _run_tbf(
        ["run", "tb_tbf_core", "--sim", "nvc", "--fault-check", "g_UNUSED_X=1"],
        work,
    )
    print(proc.stdout)
    print(proc.stderr, file=sys.stderr)
    if proc.returncode == 2:
        proc = _run_tbf(
            ["run", "tb_tbf_core", "--sim", "nvc", "--fault-check", "g_FAIL=0"],
            work / "fallback",
        )
        print(proc.stdout)
        print(proc.stderr, file=sys.stderr)
    assert proc.returncode == 1
    assert "FAULT-CHECK FAILED" in proc.stdout
    assert "passed but must fail" in proc.stdout
