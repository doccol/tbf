"""de10_eth_top as a system: pins + a PHY-side RMII endpoint.

Rig from projects/de10_eth/tbf/rig_eth.yaml (tbf riggen), flows from eth_flows.py,
run on a real simulator through tbf_flow. Proof level: self-checking simulation.
"""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import have
from tbf.riggen import generate, sources
from tbf_flow.codecs.protocols import arp_reply, arp_request, udp_echo_reply, udp_frame
from tbf_flow.runner import run_flows

REPO = repo_root()
PROJ = REPO / "projects" / "de10_eth" / "tbf"
YAML = PROJ / "rig_eth.yaml"
sys.path.insert(0, str(PROJ))
import eth_flows  # noqa: E402

GOOD = [
    "arp_reply",
    "udp_echo",
    "back_to_back",
    "bad_crc_dropped",
    "runt_dropped",
    "oversize_dropped",
    "wrong_mac_dropped",
    "wrong_ip_dropped",
    "icmp_no_reply",
]


def _run(sim, tmp_path, names, poll=2000):
    tmp_path.mkdir(parents=True, exist_ok=True)
    vhd = tmp_path / "tb_de10_eth_rig.vhd"
    vhd.write_text(generate(YAML), encoding="utf-8")
    flows = eth_flows.make_flows()
    return run_flows(
        [flows[n] for n in names],
        "tb_de10_eth_rig",
        sim,
        tmp_path / "run",
        generics={"g_POLL_CYCLES": str(poll)},
        profile=f"poll{poll}",
        src=sources(YAML) + [str(vhd)],
    )


def test_codec_frames_match_the_board_constants():
    req = arp_request()
    rep = arp_reply()
    assert len(req) == 60 and req[38:42] == bytes.fromhex("c0a80132")
    assert rep[0:6] == bytes.fromhex("020000000099")
    assert rep[6:12] == bytes.fromhex("020000000001")
    hello = b"HELLO DE10"
    assert udp_echo_reply(hello)[36:38] == (0x9C40).to_bytes(2, "big")
    assert udp_frame(hello)[36:38] == (5000).to_bytes(2, "big")


def test_rig_text_has_rmii_pll_and_models():
    text = generate(YAML)
    assert generate(YAML) == text
    assert 'tbf_ep_rmii_tx("phy_tx", eth_refclk, eth_rxd, eth_crsdv, tbf_ep_done_sig, 48);' in text
    assert 'tbf_ep_rmii_rx("phy_rx", eth_refclk, eth_txd, eth_txen, tbf_ep_done_sig);' in text
    assert "u_phy : entity work.lan8720_mdio_model" in text
    assert "u_dram : entity work.sdram_model" in text
    assert "G_CLK_PERIOD => 16 ns" in text
    assert "entity work.de10_eth_top generic map (g_POLL_CYCLES => g_POLL_CYCLES)" in text
    files = sources(YAML)
    assert any(f.endswith("de10_eth_pll.vhd") and "/tb/" in f.replace("\\", "/") for f in files)
    assert not any(f.endswith("rtl/de10_eth_pll.vhd") for f in files)
    assert files[-1].endswith("de10_eth_top.vhd")
    pkg = next(i for i, f in enumerate(files) if f.endswith("sdram_pkg.vhd"))
    model = next(i for i, f in enumerate(files) if f.endswith("sdram_model.vhd"))
    assert pkg < model


@pytest.mark.parametrize("sim", ["ghdl", "nvc", "fork"])
def test_flows_pass_on_the_real_top(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    res = _run(sim, tmp_path, GOOD)
    assert [r.status for r in res] == ["PASS"] * len(GOOD), [
        (r.name, r.status, r.fail_line, r.monitor) for r in res
    ]


def test_max_udp_echo(tmp_path):
    if not have("nvc"):
        pytest.skip("nvc not available")
    res = _run("nvc", tmp_path, ["udp_echo_max"])
    assert res[0].status == "PASS", (res[0].fail_line, res[0].monitor)


@pytest.mark.parametrize("poll", [500, 4000])
def test_poll_cycle_sweep(poll, tmp_path):
    if not have("nvc"):
        pytest.skip("nvc not available")
    res = _run("nvc", tmp_path, ["arp_reply", "udp_echo"], poll=poll)
    assert [r.status for r in res] == ["PASS"] * 2, [
        (r.name, r.status, r.fail_line) for r in res
    ]


def test_armed_monitor_trips_on_bad_crc(tmp_path):
    if not have("nvc"):
        pytest.skip("nvc not available")
    res = _run("nvc", tmp_path, ["bad_crc_armed"])
    bad = res[0]
    assert bad.status == "FAIL"
    assert bad.monitor == "reply_latency"
    assert bad.active_step == "ARP with a bad FCS"
