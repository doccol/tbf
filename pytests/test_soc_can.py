"""de10_can_top as a system: pins + a second CAN controller on the wire.

Rig from projects/de10_can/tbf/rig_can.yaml (tbf riggen), flows from can_flows.py,
run on a real simulator through tbf_flow. Proof level: self-checking simulation.
"""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import have
from tbf.riggen import generate, sources
from tbf_flow.runner import run_flows

REPO = repo_root()
PROJ = REPO / "projects" / "de10_can" / "tbf"
YAML = PROJ / "rig_can.yaml"
sys.path.insert(0, str(PROJ))
import can_flows  # noqa: E402

GOOD = ["loopback", "glitch_ignored", "echo", "no_peer_error_passive"]


def _run(sim, tmp_path, deb, names, dut_deb=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    vhd = tmp_path / "tb_de10_can_rig.vhd"
    vhd.write_text(generate(YAML), encoding="utf-8")
    flows = can_flows.make_flows(deb)
    return run_flows(
        [flows[n] for n in names],
        "tb_de10_can_rig",
        sim,
        tmp_path / "run",
        generics={"g_DEBOUNCE": str(dut_deb if dut_deb is not None else deb)},
        profile=f"deb{deb}",
        src=sources(YAML) + [str(vhd)],
    )


def test_hex_words_match_the_board_values():
    assert can_flows.hex_words(0x100) == (0xC0C0, 0xC0F9, 0xC0C0)
    assert can_flows.hex_words(0x050) == (0x92C0, 0xC0C0, 0xC0C0)


def test_rig_text_has_instance_assigns_and_expression_window():
    text = generate(YAML)
    assert generate(YAML) == text
    assert "u_peer : entity work.can_ctrl" in text
    assert "i_Addr => pw_m2s.addr(7 downto 0)" in text
    assert "can_bus <= can_tx and peer_tx;" in text
    assert 'tbf_mon_window("send_latency", clk, key1_press, tx_ok, 1, g_DEBOUNCE + 20000);' in text
    files = sources(YAML)
    assert files[-1].endswith("de10_can_top.vhd")
    assert files.count(str(REPO / "lib/can/rtl/can_ctrl.vhd")) == 1


@pytest.mark.parametrize("sim", ["ghdl", "nvc", "fork"])
def test_flows_pass_on_the_real_top(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    res = _run(sim, tmp_path, 10, GOOD)
    assert [r.status for r in res] == ["PASS"] * len(GOOD), [(r.name, r.status, r.fail_line) for r in res]


@pytest.mark.parametrize("deb", [4, 100, 1000])
def test_debounce_profile_sweep(deb, tmp_path):
    if not have("nvc"):
        pytest.skip("nvc not available")
    res = _run("nvc", tmp_path, deb, ["loopback", "glitch_ignored", "echo"])
    assert [r.status for r in res] == ["PASS"] * 3, [(r.name, r.status, r.fail_line) for r in res]


def test_armed_monitor_trips_on_missing_peer(tmp_path):
    if not have("nvc"):
        pytest.skip("nvc not available")
    res = _run("nvc", tmp_path, 10, ["no_peer_armed"])
    bad = res[0]
    assert bad.status == "FAIL"
    assert bad.monitor == "no_err_passive"
    assert 1_000_000 < bad.fail_ns < 5_000_000
    assert bad.active_step == "unacked frame"


def test_mutated_debounce_is_caught(tmp_path):
    if not have("nvc"):
        pytest.skip("nvc not available")
    # Flows built for 100 clocks against a top that debounces 2 clocks: a 50 clock
    # glitch is accepted as a press, so the glitch flow must fail.
    short = _run("nvc", tmp_path / "short", 100, ["glitch_ignored"], dut_deb=2)[0]
    assert short.status == "FAIL" and "expect_stable" in short.fail_line
    # A top that debounces 1000 clocks never sees a 120 clock press.
    long = _run("nvc", tmp_path / "long", 100, ["loopback"], dut_deb=1000)[0]
    assert long.status == "FAIL" and long.monitor == "send_latency"
