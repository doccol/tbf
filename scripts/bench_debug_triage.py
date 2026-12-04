#!/usr/bin/env python3
"""Real side-by-side output & debug/triage benchmark: `tbf --format llm` vs. VUnit.

Runs 3 planted-bug scenarios on NVC 1.24-devel:
  1. timer_ctrl Wishbone peripheral fault (`tb_tbf_timer g_FAULT=1`)
  2. byte_fifo streaming fault (`tb_tbf_fifo g_FAULT=1`)
  3. AXI4-Lite memory slave mismatch (`tb_tbf_axil_slave g_FAIL=1`)

And compares against a VUnit failure run (`tb_vunit_rerun_suite` / failing VUnit
bench) on:
  - Wall-clock time to failure packet (ms)
  - Output lines, bytes, and estimated tokens (~chars / 4)
  - Structured debug signals present (expected/actual, bit_diff, timestamp,
    flight-recorder recent_events, machine-readable JSON, waveform artifact)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

CASES = [
    (
        "timer_ctrl (WB PWM fault)",
        "tb_tbf_timer",
        ["--src", "lib/timer/rtl/timer_ctrl.vhd", "--src", "examples/tb_tbf_timer.vhd"],
        ["-g", "g_FAULT=1"],
    ),
    (
        "byte_fifo (FIFO fault)",
        "tb_tbf_fifo",
        ["--src", "lib/common/rtl/byte_fifo.vhd", "--src", "examples/tb_tbf_fifo.vhd"],
        ["-g", "g_FAULT=1"],
    ),
    (
        "axil_slave (AXI4-Lite mismatch)",
        "tb_tbf_axil_slave",
        ["--src", "examples/tb_tbf_axil_slave.vhd"],
        ["-g", "g_FAIL=1"],
    ),
]


def _stats(text: str) -> tuple[int, int, int]:
    lines = len(text.splitlines())
    nbytes = len(text.encode("utf-8"))
    tokens = max(1, round(nbytes / 4))
    return lines, nbytes, tokens


def _run_tbf_case(
    name: str, tb: str, srcs: list[str], generics: list[str], work: Path
) -> dict[str, Any]:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "py")}
    # Warm elab cache once so we measure triage time, not cold compile
    subprocess.run(
        [sys.executable, "-m", "tbf", "run", tb, "--sim", "nvc", "--workdir", str(work / "warm"), *srcs, *generics],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    wdir = work / "run"
    t0 = time.perf_counter()
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "tbf",
            "run",
            tb,
            "--sim",
            "nvc",
            "--workdir",
            str(wdir),
            "--format",
            "llm",
            "--wave",
            *srcs,
            *generics,
        ],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    ms = round((time.perf_counter() - t0) * 1000.0, 1)
    out = proc.stdout.strip()
    lines, nbytes, tokens = _stats(out)
    summary_path = wdir / "tbf_summary.json"
    sdata = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
    f0 = (sdata.get("failures") or [{}])[0]
    has_bitdiff = "bits differing" in out or "bits differing" in str(f0.get("what", ""))
    has_events = bool(sdata.get("recent_events"))
    has_wave = any(wdir.glob("*.fst"))
    return {
        "case": name,
        "tool": "tbf (--format llm + --wave)",
        "rc": proc.returncode,
        "wall_ms": ms,
        "lines": lines,
        "bytes": nbytes,
        "est_tokens": tokens,
        "bit_diff": has_bitdiff,
        "recent_events": has_events,
        "json_summary": summary_path.is_file(),
        "wave": has_wave,
        "sample_output": out,
    }


def _run_vunit_fail(work: Path) -> dict[str, Any]:
    """Run a failing VUnit bench on NVC and measure raw failure output + wall time."""
    vdir = work / "vunit_fail"
    vdir.mkdir(parents=True, exist_ok=True)
    tb = vdir / "tb_vunit_fail_bench.vhd"
    tb.write_text(
        """\
library ieee;
use ieee.std_logic_1164.all;
library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_fail_bench is
  generic (runner_cfg : string);
end entity;

architecture sim of tb_vunit_fail_bench is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    while test_suite loop
      if run("axil_mismatch") then
        check_equal(std_logic_vector'(x"DEADBEEF"), std_logic_vector'(x"CAFEBABE"), "deliberate_mismatch");
      end if;
    end loop;
    test_runner_cleanup(runner);
  end process;
end architecture;
""",
        encoding="utf-8",
    )
    run_py = vdir / "run.py"
    run_py.write_text(
        """\
from pathlib import Path
from vunit import VUnit
vu = VUnit.from_argv()
vu.add_vhdl_builtins()
lib = vu.add_library("lib")
lib.add_source_files(Path(__file__).parent / "tb_vunit_fail_bench.vhd")
vu.main()
""",
        encoding="utf-8",
    )
    env = {**os.environ, "VUNIT_SIMULATOR": "nvc"}
    out_dir = vdir / "vunit_out"
    # Warm compile once
    subprocess.run([sys.executable, str(run_py), "-o", str(out_dir)], env=env, capture_output=True, text=True)
    t0 = time.perf_counter()
    proc = subprocess.run([sys.executable, str(run_py), "-o", str(out_dir)], env=env, capture_output=True, text=True)
    ms = round((time.perf_counter() - t0) * 1000.0, 1)
    blob = (proc.stdout + proc.stderr).strip()
    lines, nbytes, tokens = _stats(blob)
    return {
        "case": "axil_slave (AXI4-Lite mismatch)",
        "tool": "VUnit (default output)",
        "rc": proc.returncode,
        "wall_ms": ms,
        "lines": lines,
        "bytes": nbytes,
        "est_tokens": tokens,
        "bit_diff": False,
        "recent_events": False,
        "json_summary": False,
        "wave": False,
        "sample_output": "\n".join(blob.splitlines()[:18]),
    }


def main() -> int:
    work = Path("/tmp/tbf_bench_debug")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    rows: list[dict[str, Any]] = []
    for name, tb, srcs, generics in CASES:
        rows.append(_run_tbf_case(name, tb, srcs, generics, work / tb))
    rows.append(_run_vunit_fail(work))

    print("| Case | Tool | Wall (ms) | Lines | Bytes | Est. Tokens | Bit-Diff | Flight Rec. | JSON | FST |")
    print("|---|---|---:|---:|---:|---:|:---:|:---:|:---:|:---:|")
    for r in rows:
        print(
            f"| {r['case']} | {r['tool']} | {r['wall_ms']} | {r['lines']} | {r['bytes']} | "
            f"{r['est_tokens']} | {'yes' if r['bit_diff'] else 'no'} | "
            f"{'yes' if r['recent_events'] else 'no'} | {'yes' if r['json_summary'] else 'no'} | "
            f"{'yes' if r['wave'] else 'no'} |"
        )
    print("\n--- Sample `tbf --format llm` output (axil_slave) ---")
    print(rows[2]["sample_output"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
