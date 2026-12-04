"""udp_cap_rle backpressure: pause, mid-run flush, and stop-arm conservation.

Proof level: self-checking simulation. No golden model. The decoded
sample stream (rle.out) from a stop-closed run is the oracle. Mid-run
flush plus a final flush, valid stalls, and a one-cycle STOP while the
write port is blocked must match that stream on a correct encoder.
"""

from __future__ import annotations

from tbf_cosim.sims import repo_root
from pathlib import Path

import pytest

from _tbf_cli_util import first_sim, skip_unless_files
from tbf.metamorphic import run_tb_variants

REPO = repo_root()
DUT = REPO / "lib" / "eth" / "rtl" / "udp_cap_rle.vhd"
TB = REPO / "lib" / "eth" / "tb" / "tb_tbf_rle_meta.vhd"
ENTITY = "tb_tbf_rle_meta"
pytestmark = skip_unless_files(DUT, TB)

_FLUSH = "          if (v_Stop = '1') or ((i_Flush = '1') and (i_Valid = '0')) then\n"
_FLUSH_MUT = "          if (v_Stop = '1') then\n"
_ARM = (
    "        if v_Open = '0' then\n"
    "          v_Stop_Arm := '0';\n"
    "        elsif v_Stop = '1' then\n"
    "          v_Stop_Arm := '1';\n"
    "        end if;\n"
)
_ARM_MUT = (
    "        if v_Open = '0' then\n"
    "          v_Stop_Arm := '0';\n"
    "        end if;\n"
)

STOP = {"g_STALL": "0", "g_FLUSH_MODE": "0", "g_STOP_BUSY": "0"}
FLUSH = {"g_STALL": "0", "g_FLUSH_MODE": "1", "g_STOP_BUSY": "0"}
STALL_FLUSH = {"g_STALL": "40", "g_FLUSH_MODE": "1", "g_STOP_BUSY": "0"}
BUSY_STOP = {"g_STALL": "0", "g_FLUSH_MODE": "0", "g_STOP_BUSY": "1"}


def _sim() -> str:
    sim = first_sim()
    if sim is None:
        pytest.skip("no simulator available")
    return sim


def _src(dut: Path | None = None) -> list[str]:
    return [str(dut or DUT), str(TB)]


def _patch(tmp_path: Path, old: str, new: str, name: str) -> Path:
    text = DUT.read_text(encoding="utf-8")
    assert old in text, f"pattern for {name} not found"
    dest = tmp_path / f"udp_cap_rle_{name}.vhd"
    dest.write_text(text.replace(old, new, 1), encoding="utf-8")
    return dest


def test_udp_cap_rle_backpressure_conserves(tmp_path: Path) -> None:
    sim = _sim()
    result = run_tb_variants(
        "backpressure",
        tb=ENTITY,
        sim=sim,
        workdir=tmp_path,
        variants=[
            ("stop", STOP),
            ("flush", FLUSH),
            ("stall-flush", STALL_FLUSH),
            ("busy-stop", BUSY_STOP),
        ],
        src=_src(),
    )
    assert result.status == "PASS", (result.diffs, result.notes, [u.status for u in result.universes])
    assert all(obs.status == "PASS" for obs in result.universes)


def test_udp_cap_rle_flush_mutant_is_killed(tmp_path: Path) -> None:
    sim = _sim()
    dut = _patch(tmp_path, _FLUSH, _FLUSH_MUT, "flush")
    result = run_tb_variants(
        "backpressure",
        tb=ENTITY,
        sim=sim,
        workdir=tmp_path / "kill",
        variants=[("stop", STOP), ("flush", FLUSH)],
        src=_src(dut),
    )
    assert result.status == "FAIL", (result.status, result.diffs, [u.status for u in result.universes])
    assert result.universes[0].status == "PASS"
    assert result.universes[1].status == "FAIL"


def test_udp_cap_rle_stop_arm_mutant_is_killed(tmp_path: Path) -> None:
    sim = _sim()
    dut = _patch(tmp_path, _ARM, _ARM_MUT, "stop_arm")
    result = run_tb_variants(
        "backpressure",
        tb=ENTITY,
        sim=sim,
        workdir=tmp_path / "kill",
        variants=[("stop", STOP), ("busy-stop", BUSY_STOP)],
        src=_src(dut),
    )
    assert result.status == "FAIL", (result.status, result.diffs, [u.status for u in result.universes])
    assert result.universes[0].status == "PASS"
    assert result.universes[1].status == "FAIL"
