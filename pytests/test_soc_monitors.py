"""Hardware monitor twins: mon_flows.py on de10_eth_top (self-checking sim)."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import have
from tbf.riggen import generate, sources
from tbf_flow.runner import run_flows

REPO = repo_root()
PROJ = REPO / "projects" / "de10_eth" / "tbf"
YAML = PROJ / "rig_eth.yaml"
sys.path.insert(0, str(PROJ))
import mon_flows  # noqa: E402


def _run(sim, tmp_path, names, poll=2000):
    tmp_path.mkdir(parents=True, exist_ok=True)
    vhd = tmp_path / "tb_de10_eth_rig.vhd"
    vhd.write_text(generate(YAML), encoding="utf-8")
    flows = mon_flows.make_flows()
    return run_flows(
        [flows[n] for n in names],
        "tb_de10_eth_rig",
        sim,
        tmp_path / "run",
        generics={"g_POLL_CYCLES": str(poll)},
        profile=f"poll{poll}",
        src=sources(YAML) + [str(vhd)],
    )


@pytest.mark.parametrize("sim", ["nvc"])
def test_monitor_suite_on_nvc(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    names = ["chk_ids", "chk_clean_echo", "chk_tight_window"]
    res = _run(sim, tmp_path, names)
    assert [r.status for r in res] == ["PASS"] * len(names), [
        (r.name, r.status, r.fail_line, r.monitor) for r in res
    ]
