"""Finish-rule counts: one failure for case 5, one warning for case 0."""

from __future__ import annotations

import pytest

from _tbf_cli_util import have, run_summary, sim_params


@pytest.mark.parametrize("sim", sim_params())
def test_case5_one_failure(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    data = run_summary(sim, "tb_tbf_finish_rules", tmp_path, ["g_CASE=5"])
    assert data["_returncode"] != 0
    assert data["totals"]["failures"] == 1
    assert len(data["failures"]) == 1


@pytest.mark.parametrize("sim", sim_params())
def test_case0_one_warning(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    data = run_summary(sim, "tb_tbf_finish_rules", tmp_path, ["g_CASE=0"])
    assert data["_returncode"] == 0
    assert data["warnings"] == 1
