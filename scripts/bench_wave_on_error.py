#!/usr/bin/env python3
"""Benchmark wall time and FST size for no-wave vs full-wave vs --wave-on-error vs --rewind.

Runs `examples/tb_tbf_tasks_stress.vhd` with `g_FAIL=1` (5,000 tasks followed by
a failure at the end) on fork NVC (or stock NVC) so the overhead of full-design
wave dumping vs. the `--wave-on-error=20us` ring buffer is directly measurable.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TB = ROOT / "examples" / "tb_tbf_tasks_stress.vhd"


def _file_kb(path: Path) -> float:
    return round(path.stat().st_size / 1024.0, 1) if path.is_file() else 0.0


def _run_tbf(args: list[str], env_extra: dict[str, str] | None = None) -> tuple[int, float, str]:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "py")}
    if env_extra:
        env.update(env_extra)
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-m", "tbf", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    return proc.returncode, dt_ms, proc.stdout + proc.stderr


def main() -> int:
    ap = argparse.ArgumentParser(description="Benchmark --wave-on-error vs full-wave vs no-wave")
    ap.add_argument("--sim", default="fork", help="tbf simulator name (default: fork)")
    ap.add_argument("--workdir", default="/tmp/tbf_bench_woe", help="scratch workdir")
    ap.add_argument("--json", action="store_true", help="emit JSON only")
    args = ap.parse_args()

    base = Path(args.workdir)
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)

    # Warm elaboration cache once so all modes measure simulation + wave overhead cleanly
    _run_tbf(
        ["run", "tb_tbf_tasks_stress", "--sim", args.sim, "--workdir", str(base / "warm"), "--src", str(TB)],
        {"TBF_WAVE": "0"},
    )

    rows: list[dict[str, Any]] = []

    # 1. No waves (baseline)
    w_nowave = base / "nowave"
    rc, ms, _ = _run_tbf(
        ["run", "tb_tbf_tasks_stress", "--sim", args.sim, "--workdir", str(w_nowave), "--src", str(TB), "-g", "g_FAIL=1"],
        {"TBF_WAVE": "0"},
    )
    rows.append({"mode": "TBF_WAVE=0 (no waves)", "rc": rc, "wall_ms": ms, "fst_kb": _file_kb(w_nowave / "fail.fst")})

    # 2. Full wave (plain NVC without --wave-on-error if using nvc, or explicit full wave)
    w_full = base / "full"
    nvc_sim = "nvc" if args.sim == "fork" and shutil.which("nvc") else args.sim
    rc, ms, _ = _run_tbf(
        ["run", "tb_tbf_tasks_stress", "--sim", nvc_sim, "--workdir", str(w_full), "--src", str(TB), "-g", "g_FAIL=1", "--wave", str(w_full / "all.fst")],
        {"TBF_WAVE": "1"},
    )
    rows.append({"mode": f"Full --wave ({nvc_sim})", "rc": rc, "wall_ms": ms, "fst_kb": _file_kb(w_full / "all.fst")})

    # 3. Fork NVC --wave-on-error=20us (default when TBF_WAVE=1 on fork)
    w_woe = base / "woe"
    rc, ms, _ = _run_tbf(
        ["run", "tb_tbf_tasks_stress", "--sim", args.sim, "--workdir", str(w_woe), "--src", str(TB), "-g", "g_FAIL=1", "--wave", str(w_woe / "fail.fst")],
        {"TBF_WAVE": "1"},
    )
    rows.append({"mode": "Fork --wave-on-error=20us", "rc": rc, "wall_ms": ms, "fst_kb": _file_kb(w_woe / "fail.fst")})

    # 4. --rewind (soak without waves, replay with waves on failure)
    w_rew = base / "rewind"
    rc, ms, _ = _run_tbf(
        ["run", "tb_tbf_tasks_stress", "--sim", args.sim, "--workdir", str(w_rew), "--src", str(TB), "-g", "g_FAIL=1", "--rewind"],
    )
    rows.append({"mode": "tbf run --rewind", "rc": rc, "wall_ms": ms, "fst_kb": _file_kb(w_rew / "fail.fst")})

    if args.json:
        print(json.dumps({"sim": args.sim, "results": rows}, indent=2))
    else:
        print("| Mode | Exit | Wall (ms) | FST (KB) |")
        print("|---|---:|---:|---:|")
        for r in rows:
            print(f"| {r['mode']} | {r['rc']} | {r['wall_ms']} | {r['fst_kb']} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
