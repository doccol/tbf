"""de10_eth clock-skew: nominal vs ±200 ppm ETH_REFCLK and a 7001 ps phase.

Proof level: self-checking simulation. No golden model. clk50 stays 20 ns.
"""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import first_sim
from tbf.metamorphic import ETH_REFCLK_FAST_PS, ETH_REFCLK_SLOW_PS, PRIME_PHASE_PS, run_clock_skew
from tbf.riggen import generate

REPO = repo_root()
PROJ = REPO / "projects" / "de10_eth" / "tbf"
YAML = PROJ / "rig_eth.yaml"
sys.path.insert(0, str(PROJ))
import eth_flows  # noqa: E402


def _sim() -> str:
    sim = first_sim()
    if sim is None:
        pytest.skip("no simulator available")
    return sim


def test_eth_refclk_clock_skew_echo_passes(tmp_path: Path) -> None:
    sim = _sim()
    vhd = generate(YAML)
    assert "tbf_clk_gen(eth_refclk, 20000 ps)" in vhd
    assert "19996" in generate(YAML, clocks={"eth_refclk": {"period_ps": ETH_REFCLK_FAST_PS}})
    flows = eth_flows.make_flows()
    chosen = [flows["arp_reply"], flows["udp_echo"]]
    result = run_clock_skew(
        flows=chosen,
        yaml_path=YAML,
        tb="tb_de10_eth_rig",
        sim=sim,
        workdir=tmp_path,
        clock="eth_refclk",
        generics={"g_POLL_CYCLES": "2000"},
        ppm=200,
        phase_ps=PRIME_PHASE_PS,
        period_ps=20_000,
    )
    assert result.status == "PASS", (result.diffs, result.notes, [u.status for u in result.universes])
    kinds = [obs.kind for obs in result.universes]
    assert kinds[0] == "nominal"
    assert f"plus-200ppm" in kinds and f"minus-200ppm" in kinds
    assert f"phase-{PRIME_PHASE_PS}ps" in kinds
    assert all(obs.status == "PASS" for obs in result.universes)
