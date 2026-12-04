"""Coverage array in tbf_summary.json from tb_tbf_cov."""

from __future__ import annotations

import pytest

from _tbf_cli_util import have, run_summary, sim_params


def _by_name(data: dict) -> dict:
    rows = data["coverage"]
    assert isinstance(rows, list) and rows
    return {row["name"]: row for row in rows}


@pytest.mark.parametrize("sim", sim_params())
def test_cov_json_pass(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    data = run_summary(sim, "tb_tbf_cov", tmp_path)
    assert data["_returncode"] == 0, data["_output"]
    cov = _by_name(data)
    assert cov["opcode"]["kind"] == "point"
    assert cov["opcode"]["bins"] == 8
    assert cov["opcode"]["hit"] == 8
    assert cov["opcode"]["pct"] == 100.0
    assert cov["opcode"]["goal"] == 100
    assert cov["length"]["kind"] == "point"
    assert cov["length"]["bins"] == 3
    assert cov["opcode_x_length"]["kind"] == "cross"
    assert cov["opcode_x_length"]["bins"] == 23
    assert cov["opcode_x_length"]["hit"] == 23
    assert cov["opcode_x_length"]["pct"] == 100.0
    assert cov["opcode_x_length"]["goal"] == 100


@pytest.mark.parametrize("sim", sim_params())
def test_cov_json_fail(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} not available")
    data = run_summary(sim, "tb_tbf_cov", tmp_path, ["g_FAIL=1"])
    assert data["_returncode"] != 0, data["_output"]
    assert data["totals"]["failures"] >= 1
    assert any(row.get("what") == "opcode" for row in data["failures"])
    cov = _by_name(data)
    assert cov["opcode"]["goal"] == 101
    assert cov["opcode"]["pct"] == 100.0
    assert cov["opcode"]["pct"] < cov["opcode"]["goal"]
    assert cov["opcode_x_length"]["pct"] == 100.0
    assert cov["opcode_x_length"]["kind"] == "cross"
