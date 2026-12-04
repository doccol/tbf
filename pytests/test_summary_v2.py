"""tbf_summary.json schema v2 from tb_tbf_trace (g_FAIL=1)."""

from __future__ import annotations

import json

import pytest

from _tbf_cli_util import have, run_summary, sim_params


@pytest.mark.parametrize("sim", sim_params())
def test_summary_v2(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    data = run_summary(sim, "tb_tbf_trace", tmp_path, ["g_FAIL=1"])
    assert data["_returncode"] != 0, data["_output"]
    assert data["schema_version"] == 2
    events = data["recent_events"]
    assert len(events) == 32
    assert "FAIL" in events[-1]["msg"]
    times = [ev["t_ns"] for ev in events]
    assert times == sorted(times)
    assert data["trace_total"] >= 41
    for key in ("suite", "seed", "tests", "failures", "totals", "first_fail_ns"):
        assert key in data
