"""causal_cone and x_guard on tbf_summary.json and --format llm."""

from __future__ import annotations

import json
from pathlib import Path

from test_tbf_cli_format import _canned

from tbf.cli import format_llm, merge_runner_keys
from tbf.cone import parse_xguard_trip

_TRIP = (
    "TBF_XGUARD_TRIP signal=:tb_tbf_xguard:count time_fs=25000000 "
    "time_ps=25000 delta=1 file=/tmp/tb_tbf_xguard.vhd line=31"
)

_CONE = {
    "signal": "dut:tick",
    "depth": 4,
    "events": [
        {
            "signal": ":tb_tbf_cone:dut:tick",
            "process": ":tb_tbf_cone:dut:_p1",
            "file": "/work/timer_mini.vhd",
            "line": 63,
            "old": "0",
            "new": "1",
            "time_fs": 45000000,
            "time_ps": 45000,
            "delta": 1,
        },
        {
            "signal": ":tb_tbf_cone:dut:en",
            "process": ":tb_tbf_cone:dut:_p0",
            "file": "/work/timer_mini.vhd",
            "line": 40,
            "old": "0",
            "new": "1",
            "time_fs": 40000000,
            "time_ps": 40000,
            "delta": 0,
        },
        {
            "signal": ":tb_tbf_cone:clk",
            "process": ":tb_tbf_cone:_clk",
            "file": "/work/tb.vhd",
            "line": 12,
            "old": "0",
            "new": "1",
            "time_fs": 40000000,
            "time_ps": 40000,
            "delta": 0,
        },
    ],
}

_GUARD = {
    "tripped": True,
    "signal": ":tb_tbf_xguard:count",
    "time_fs": 25000000,
    "time_ps": 25000,
    "delta": 1,
    "file": "/tmp/tb_tbf_xguard.vhd",
    "line": 31,
}


def _merge(tmp_path: Path, summary: dict | None = None) -> dict:
    if summary is not None:
        (tmp_path / "tbf_summary.json").write_text(json.dumps(summary), encoding="utf-8")
    return merge_runner_keys(
        tmp_path,
        sim="nvc",
        sim_version_text="nvc test",
        wall_ms=1,
        command="python3 -m tbf run tb_demo --sim nvc",
    )


def test_llm_omits_cone_when_absent():
    text = format_llm(_canned(), "tb_demo")
    assert "cone:" not in text
    assert "x_guard:" not in text
    assert 8 <= len(text.splitlines()) <= 15


def test_llm_renders_causal_cone():
    text = format_llm(_canned(causal_cone=_CONE), "tb_demo")
    assert "cone:" in text
    assert "timer_mini.vhd:63" in text
    assert "0->1" in text
    assert "@45000ps" in text
    assert len(text.splitlines()) <= 15


def test_llm_busy_fail_with_cone_keeps_repro():
    events = [{"t_ns": i, "test": "t", "task": "", "msg": f"ev{i}"} for i in range(5)]
    failures = [
        {"test": f"t{i}", "task": "", "t_ns": i, "what": "eq", "expected": "1", "actual": "0", "msg": "x"}
        for i in range(3)
    ]
    text = format_llm(_canned(causal_cone=_CONE, recent_events=events, failures=failures), "tb_demo")
    lines = text.splitlines()
    assert any(line.startswith("repro:") for line in lines)
    assert any(line.startswith("summary:") for line in lines)
    assert "cone:" in text
    assert len(lines) <= 18


def test_llm_renders_x_guard():
    text = format_llm(_canned(x_guard=_GUARD), "tb_demo")
    assert "x_guard:" in text
    assert "tb_tbf_xguard.vhd:31" in text
    assert "@25000ps" in text
    assert "d1" in text


def test_llm_pass_with_diag_keeps_pass():
    data = _canned(
        failures=[],
        totals={"tests": 1, "checks": 1, "failures": 0, "passed_tests": 1},
        first_fail_ns=-1,
        x_guard=_GUARD,
    )
    text = format_llm(data, "tb_demo")
    assert text.startswith("PASS ")
    assert "x_guard:" in text


def test_merge_attaches_sidecars(tmp_path: Path):
    (tmp_path / "tbf_cone.json").write_text(json.dumps(_CONE), encoding="utf-8")
    (tmp_path / "tbf_xguard.json").write_text(json.dumps(_GUARD), encoding="utf-8")
    base = {
        "schema_version": 2,
        "suite": "tb_demo",
        "totals": {"tests": 1, "checks": 1, "failures": 0, "passed_tests": 1},
    }
    merged = _merge(tmp_path, base)
    written = json.loads((tmp_path / "tbf_summary.json").read_text(encoding="utf-8"))
    assert written["causal_cone"]["signal"] == "dut:tick"
    assert written["causal_cone"]["events"][0]["line"] == 63
    assert written["x_guard"]["tripped"] is True
    assert written["x_guard"]["line"] == 31
    assert merged["causal_cone"] == written["causal_cone"]


def test_merge_preserves_existing_keys(tmp_path: Path):
    kept = {
        "signal": "kept",
        "depth": 1,
        "events": [
            {
                "signal": "kept",
                "process": "p",
                "file": "kept.vhd",
                "line": 1,
                "old": "0",
                "new": "1",
                "time_fs": 1,
                "time_ps": 1,
                "delta": 0,
            }
        ],
    }
    (tmp_path / "tbf_cone.json").write_text(json.dumps(_CONE), encoding="utf-8")
    summary = {"schema_version": 2, "totals": {"failures": 0}, "causal_cone": kept}
    merged = _merge(tmp_path, summary)
    assert merged["causal_cone"] == kept


def test_merge_ignores_bad_sidecar_and_parses_log(tmp_path: Path, monkeypatch):
    (tmp_path / "tbf_cone.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "stderr.txt").write_text("noise\n" + _TRIP + " drive_file=drv.vhd drive_line=9\n", encoding="utf-8")
    monkeypatch.delenv("TBF_CONE_JSON_PATH", raising=False)
    monkeypatch.delenv("TBF_XGUARD_JSON_PATH", raising=False)
    merged = _merge(tmp_path, {"totals": {"failures": 1}})
    assert "causal_cone" not in merged
    assert merged["x_guard"]["signal"] == ":tb_tbf_xguard:count"
    assert merged["x_guard"]["drive_file"] == "drv.vhd"
    assert merged["x_guard"]["drive_line"] == 9


def test_parse_xguard_trip():
    parsed = parse_xguard_trip("note " + _TRIP + " drive_file=/a/drv.vhd drive_line=9\n")
    assert parsed is not None
    assert parsed["tripped"] is True
    assert parsed["signal"] == ":tb_tbf_xguard:count"
    assert parsed["time_fs"] == 25000000
    assert parsed["time_ps"] == 25000
    assert parsed["delta"] == 1
    assert parsed["file"].endswith("tb_tbf_xguard.vhd")
    assert parsed["line"] == 31
    assert parsed["drive_file"] == "/a/drv.vhd"
    assert parsed["drive_line"] == 9
    assert parse_xguard_trip("no trip here") is None
