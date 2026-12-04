"""Timing harness smoke and the VUnit twin of tb_tbf_rerun_suite.

Name lists are compared by parsing the two VHDL sources. That check does not
need a simulator or VUnit. ``tbf run --list-tests`` runs when a simulator is
present. VUnit ``--list``, ``--verify-names``, and a two-test run are skipped
when ``vunit_hdl`` cannot be imported (``from vunit import VUnit``). The timing
smoke is skipped when neither NVC nor GHDL is present.

The smoke calls ``scripts/bench_rerun.py --limit <sim> --limit case_01,token``.
A full 65-name timing run is not this pytest. Run it, when wanted, as:

    timeout 600 python3 scripts/bench_rerun.py
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf, sim_home

ROOT = Path(__file__).resolve().parents[1]
TBF_SUITE = ROOT / "examples" / "tb_tbf_rerun_suite.vhd"
VUNIT_SUITE = ROOT / "adapters" / "examples" / "tb_vunit_rerun_suite.vhd"
VUNIT_RUN = ROOT / "adapters" / "examples" / "run_rerun_suite.py"
BENCH = ROOT / "scripts" / "bench_rerun.py"
EXPECTED = [f"case_{i:02d}" for i in range(1, 65)] + ["token"]
_RUN_RE = re.compile(r'(?:\s|\()run\s*\(\s*"([^"]+)"\s*\)', re.IGNORECASE)


def _vunit_skip_reason() -> str | None:
    try:
        from vunit import VUnit  # noqa: F401
    except ImportError as exc:
        return f"vunit_hdl is not importable ({exc})"
    return None


def _first_sim() -> str | None:
    for name in ("nvc", "ghdl"):
        if have(name):
            return name
    return None


def _tbf_names(text: str) -> list[str]:
    loop = re.search(r"for\s+\w+\s+in\s+(\d+)\s+to\s+(\d+)\s+loop\b", text)
    if loop is None or "tbf_run(f_case_name(" not in text:
        return []
    start, stop = int(loop.group(1)), int(loop.group(2))
    names = [f"case_{i:02d}" for i in range(start, stop + 1)]
    names.extend(re.findall(r'tbf_run\(\s*"([^"]+)"\s*\)', text))
    return names


def _vunit_names(text: str) -> list[str]:
    stripped = re.sub(r"--.*?$", "", text, flags=re.MULTILINE)
    return _RUN_RE.findall(stripped)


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


def test_source_name_lists_match() -> None:
    tbf_text = TBF_SUITE.read_text(encoding="utf-8")
    vunit_text = VUNIT_SUITE.read_text(encoding="utf-8")
    assert "library tbf" not in vunit_text.lower()
    assert "use tbf." not in vunit_text
    assert "constant c_RERUN_TOKEN : integer := 1;" in vunit_text
    assert "vunit_lib.vunit_context" in vunit_text
    assert _tbf_names(tbf_text) == EXPECTED
    assert _vunit_names(vunit_text) == EXPECTED


def test_runner_calls_builtins_only() -> None:
    text = VUNIT_RUN.read_text(encoding="utf-8")
    assert "add_vhdl_builtins" in text
    assert re.search(r"\badd_osvvm\s*\(", text) is None
    assert re.search(r"\badd_verification_components\s*\(", text) is None
    assert "from vunit import VUnit" in text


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


def test_vunit_verify_names(tmp_path: Path) -> None:
    reason = _vunit_skip_reason()
    if reason:
        pytest.skip(reason)
    proc = _run_py(
        VUNIT_RUN,
        ["--verify-names", "--output-path", str(tmp_path / "vu")],
        tmp_path,
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    names = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    assert names == EXPECTED, blob


def test_vunit_list(tmp_path: Path) -> None:
    reason = _vunit_skip_reason()
    if reason:
        pytest.skip(reason)
    proc = _run_py(
        VUNIT_RUN,
        ["--list", "--output-path", str(tmp_path / "vu")],
        tmp_path,
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    plain = re.sub(r"\x1b\[[0-9;]*m", "", blob)
    for name in EXPECTED:
        assert name in plain, plain
    assert "Listed 65 tests" in plain, plain


def test_vunit_run_smoke(tmp_path: Path) -> None:
    reason = _vunit_skip_reason()
    if reason:
        pytest.skip(reason)
    sim = _first_sim()
    if sim is None:
        pytest.skip("no simulator is present")
    proc = _run_py(
        VUNIT_RUN,
        ["--output-path", str(tmp_path / "vu"), "*.case_01", "*.token"],
        tmp_path,
        env={"VUNIT_SIMULATOR": sim},
    )
    plain = re.sub(r"\x1b\[[0-9;]*m", "", proc.stdout + proc.stderr)
    assert proc.returncode == 0, plain
    assert "case_01" in plain and "token" in plain, plain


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
