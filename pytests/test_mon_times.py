"""tbf_mon_pkg: each planted violation trips the named monitor at the exact time."""

from __future__ import annotations

import pytest

from _tbf_cli_util import have, run_summary, sim_params

# g_FAIL -> (monitor name, kind, exact trip time in ns)
CASES = {
    1: ("forbid_bad", "forbid", 1015),
    2: ("win_cyc", "window", 335),
    3: ("win_cyc", "window", 305),
    4: ("cyc_time", "cycle_time", 340),
    5: ("cyc_time", "cycle_time", 400),
    6: ("stable_bus", "stable", 280),
    7: ("pulse_pw", "pulse_width", 315),
    8: ("pulse_pw", "pulse_width", 340),
    9: ("win_time", "window", 420),
    10: ("win_time", "window", 360),
    11: ("wb_bus", "x", 135),
    12: ("wb_bus", "handshake", 135),
    13: ("wb_bus", "handshake", 145),
    14: ("wb_bus", "timeout", 165),
    15: ("axil_bus", "x", 95),
    16: ("axil_bus", "handshake", 105),
    17: ("axil_bus", "handshake", 105),
    18: ("axil_bus", "timeout", 125),
    19: ("axis_bus", "x", 95),
    20: ("axis_bus", "handshake", 105),
    21: ("axis_bus", "handshake", 105),
    22: ("axis_bus", "handshake", 105),
    23: ("axis_bus", "timeout", 125),
}


@pytest.mark.parametrize("sim", sim_params())
@pytest.mark.parametrize("g_fail", sorted(CASES))
def test_monitor_trips_at_exact_time(sim, g_fail, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    name, kind, t_ns = CASES[g_fail]
    data = run_summary(sim, "tb_tbf_mon", tmp_path, [f"g_FAIL={g_fail}"])
    assert data["_returncode"] != 0, data["_output"]
    assert data["first_fail_ns"] == t_ns
    fail = data["failures"][0]
    text = fail["actual"] + fail["msg"]
    assert f"mon {name} {kind}:" in text
    assert f"tripped at {t_ns} ns" in text


@pytest.mark.parametrize("sim", sim_params())
def test_monitors_pass_run(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    data = run_summary(sim, "tb_tbf_mon", tmp_path)
    assert data["_returncode"] == 0, data["_output"]
    assert data["totals"]["failures"] == 0
