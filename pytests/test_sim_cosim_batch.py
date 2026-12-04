"""Batch stimulus / batch check co-sim. One stim RPC and one check RPC."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from tbf_cosim.batch import compare
from tbf_cosim.registry import load_handlers

LIB = Path(__file__).resolve().parents[1]
EX = LIB / "examples"
HANDLER = EX / "py_fir_batch.py"


def _fifo_sim_ok() -> bool:
    if os.name == "nt":
        return True
    return hasattr(os, "mkfifo")


def _sources() -> list[str]:
    tb = EX / "tb_tbf_py_fir_batch.vhd"
    dut = EX / "dut" / "fir_sync.vhd"
    if not tb.is_file():
        pytest.skip(f"{tb.name} is not in the tree yet")
    return [str(dut), str(tb)]


def _data_ops(result) -> dict:
    ops = dict(result.server_stats.op_counts)
    return {k: v for k, v in ops.items() if k not in ("HELLO", "BYE", "PING")}


@pytest.mark.parametrize("mode", ["file", "fifo"])
def test_sim_fir_batch_pass(tbf, mode):
    if mode == "fifo" and not _fifo_sim_ok():
        pytest.skip("fifo transport is not available")
    load_handlers(str(HANDLER), tbf.registry)
    t0 = time.monotonic()
    result = tbf.run(
        "tb_tbf_py_fir_batch",
        _sources(),
        expect="pass",
        mode=mode,
        timeout=180,
    )
    dt = time.monotonic() - t0
    print(f"batch pass {tbf.sim.name} {mode} {dt:.3f} s n=4096 calls={result.server_stats.calls}")
    assert result.passed
    ops = _data_ops(result)
    assert ops.get("BATCH_STIM") == 1
    assert ops.get("BATCH_CHECK") == 1
    assert sum(ops.values()) == 2


@pytest.mark.parametrize("mode", ["file", "fifo"])
def test_sim_fir_batch_fail(tbf, mode):
    if mode == "fifo" and not _fifo_sim_ok():
        pytest.skip("fifo transport is not available")
    load_handlers(str(HANDLER), tbf.registry)
    t0 = time.monotonic()
    result = tbf.run(
        "tb_tbf_py_fir_batch",
        _sources(),
        generics={"g_FAIL": 1},
        expect="fail",
        mode=mode,
        timeout=180,
    )
    dt = time.monotonic() - t0
    print(f"batch fail {tbf.sim.name} {mode} {dt:.3f} s n=4096")
    blob = result.report()
    assert "first=0" in blob
    ops = _data_ops(result)
    assert ops.get("BATCH_STIM") == 1
    assert ops.get("BATCH_CHECK") == 1
    assert sum(ops.values()) == 2


def test_compare_exact_and_tolerance():
    good = compare([1, 2, 3], [1, 2, 3])
    assert good["ok"] is True
    assert good["n"] == 3
    assert good["mismatches"] == 0
    assert good["first_index"] is None
    bad = compare([1, 2, 3], [1, 9, 3])
    assert bad["ok"] is False
    assert bad["mismatches"] == 1
    assert bad["first_index"] == 1
    assert bad["expected_at_first"] == 2
    assert bad["actual_at_first"] == 9
    near = compare([1.0, 2.0], [1.05, 2.0], tol=0.1)
    assert near["ok"] is True
    short = compare([1, 2, 3], [1, 2])
    assert short["ok"] is False
    assert short["first_index"] == 2
    assert short["mismatches"] == 1
