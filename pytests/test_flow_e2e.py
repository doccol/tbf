"""tbf_flow end to end: DSL -> script -> real rig on a simulator -> parsed results."""

from __future__ import annotations

import pytest

from _tbf_cli_util import have
from tbf_flow.flow import flow
from tbf_flow.runner import run_flows
from tbf_flow import report


def _mk(name: str, n: int, guard: bool = False):
    @flow(name=name)
    def fn(rig):
        if not guard:
            rig.mon.disarm("guard")
        with rig.step(f"work{n}"):
            rig.ep("dev").cmd("work", n)
            rig.wait("dev", 200)
        rig.expect_sequence(["rig.step", "dev.done"], within_ns=2000)

    return fn


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_warm_rig_all_pass_events_belong_to_their_flow(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    flows = [_mk("a", 1), _mk("b", 3), _mk("c", 2)]
    res = run_flows(flows, "tb_tbf_rig", sim, tmp_path)
    assert [r.status for r in res] == ["PASS"] * 3, [(r.name, r.status, r.fail_line) for r in res]
    for r, n in zip(res, (1, 3, 2)):
        kinds = [(e.src, e.kind, e.val) for e in r.events]
        assert kinds == [("rig", "step", "1"), ("dev", "done", str(n))], (r.name, kinds)
        assert [s.name for s in r.steps] == [f"work{n}"]


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_guard_trip_names_monitor_and_ns(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")

    @flow(name="late")
    def late(rig):
        with rig.step("slow work"):
            rig.ep("dev").cmd("work", 9)

    res = run_flows([_mk("ok", 1), late], "tb_tbf_rig", sim, tmp_path, isolate=False)
    assert res[0].status == "PASS"
    bad = res[1]
    assert bad.status == "FAIL"
    assert bad.monitor == "guard"
    assert bad.fail_ns is not None and bad.fail_ns > 0
    assert bad.active_step == "slow work"
    txt = report.to_llm(res)
    assert "guard" in txt and str(bad.fail_ns) in txt
    html = report.to_html(res)
    assert "late" in html and "FAIL" in html
    assert "FAIL" in report.to_mermaid(bad)


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_state_leak_is_found_by_isolated_rerun(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    flows = [_mk("plant", 7), _mk("after", 2)]
    res = run_flows(flows, "tbf_rig_dummy" if False else "tb_tbf_rig", sim, tmp_path, generics={"g_LEAK": "1"})
    by = {r.name: r for r in res}
    assert by["plant"].status == "PASS"
    assert by["after"].status == "LEAK", [(r.name, r.status, r.fail_line) for r in res]
    assert "isolated" in report.to_llm(res).lower() or "leak" in report.to_llm(res).lower()
