"""async_fifo metamorphic proofs: clock-skew, backpressure, generic-sweep.

Proof level: self-checking simulation. No golden model. Mutants are
source patches of lib/common/rtl/async_fifo.vhd: Gray encode (CDC) and
the write-full wrap-bit compare (pointer).
"""

from __future__ import annotations

from tbf_cosim.sims import repo_root
from pathlib import Path

import pytest

from _tbf_cli_util import first_sim, skip_unless_files
from tbf.metamorphic import data_stream, run_tb_universe, run_tb_variants

REPO = repo_root()
DUT = REPO / "lib" / "common" / "rtl" / "async_fifo.vhd"
TB = REPO / "lib" / "common" / "tb" / "tb_tbf_async_fifo.vhd"
SRCS = [str(DUT), str(TB)]
ENTITY = "tb_tbf_async_fifo"
pytestmark = skip_unless_files(DUT, TB)

_GRAY = "    return b xor shift_right(b, 1);"
_GRAY_MUT = "    return b;"
_OCC = "        if (r_Wr_Bin - w_Rd_Bin_Sync) > g_DEPTH then\n"
_OCC_MUT = "        if (r_Wr_Bin - w_Rd_Bin_Sync) >= g_DEPTH then\n"

BASE = {
    "g_DEPTH": "16",
    "g_N": "32",
    "g_STALL": "0",
    "g_WR_PERIOD_PS": "8000",
    "g_RD_PERIOD_PS": "13000",
    "g_RD_PHASE_PS": "0",
}


def _patch(tmp_path: Path, old: str, new: str, name: str) -> Path:
    text = DUT.read_text(encoding="utf-8")
    assert old in text, f"pattern for {name} not found"
    dest = tmp_path / f"async_fifo_{name}.vhd"
    dest.write_text(text.replace(old, new, 1), encoding="utf-8")
    return dest


def _src(dut: Path | None = None) -> list[str]:
    files = list(SRCS)
    if dut is not None:
        files[0] = str(dut)
    return files


def _sim() -> str:
    sim = first_sim()
    if sim is None:
        pytest.skip("no simulator available")
    return sim


def test_async_fifo_nominal_pass(tmp_path: Path) -> None:
    sim = _sim()
    obs = run_tb_universe(
        name="U0",
        kind="nominal",
        tb=ENTITY,
        sim=sim,
        workdir=tmp_path / "nom",
        generics=BASE,
        src=_src(),
    )
    assert obs.status == "PASS", (obs.status, obs.notes, obs.output[-2000:])
    stream = data_stream(obs.events)
    wr = [v for s, k, v in stream if s == "fifo" and k == "wr"]
    rd = [v for s, k, v in stream if s == "fifo" and k == "rd"]
    assert wr == [str(i) for i in range(32)]
    assert rd == wr


def test_async_fifo_clock_skew_passes(tmp_path: Path) -> None:
    sim = _sim()
    variants = [
        ("nominal", dict(BASE)),
        ("plus-200ppm", dict(BASE, g_WR_PERIOD_PS="7998", g_RD_PERIOD_PS="12997")),
        ("minus-200ppm", dict(BASE, g_WR_PERIOD_PS="8002", g_RD_PERIOD_PS="13003")),
        ("phase-7001ps", dict(BASE, g_RD_PHASE_PS="7001")),
    ]
    result = run_tb_variants(
        "clock-skew",
        tb=ENTITY,
        sim=sim,
        workdir=tmp_path,
        variants=variants,
        src=_src(),
    )
    assert result.status == "PASS", (result.diffs, result.notes, [u.status for u in result.universes])


def test_async_fifo_gray_mutant_is_killed(tmp_path: Path) -> None:
    """Encoding pointers as binary (not Gray) cannot pass the clock-skew campaign."""
    sim = _sim()
    dut = _patch(tmp_path, _GRAY, _GRAY_MUT, "gray")
    variants = [
        ("nominal", dict(BASE)),
        ("phase-7001ps", dict(BASE, g_RD_PHASE_PS="7001")),
        ("unrelated", dict(BASE, g_WR_PERIOD_PS="7998", g_RD_PERIOD_PS="13003", g_RD_PHASE_PS="7001")),
    ]
    result = run_tb_variants(
        "clock-skew",
        tb=ENTITY,
        sim=sim,
        workdir=tmp_path / "kill",
        variants=variants,
        src=_src(dut),
    )
    # This mutant deadlocks even on nominal unrelated clocks (watchdog), so
    # the law returns ERROR (no passing U0). It is still killed: no universe
    # passes, unlike the correct DUT which passes all four clock-skew cases.
    assert result.status != "PASS"
    assert all(obs.status != "PASS" for obs in result.universes), (
        result.status,
        [obs.status for obs in result.universes],
    )


def test_async_fifo_backpressure_passes(tmp_path: Path) -> None:
    sim = _sim()
    variants = [
        ("no-stall", dict(BASE, g_STALL="0")),
        ("stall-40", dict(BASE, g_STALL="40")),
    ]
    result = run_tb_variants(
        "backpressure",
        tb=ENTITY,
        sim=sim,
        workdir=tmp_path,
        variants=variants,
        src=_src(),
    )
    assert result.status == "PASS", (result.diffs, result.notes, [u.status for u in result.universes])


def test_async_fifo_generic_sweep_passes(tmp_path: Path) -> None:
    sim = _sim()
    variants = [
        ("small", dict(BASE, g_DEPTH="4", g_N="16")),
        ("large", dict(BASE, g_DEPTH="64", g_N="16")),
    ]
    result = run_tb_variants(
        "generic-sweep",
        tb=ENTITY,
        sim=sim,
        workdir=tmp_path,
        variants=variants,
        src=_src(),
    )
    assert result.status == "PASS", (result.diffs, result.notes, [u.status for u in result.universes])


def test_async_fifo_pointer_mutant_is_killed(tmp_path: Path) -> None:
    sim = _sim()
    dut = _patch(tmp_path, _OCC, _OCC_MUT, "ptr")
    # Large depth never reaches the broken occupancy check; depth 4 does.
    # Baseline is the large side so U0 still PASSes on the mutant.
    variants = [
        ("large", dict(BASE, g_DEPTH="64", g_N="16", g_STALL="0")),
        ("small", dict(BASE, g_DEPTH="4", g_N="16", g_STALL="0")),
    ]
    result = run_tb_variants(
        "generic-sweep",
        tb=ENTITY,
        sim=sim,
        workdir=tmp_path / "kill",
        variants=variants,
        src=_src(dut),
    )
    assert result.status == "FAIL", (
        "an occupancy off-by-one must break generic-sweep on non-overflowing traffic",
        result.status,
        result.diffs,
        [u.status for u in result.universes],
    )
    assert result.universes[0].status == "PASS"
    assert result.universes[1].status == "FAIL"
