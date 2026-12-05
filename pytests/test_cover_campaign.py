"""tbf verify cover: merge coverage v2 across seeds and hint at missed bins."""

from __future__ import annotations

import json

import pytest

from _tbf_cli_util import have, run_tbf, sim_params
from tbf.cover_campaign import (
    coverage_closed,
    cover_run_argv,
    generics_for_seed,
    llm_lines,
    merge_coverage,
    pct_of,
    resolve_seeds,
)


def _row(name, bins, missed, goal=100, kind="point", missed_more=False, hit=None):
    if hit is None:
        hit = bins - len(missed)
    row = {
        "name": name,
        "kind": kind,
        "bins": bins,
        "hit": hit,
        "pct": pct_of(hit, bins),
        "goal": goal,
        "missed": list(missed),
    }
    if missed_more:
        row["missed_more"] = True
    return row


def test_merge_intersection_truncation_and_llm():
    closed = merge_coverage([
        [_row("length", 3, [{"lo": 64, "hi": 255}])],
        [_row("length", 3, [])],
    ])
    assert closed[0]["missed"] == []
    assert closed[0]["hit"] == 3
    assert "missed_more" not in closed[0]
    assert coverage_closed(closed) is True

    both = merge_coverage([
        [_row("length", 3, [{"lo": 64, "hi": 255}, {"lo": 0, "hi": 15}])],
        [_row("length", 3, [{"lo": 255, "hi": 64}])],
    ])
    assert both[0]["missed"] == [{"lo": 64, "hi": 255}]
    assert both[0]["hit"] == 2
    assert f"{both[0]['pct']:.1f}" == "66.6"
    text = "\n".join(llm_lines("tb_tbf_cov", both, passed=False, seeds=[1, 2]))
    assert "to hit: length 64..255" in text

    trunc = merge_coverage([
        [_row("span", 20, [{"lo": i, "hi": i} for i in range(8)], missed_more=True, hit=10)],
        [_row("span", 20, [{"lo": 100, "hi": 109}], missed_more=True, hit=10)],
    ])
    assert trunc[0]["missed"] == []
    assert trunc[0]["missed_more"] is True
    assert trunc[0]["hit"] == trunc[0]["bins"]
    assert coverage_closed(trunc) is False
    trunc_text = "\n".join(llm_lines("tb", trunc, passed=coverage_closed(trunc), seeds=[1, 2]))
    assert "to hit:" in trunc_text
    assert not trunc_text.startswith("PASS")

    unmet = merge_coverage([
        [_row("opcode", 8, [], goal=100)],
        [_row("opcode", 8, [], goal=101)],
    ])
    assert unmet[0]["goal"] == 101
    assert unmet[0]["missed"] == []
    assert unmet[0]["hit"] == 8
    assert coverage_closed(unmet) is False
    unmet_text = "\n".join(llm_lines("tb_tbf_cov", unmet, passed=False, seeds=[1]))
    assert "to hit: opcode goal 101 unmet (hit 8/8)" in unmet_text


def test_cover_help_and_seed_cap():
    proc = run_tbf(["verify", "cover", "--help"])
    assert proc.returncode == 0, proc.stderr
    assert "run seeds until coverage v2 goals are met" in proc.stdout
    assert "--max-seeds" in proc.stdout
    assert resolve_seeds(None, 8) == list(range(1, 9))
    assert resolve_seeds("1..100,7", 4) == [1, 2, 3, 4]
    cmd = cover_run_argv("tb_tbf_cov", "nvc", "/tmp/cover_3", 3, ["g_FAIL=0", "g_SEED=9"], ["tb.vhd"])
    assert "--no-memo" in cmd
    assert "--memo" not in cmd
    assert generics_for_seed(["g_FAIL=0", "g_SEED=9"], 3)[-1] == "g_SEED=3"
    assert "g_SEED=3" in cmd
    assert "g_SEED=9" not in cmd
    assert "g_FAIL=0" in cmd


def _sim_or_skip(sim: str) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")


def _by_name(data: dict) -> dict:
    rows = data["coverage"]
    assert isinstance(rows, list) and rows
    return {row["name"]: row for row in rows}


