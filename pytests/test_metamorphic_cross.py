"""cross-sim law: the same flow or TB stream matches across simulators.

Proof level: self-checking simulation. No golden model. The first
available simulator is the oracle. GHDL, stock NVC, fork NVC and
Questa (``-t 1ps``) must agree on the decoded stream when present.
A mock of a sim-divergent stream is killed in test_metamorphic.py.
"""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import have, require_files
from tbf.metamorphic import run_cross_sim, run_law, run_tb_universe

REPO = repo_root()
FIFO_SRC = [
    str(REPO / "lib" / "common" / "rtl" / "async_fifo.vhd"),
    str(REPO / "lib" / "common" / "tb" / "tb_tbf_async_fifo.vhd"),
]
RLE_SRC = [
    str(REPO / "lib" / "eth" / "rtl" / "udp_cap_rle.vhd"),
    str(REPO / "lib" / "eth" / "tb" / "tb_tbf_rle_meta.vhd"),
]
FIFO_GEN = {
    "g_DEPTH": "16",
    "g_N": "8",
    "g_STALL": "0",
    "g_WR_PERIOD_PS": "8000",
    "g_RD_PERIOD_PS": "13000",
    "g_RD_PHASE_PS": "0",
}
RLE_GEN = {"g_STALL": "0", "g_FLUSH_MODE": "0", "g_STOP_BUSY": "0"}
CANDIDATES = ("ghdl", "nvc", "fork", "questa")


def _sims() -> list[str]:
    found = [name for name in CANDIDATES if have(name)]
    if len(found) < 2:
        pytest.skip(f"cross-sim needs two simulators; have {found}")
    return found


def _tb_cross(tmp_path: Path, tb: str, src: list[str], generics: dict[str, str], sims: list[str]):
    observations = []
    for index, sim in enumerate(sims):
        observations.append(
            run_tb_universe(
                name=f"U{index}",
                kind=f"sim-{sim}",
                tb=tb,
                sim=sim,
                workdir=tmp_path / f"U{index}",
                generics=generics,
                src=src,
                notes=[f"sim={sim}"],
            )
        )
    return run_law("cross-sim", baseline=observations[0], others=observations[1:], ckpt="off")


def test_async_fifo_cross_sim(tmp_path: Path) -> None:
    require_files(*(Path(item) for item in FIFO_SRC))
    sims = _sims()
    result = _tb_cross(tmp_path, "tb_tbf_async_fifo", FIFO_SRC, FIFO_GEN, sims)
    assert result.status == "PASS", (result.diffs, [u.status for u in result.universes])
    assert all(obs.status == "PASS" for obs in result.universes)
    assert len(result.universes) == len(sims)


def test_udp_cap_rle_cross_sim(tmp_path: Path) -> None:
    require_files(*(Path(item) for item in RLE_SRC))
    sims = _sims()
    result = _tb_cross(tmp_path, "tb_tbf_rle_meta", RLE_SRC, RLE_GEN, sims)
    assert result.status == "PASS", (result.diffs, [u.status for u in result.universes])
    assert all(obs.status == "PASS" for obs in result.universes)


def test_de10_eth_cross_sim(tmp_path: Path) -> None:
    proj = REPO / "projects" / "de10_eth" / "tbf"
    require_files(proj / "eth_flows.py", proj / "rig_eth.yaml")
    sims = _sims()
    sys.path.insert(0, str(proj))
    import eth_flows  # noqa: WPS433

    flows = eth_flows.make_flows()
    chosen = [flows["arp_reply"], flows["udp_echo"]]
    result = run_cross_sim(
        flows=chosen,
        yaml_path=proj / "rig_eth.yaml",
        tb="tb_de10_eth_rig",
        sims=sims,
        workdir=tmp_path,
        generics={"g_POLL_CYCLES": "2000"},
    )
    assert result.status == "PASS", (result.diffs, [u.status for u in result.universes])
    assert all(obs.status == "PASS" for obs in result.universes)


def test_de10_can_cross_sim(tmp_path: Path) -> None:
    proj = REPO / "projects" / "de10_can" / "tbf"
    require_files(proj / "can_flows.py", proj / "rig_can.yaml")
    sims = _sims()
    sys.path.insert(0, str(proj))
    import can_flows  # noqa: WPS433

    flows = can_flows.make_flows(10)
    result = run_cross_sim(
        flows=[flows["loopback_rearm"]],
        yaml_path=proj / "rig_can.yaml",
        tb="tb_de10_can_rig",
        sims=sims,
        workdir=tmp_path,
        generics={"g_DEBOUNCE": "10"},
    )
    assert result.status == "PASS", (result.diffs, [u.status for u in result.universes])
    assert all(obs.status == "PASS" for obs in result.universes)
