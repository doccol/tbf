"""de10_can dirty-reset law: cold loopback vs. post-history warm reset.

Proof level: self-checking simulation. No golden model. The cold loopback
stream is the oracle. A sticky TEC/REC mutant in can_bsp is killed because
error-passive survives KEY0 reset and the probe disagrees with the cold run.
"""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import first_sim
from tbf.metamorphic import data_stream, run_dirty_reset
from tbf.riggen import generate, sources


def _sim() -> str:
    sim = first_sim()
    if sim is None:
        pytest.skip("no simulator available")
    return sim

REPO = repo_root()
PROJ = REPO / "projects" / "de10_can" / "tbf"
YAML = PROJ / "rig_can.yaml"
BSP = REPO / "lib" / "can" / "rtl" / "can_bsp.vhd"
sys.path.insert(0, str(PROJ))
import can_flows  # noqa: E402

# Unique to the i_Rst branch (the bus-off recovery path has no r_Pend_Ack_Exc).
_TEC_CLEAR = (
    "        r_Pend_Ack_Exc <= '0';\n"
    "        r_TEC        <= (others => '0');\n"
    "        r_REC        <= (others => '0');\n"
    "        r_Bus_Off    <= '0';\n"
)
_TEC_STICKY = (
    "        r_Pend_Ack_Exc <= '0';\n"
    "        r_Bus_Off    <= '0';\n"
)


def _swap_src(files: list[str], replacements: dict[str, Path]) -> list[str]:
    out: list[str] = []
    for item in files:
        name = Path(item).name
        out.append(str(replacements[name]) if name in replacements else item)
    return out


def _prepare(tmp_path: Path, bsp: Path | None = None) -> tuple[str, list[str], dict]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    vhd = tmp_path / "tb_de10_can_rig.vhd"
    vhd.write_text(generate(YAML), encoding="utf-8")
    files = sources(YAML) + [str(vhd)]
    if bsp is not None:
        files = _swap_src(files, {BSP.name: bsp})
    flows = can_flows.make_flows(10)
    return "tb_de10_can_rig", files, flows


def _sticky_bsp(tmp_path: Path) -> Path:
    text = BSP.read_text(encoding="utf-8")
    assert _TEC_CLEAR in text, "can_bsp reset clear of TEC/REC not found"
    mutated = text.replace(_TEC_CLEAR, _TEC_STICKY, 1)
    assert mutated != text
    assert mutated.count("r_TEC        <= (others => '0');") == text.count("r_TEC        <= (others => '0');") - 1
    dest = tmp_path / "can_bsp_sticky.vhd"
    dest.write_text(mutated, encoding="utf-8")
    return dest


@pytest.mark.parametrize("history", ["glitch_ignored", "no_peer_error_passive"])
def test_de10_can_dirty_reset_passes(history: str, tmp_path: Path) -> None:
    sim = _sim()
    tb, src, flows = _prepare(tmp_path)
    result = run_dirty_reset(
        probe_flows=[flows["loopback_rearm"]],
        history_flows=[flows[history]],
        tb=tb,
        sim=sim,
        workdir=tmp_path / "run",
        generics={"g_DEBOUNCE": "10"},
        src=src,
        probe_names=["loopback_rearm"],
    )
    assert result.status == "PASS", (result.diffs, result.notes, result.to_dict()["universes"])
    assert result.universes[0].status == "PASS"
    assert result.universes[1].status == "PASS"
    assert data_stream(result.universes[0].events) == data_stream(result.universes[1].events)


def test_de10_can_sticky_reset_leak_is_killed(tmp_path: Path) -> None:
    """Fail-before: leaving TEC/REC set across reset must break dirty-reset."""
    sim = _sim()
    mutant = _sticky_bsp(tmp_path)
    tb, src, flows = _prepare(tmp_path / "work", bsp=mutant)
    result = run_dirty_reset(
        probe_flows=[flows["loopback_rearm"]],
        history_flows=[flows["no_peer_error_passive"]],
        tb=tb,
        sim=sim,
        workdir=tmp_path / "work" / "run",
        generics={"g_DEBOUNCE": "10"},
        src=src,
        probe_names=["loopback_rearm"],
    )
    assert result.status == "FAIL", (
        "sticky TEC/REC should be killed by dirty-reset",
        result.status,
        result.diffs,
        result.notes,
        result.to_dict()["universes"],
    )
    assert result.diffs
    assert result.universes[0].status == "PASS", "the mutant must still pass a cold loopback"
    assert result.universes[1].status != "ERROR"
