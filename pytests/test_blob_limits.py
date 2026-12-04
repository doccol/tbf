"""Blob load over 64 KiB and length tracking past id 1024."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_summary, sim_home
from tbf_cosim.sims import probe_tbf_abi

_FORK_RAW = (os.environ.get("TBF_FORK_NVC") or os.environ.get("TBF_FORK_ABI_NVC") or "").strip()
_FORK = Path(_FORK_RAW) if _FORK_RAW else Path()
_BIG = 70 * 1024


def _write_big(path: Path) -> None:
    # 70 KiB, not a repeating 256-byte pattern only: any bytes will do.
    path.write_bytes(bytes((i * 3) & 0xFF for i in range(_BIG)))


def _run(sim: str, tmp_path: Path, *, extra: list[str] | None = None) -> dict:
    big = tmp_path / "big.bin"
    _write_big(big)
    path = big.resolve().as_posix()
    return run_summary(
        sim,
        "tb_tbf_blob_limits",
        tmp_path / sim,
        generics=[f"g_FILE={path}", f"g_EXPECT={_BIG}"],
        extra=list(extra or []),
    )


@pytest.mark.parametrize("sim", ["ghdl", "nvc"])
def test_blob_load_over_64kib(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} is not available")
    data = _run(sim, tmp_path)
    assert data["_returncode"] == 0, data["_output"]
    assert (data.get("totals") or {}).get("failures", 1) == 0


def test_blob_len_past_1024_on_fork(tmp_path):
    """F1 shm cannot recover length from a 1-byte probe; the length table must track id 1025."""
    if not _FORK.is_file() or not os.access(_FORK, os.X_OK) or not probe_tbf_abi(str(_FORK)):
        pytest.skip("fork NVC with --tbf-abi is not available")
    os.environ["TBF_FORK_NVC"] = str(_FORK)
    if not os.environ.get("HOME"):
        os.environ["HOME"] = sim_home()
    data = _run("fork", tmp_path, extra=["--accel", "on"])
    assert data["_returncode"] == 0, data["_output"]
    assert (data.get("totals") or {}).get("failures", 1) == 0


@pytest.mark.parametrize("sim", ["ghdl", "nvc"])
def test_blob_arena_grows_past_1024_live(sim, tmp_path):
    """Regression: the arena stopped at 1024 live blobs (tbf_blob_put: HAL status -6)."""
    if not have(sim):
        pytest.skip(f"{sim} is not available")
    data = run_summary(sim, "tb_tbf_blob_many", tmp_path / sim, generics=[])
    assert data["_returncode"] == 0, data["_output"]
    totals = data.get("totals") or {}
    assert totals.get("failures", 1) == 0
    assert totals.get("tests") == 2


def test_blob_free_on_fork_f1(tmp_path):
    """Regression: F1 shm has no free, so a freed blob still answered the
    length probe (``freed len: expected 0, got 1``) and the old bytes."""
    if not _FORK.is_file() or not os.access(_FORK, os.X_OK) or not probe_tbf_abi(str(_FORK)):
        pytest.skip("fork NVC with --tbf-abi is not available")
    os.environ["TBF_FORK_NVC"] = str(_FORK)
    if not os.environ.get("HOME"):
        os.environ["HOME"] = sim_home()
    data = run_summary("fork", "tb_tbf_blob_many", tmp_path / "fork", generics=[], extra=["--accel", "on"])
    assert data["_returncode"] == 0, data["_output"]
    totals = data.get("totals") or {}
    assert totals.get("failures", 1) == 0
    assert totals.get("tests") == 2
