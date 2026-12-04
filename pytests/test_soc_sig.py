"""de10_eth signature lockstep: on-chip dbg_sig_misr vs the sim tap and zlib."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import have
from tbf.riggen import generate, sources
from tbf.sig import beat_time_ns, load_beats, parse_sig_lines, window_sigs
from tbf_flow.runner import _default_runner, run_flows

REPO = repo_root()
PROJ = REPO / "projects" / "de10_eth" / "tbf"
YAML = PROJ / "rig_eth.yaml"
sys.path.insert(0, str(PROJ))
import sig_flows  # noqa: E402


def _run(sim, tmp_path, names, generics, isolate=True):
    tmp_path.mkdir(parents=True, exist_ok=True)
    vhd = tmp_path / "tb_de10_eth_rig.vhd"
    vhd.write_text(generate(YAML), encoding="utf-8")
    flows = sig_flows.make_flows()
    texts: list[str] = []

    def runner(cmd):
        rc, out = _default_runner(cmd)
        texts.append(out)
        return rc, out

    res = run_flows(
        [flows[n] for n in names],
        sig_flows.TB,
        sim,
        tmp_path / "run",
        generics=generics,
        profile="sig",
        isolate=isolate,
        runner=runner,
        src=sources(YAML) + [str(vhd)],
    )
    return res, "\n".join(texts)


@pytest.mark.parametrize("sim", ["nvc"])
def test_sig_selfcheck_and_tap_on_nvc(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    names = ["sig_traffic", "sig_selfcheck"]
    res, output = _run(sim, tmp_path, names, {"g_POLL_CYCLES": "2000"})
    assert [r.status for r in res] == ["PASS"] * len(names), [
        (r.name, r.status, r.fail_line, r.monitor) for r in res
    ]
    log = tmp_path / "run" / "warm" / "tbf_sig_wb_sig.log"
    beats = load_beats(log)
    assert len(beats) == 194
    assert [b.j for b in beats] == list(range(194))
    ref = sig_flows.ref_beats("traffic")
    assert [b.data for b in beats] == ref + ref
    lines = parse_sig_lines(output, "wb_sig")
    expect = window_sigs([b.data for b in beats], 16)
    assert [(ln.sig, ln.beat0, ln.t_ns) for ln in lines] == [
        (sig, 16 * k, beats[16 * k].t_ns) for k, sig in enumerate(expect)
    ]


@pytest.mark.parametrize("sim", ["nvc"])
def test_sig_stop_trips_at_beat_on_nvc(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    res, _output = _run(
        sim,
        tmp_path,
        ["sig_traffic"],
        {"g_POLL_CYCLES": "2000", "g_SIG_STOP": "37"},
        isolate=False,
    )
    assert len(res) == 1
    rec = res[0]
    assert rec.status == "FAIL"
    needle = "mon wb_sig sig: lockstep divergence at beat 37 (window 2)"
    assert rec.monitor == "wb_sig" or (rec.fail_line and needle in rec.fail_line)
    beats = load_beats(tmp_path / "run" / "warm" / "tbf_sig_wb_sig.log")
    t_ns = beat_time_ns(beats, 37)
    assert t_ns is not None
    assert rec.fail_ns == int(t_ns)
