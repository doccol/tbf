"""Regressions from the review of main cb2922b: isolated-rerun post-checks, HTML row classes, HOME default."""

from __future__ import annotations

import os
from pathlib import Path

from tbf_flow import runner as flow_runner
from tbf_flow.flow import flow
from tbf_flow.report import to_html
from tbf_flow.runner import FlowResult, run_flows

ROOT = Path(__file__).resolve().parents[1]


def _script_names(cmd: list[str]) -> list[str]:
    import re

    script = next(a.split("=", 1)[1] for a in cmd if a.startswith("g_SCRIPT="))
    return re.findall(r"^flow (\S+)", Path(script).read_text(encoding="utf-8"), flags=re.M)


def test_isolated_rerun_keeps_real_failure_over_post_check(tmp_path):
    @flow(name="mon_trip")
    def mon_trip(rig):
        with rig.step("a"):
            rig.run(1)
        rig.check_delta("uart.tx", "uart.rx", 10, 100, "turnaround")

    mon_line = "TBF FAIL tb_tbf_rig.mon_trip @ 77 ns  seed=1 test_seed=1  mon=trip_mon: forbidden"

    def stub(cmd: list[str]) -> tuple[int, str]:
        assert _script_names(cmd) == ["mon_trip"]
        # the monitor trips before the flow produces its events: FAIL, no events
        return 1, "TBF STEP 1 a t_ns=0\n" + mon_line + "\n"

    res = run_flows([mon_trip], "tb_tbf_rig", "nvc", tmp_path, runner=stub)[0]
    assert res.status == "FAIL"
    assert res.fail_ns == 77
    assert res.monitor == "trip_mon"
    assert res.fail_line is not None and "forbidden" in res.fail_line
    assert "post" not in res.fail_line


def test_html_rows_carry_status_class():
    recs = [
        FlowResult(name="p", status="PASS"),
        FlowResult(name="f", status="FAIL"),
        FlowResult(name="l", status="LEAK"),
    ]
    page = to_html(recs)
    assert '<tr class="FAIL">' in page
    assert '<tr class="LEAK">' in page
    assert '<tr class="PASS">' in page
    assert page.count('<tr class="FAIL">') == 1


def test_env_home_default_is_not_hardcoded(monkeypatch):
    monkeypatch.delenv("HOME", raising=False)
    monkeypatch.setattr(os.path, "expanduser", lambda p: "/somewhere/else")
    monkeypatch.setattr(flow_runner, "_is_windows", lambda: False, raising=False)
    assert flow_runner._env()["HOME"] == "/somewhere/else"
    monkeypatch.setattr(flow_runner, "_is_windows", lambda: True, raising=False)
    assert "HOME" not in flow_runner._env()
    monkeypatch.setenv("HOME", "/keep/me")
    assert flow_runner._env()["HOME"] == "/keep/me"


def test_no_hardcoded_home_box_in_flow_and_tests():
    # a "/home/box" HOME may only be a guarded fallback, never an unconditional assignment
    here = Path(__file__).resolve()
    offenders = []
    for base in (ROOT / "py" / "tbf_flow", ROOT / "pytests"):
        for path in base.rglob("*.py"):
            if path.resolve() == here:
                continue
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if "HOME" in line and '"/home/box"' in line and "sim_home" not in line:
                    offenders.append(f"{path.name}:{n}: {line.strip()}")
    assert offenders == [], offenders
