"""tbf_mon_window_pipe and tbf_mon_quiet_window: pass and planted trip times."""

from __future__ import annotations

import pytest

from _tbf_cli_util import have, run_summary, sim_params

# g_FAIL -> (monitor name, kind, trip time in ns)
# 1: trigger at 300 ns, t_max 100 ns -> late trip at 400 ns
# 2: quiet trigger at 400 ns, change at 420 ns
CASES = {
    1: ("pipe8", "window_pipe", 400),
    2: ("quiet", "quiet_window", 420),
}


@pytest.mark.parametrize("sim", sim_params())
@pytest.mark.parametrize("g_fail", sorted(CASES))
def test_pipe_trips_at_expected_time(sim, g_fail, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    name, kind, t_ns = CASES[g_fail]
    data = run_summary(sim, "tb_tbf_mon_pipe", tmp_path, [f"g_FAIL={g_fail}"])
    assert data["_returncode"] != 0, data["_output"]
    assert data["first_fail_ns"] == t_ns
    fail = data["failures"][0]
    text = fail["actual"] + fail["msg"]
    assert f"mon {name} {kind}:" in text
    assert f"tripped at {t_ns} ns" in text


@pytest.mark.parametrize("sim", sim_params())
def test_pipe_pass_run(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    data = run_summary(sim, "tb_tbf_mon_pipe", tmp_path)
    assert data["_returncode"] == 0, data["_output"]
    assert data["totals"]["failures"] == 0


@pytest.mark.parametrize("sim", sim_params())
def test_l2_pass_run(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    data = run_summary(sim, "tb_tbf_l2", tmp_path)
    assert data["_returncode"] == 0, data["_output"]
    assert data["totals"]["failures"] == 0