@pytest.mark.parametrize("sim", sim_params())
def test_cover_campaign_meets_goals(sim, tmp_path):
    _sim_or_skip(sim)
    wd = tmp_path / "wd"
    proc = run_tbf([
        "verify", "cover", "tb_tbf_cov",
        "--sim", sim,
        "--max-seeds", "3",
        "--format", "llm",
        "--workdir", str(wd),
    ])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS" in proc.stdout and "cover" in proc.stdout
    summary = json.loads((wd / "tbf_summary.json").read_text(encoding="utf-8"))
    copy = json.loads((wd / "cover_summary.json").read_text(encoding="utf-8"))
    assert copy["coverage"] == summary["coverage"]
    assert summary["seeds"] == [1]
    cov = _by_name(summary)
    for name in ("opcode", "length", "opcode_x_length"):
        assert cov[name]["missed"] == []
        assert cov[name]["hit"] == cov[name]["bins"]
    assert cov["opcode"]["bins"] == 8
    assert cov["length"]["bins"] == 3
    assert cov["opcode_x_length"]["kind"] == "cross"
    assert cov["opcode_x_length"]["bins"] == 23
    seed_summary = json.loads((wd / "cover_1" / "tbf_summary.json").read_text(encoding="utf-8"))
    assert seed_summary["coverage"]
    for row in seed_summary["coverage"]:
        if row["hit"] == row["bins"]:
            assert row["missed"] == []


@pytest.mark.parametrize("sim", sim_params())
def test_cover_campaign_unsatisfiable_goal(sim, tmp_path):
    _sim_or_skip(sim)
    wd = tmp_path / "wd"
    proc = run_tbf([
        "verify", "cover", "tb_tbf_cov",
        "--sim", sim,
        "-g", "g_FAIL=1",
        "--max-seeds", "2",
        "--format", "llm",
        "--workdir", str(wd),
    ])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "to hit:" in proc.stdout
    assert "opcode" in proc.stdout
    summary = json.loads((wd / "tbf_summary.json").read_text(encoding="utf-8"))
    assert summary["seeds"] == [1, 2]
    assert summary["status"] == "FAIL"
    assert "repro_cmd" in summary and "g_SEED=" in summary["repro_cmd"]
    opcode = _by_name(summary)["opcode"]
    assert opcode["goal"] == 101
    assert opcode["hit"] == 8
    assert opcode["missed"] == []


_GAP_TB = """\
library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_rand_pkg.all;

entity tb_tbf_cov_gap is
  generic (g_SEED : integer := 1);
end entity tb_tbf_cov_gap;

architecture sim of tb_tbf_cov_gap is
begin
  process
  begin
    tbf_init("tb_tbf_cov_gap", seed => g_SEED);
    tbf_test("one_bin");
    tbf_cp_bin("span", 0, 7);
    tbf_cp_bin("span", 8, 15);
    tbf_cp_sample("span", 3);
    tbf_cov_goal("span", 100);
    tbf_cov_check;
    tbf_finish;
    wait;
  end process;
end architecture sim;
"""


@pytest.mark.parametrize("sim", sim_params())
def test_cover_campaign_names_unsampled_bin(sim, tmp_path):
    _sim_or_skip(sim)
    tb = tmp_path / "tb_tbf_cov_gap.vhd"
    tb.write_text(_GAP_TB, encoding="utf-8")
    assert len(_GAP_TB.splitlines()) < 40
    wd = tmp_path / "wd"
    proc = run_tbf([
        "verify", "cover", "tb_tbf_cov_gap",
        "--sim", sim,
        "--src", str(tb),
        "--max-seeds", "1",
        "--format", "llm",
        "--workdir", str(wd),
    ])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "to hit:" in proc.stdout
    assert "span" in proc.stdout
    assert "8..15" in proc.stdout
    summary = json.loads((wd / "tbf_summary.json").read_text(encoding="utf-8"))
    span = _by_name(summary)["span"]
    assert span["missed"] == [{"lo": 8, "hi": 15}]
    assert span["hit"] == 1
    assert span["bins"] == 2
