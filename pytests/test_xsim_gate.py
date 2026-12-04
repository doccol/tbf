"""Cross-simulator fingerprint gate: agree, and an injected disagreement."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_summary, run_tbf
from tbf.junit import summary_to_junit
from tbf.xsim_gate import MSG_PREFIX_LEN, fingerprint_summary, gate, load_fingerprint


def _pass_summary(**overrides) -> dict:
    data = {
        "schema_version": 2,
        "suite": "tb_tbf_core",
        "seed": 1,
        "sim": "nvc",
        "sim_version": "nvc 1.12.2",
        "wall_ms": 15,
        "tests": [
            {"name": "checks", "status": "PASS", "checks": 3, "failures": 0, "t_start_ns": 0, "t_end_ns": 1000},
        ],
        "failures": [],
        "totals": {"tests": 1, "checks": 3, "failures": 0, "passed_tests": 1},
        "first_fail_ns": -1,
    }
    data.update(overrides)
    return data


def _fail_summary(**overrides) -> dict:
    data = _pass_summary(
        sim="ghdl",
        sim_version="GHDL 4.1.0",
        wall_ms=40,
        tests=[
            {"name": "checks", "status": "PASS", "checks": 2, "failures": 0, "t_start_ns": 0, "t_end_ns": 500},
            {"name": "a&b", "status": "FAIL", "checks": 1, "failures": 1, "t_start_ns": 500, "t_end_ns": 2500},
        ],
        failures=[
            {
                "test": "a&b",
                "task": "",
                "t_ns": 120,
                "what": "eq",
                "expected": "<1>",
                "actual": "2",
                "msg": 'say "hi"',
            }
        ],
        totals={"tests": 2, "checks": 4, "failures": 1, "passed_tests": 1},
        first_fail_ns=120,
    )
    data.update(overrides)
    return data


def _write_summary(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_fingerprint_ignores_wall_sim_and_time():
    left = fingerprint_summary(_fail_summary(), source="nvc")
    right = fingerprint_summary(
        _fail_summary(
            sim="ghdl",
            sim_version="GHDL 9",
            wall_ms=99999,
            seed=99,
            schema_version=1,
            failures=[
                {
                    "test": "a&b",
                    "task": "other",
                    "t_ns": 999,
                    "what": "eq",
                    "expected": "different",
                    "actual": "also different",
                    "msg": 'say "hi"',
                }
            ],
        ),
        source="ghdl",
    )
    assert left.verdict == "fail"
    assert left.failure_count == 1
    assert left.comparable() == right.comparable()
    assert left.failures[0].msg == 'say "hi"'
    blob = json.dumps(left.as_dict())
    assert "wall_ms" not in blob
    assert "sim_version" not in blob


def test_msg_prefix_failure_order_and_count():
    stem = "M" * MSG_PREFIX_LEN
    same_a = _fail_summary(
        failures=[
            {"test": "b", "what": "w", "msg": stem + "TAIL"},
            {"test": "a", "what": "w", "msg": stem + "OTHER"},
        ],
        totals={"tests": 2, "checks": 2, "failures": 2, "passed_tests": 0},
    )
    same_b = _fail_summary(
        failures=[
            {"test": "a", "what": "w", "msg": stem + "XXXX"},
            {"test": "b", "what": "w", "msg": stem + "YYYY"},
        ],
        totals={"tests": 2, "checks": 9, "failures": 2, "passed_tests": 0},
    )
    assert fingerprint_summary(same_a, source="a").comparable() == fingerprint_summary(same_b, source="b").comparable()

    short = "M" * (MSG_PREFIX_LEN - 1)
    differ = _fail_summary(
        failures=[
            {"test": "a", "what": "w", "msg": short + "X" + "tail"},
            {"test": "b", "what": "w", "msg": stem + "YYYY"},
        ],
        totals={"tests": 2, "checks": 2, "failures": 2, "passed_tests": 0},
    )
    assert fingerprint_summary(same_a, source="a").comparable() != fingerprint_summary(differ, source="c").comparable()

    counted = _fail_summary()
    counted["totals"] = dict(counted["totals"], failures=2)
    low = fingerprint_summary(_fail_summary(), source="one")
    high = fingerprint_summary(counted, source="two")
    assert low.failure_count == 1 and high.failure_count == 2
    assert low.comparable() != high.comparable()


def test_junit_round_trip_matches_summary(tmp_path: Path):
    data = _fail_summary()
    data["failures"] = [
        {"test": "a&b", "what": "eq", "expected": "<1>", "actual": "2", "msg": 'say "hi"', "t_ns": 10},
        {"test": "a&b", "what": "ne", "expected": "0", "actual": "1", "msg": "second", "t_ns": 20},
    ]
    data["totals"] = {"tests": 2, "checks": 4, "failures": 2, "passed_tests": 1}
    xml = summary_to_junit(data, tb="tb_demo")
    summary_path = tmp_path / "sim-a" / "tbf_summary.json"
    junit_path = tmp_path / "report.xml"
    _write_summary(summary_path, data)
    junit_path.write_text(xml, encoding="utf-8")
    summary_fp = load_fingerprint(summary_path.parent)
    junit_fp = load_fingerprint(junit_path)
    assert summary_fp.verdict == "fail"
    assert summary_fp.failure_count == 2
    assert summary_fp.comparable() == junit_fp.comparable()
    assert [item.what for item in summary_fp.failures] == ["eq", "ne"]

    passed = _pass_summary(wall_ms=1, sim="ghdl", sim_version="old")
    passed_xml = summary_to_junit(passed, tb="tb_tbf_core")
    assert load_fingerprint(_dump(tmp_path / "pass.json", passed)).comparable() == fingerprint_junit_file(
        tmp_path / "pass.xml", passed_xml
    ).comparable()

    missing = {"suite": "tb_x", "totals": None, "error": "simulator exit 2, no tbf_summary.json", "wall_ms": 5}
    missing_xml = summary_to_junit(missing, tb="tb_x")
    left = fingerprint_summary(missing, source="sum")
    right = load_fingerprint(_dump_text(tmp_path / "err.xml", missing_xml))
    assert left.verdict == "fail" and left.failure_count == 0 and left.failures == ()
    assert left.comparable() == right.comparable()

    # Wall-clock and simulator name live on the XML and must not change the fingerprint.
    tweaked = passed_xml.replace('time="', 'time="9', 1)
    tweaked = tweaked.replace('value="ghdl"', 'value="nvc-other"', 1) if 'value="ghdl"' in tweaked else tweaked
    assert "wall_ms" not in tweaked
    again = load_fingerprint(_dump_text(tmp_path / "pass-tweaked.xml", tweaked))
    assert again.comparable() == fingerprint_summary(passed, source="sum").comparable()


def _dump(path: Path, data: dict) -> Path:
    _write_summary(path, data)
    return path


def _dump_text(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def fingerprint_junit_file(path: Path, xml: str):
    path.write_text(xml, encoding="utf-8")
    return load_fingerprint(path)


def test_directory_prefers_summary_over_stale_junit(tmp_path: Path):
    work = tmp_path / "work"
    _write_summary(work / "tbf_summary.json", _pass_summary())
    (work / "report.xml").write_text(summary_to_junit(_fail_summary(), tb="tb"), encoding="utf-8")
    found = load_fingerprint(work)
    assert found.verdict == "pass"
    assert found.failure_count == 0


def test_agreeing_results_exit_zero(tmp_path: Path, capsys):
    left = tmp_path / "nvc"
    right = tmp_path / "ghdl"
    _write_summary(left / "tbf_summary.json", _pass_summary(sim="nvc", sim_version="nvc 1", wall_ms=10))
    _write_summary(right / "tbf_summary.json", _pass_summary(sim="ghdl", sim_version="GHDL 4", wall_ms=80))
    third = tmp_path / "third.xml"
    third.write_text(summary_to_junit(_pass_summary(sim="fork", wall_ms=3), tb="tb_tbf_core"), encoding="utf-8")
    rc = gate([left, right, third], fmt="json")
    out = capsys.readouterr().out
    assert rc == 0
    payload = json.loads(out)
    assert payload["identical"] is True
    assert payload["status"] == "PASS"
    assert "wall_ms" not in out
    assert "sim_version" not in out
    proc = run_tbf(["verify", "xsim", str(left), str(right), "--format", "human"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "xsim: PASS" in proc.stdout
    assert "identical=yes" in proc.stdout


def test_injected_disagreement_exits_nonzero(tmp_path: Path):
    """Copy a passing pair, then flip one result so the gate must exit non-zero."""
    agreed_a = tmp_path / "agree-a"
    agreed_b = tmp_path / "agree-b"
    base = _pass_summary()
    _write_summary(agreed_a / "tbf_summary.json", base)
    twin = _pass_summary(sim="ghdl", sim_version="GHDL 4.1.0", wall_ms=12345, seed=8)
    _write_summary(agreed_b / "tbf_summary.json", twin)
    assert run_tbf(["verify", "xsim", str(agreed_a), str(agreed_b)]).returncode == 0

    injected = json.loads(json.dumps(twin))
    injected["tests"] = [
        {"name": "checks", "status": "FAIL", "checks": 1, "failures": 1, "t_start_ns": 0, "t_end_ns": 10}
    ]
    injected["failures"] = [
        {"test": "checks", "what": "eq", "expected": "1", "actual": "0", "msg": "disagreement injected", "t_ns": 4}
    ]
    injected["totals"] = {"tests": 1, "checks": 1, "failures": 1, "passed_tests": 0}
    _write_summary(agreed_b / "tbf_summary.json", injected)
    proc = run_tbf(["verify", "xsim", str(agreed_a), str(agreed_b)])
    assert proc.returncode != 0
    assert proc.returncode == 1
    text = proc.stdout + proc.stderr
    assert "xsim: FAIL" in text
    assert "verdict pass != fail" in text

    # Same verdict, different failure identity: still a mismatch.
    both_fail_a = tmp_path / "fail-a.json"
    both_fail_b = tmp_path / "fail-b.json"
    _write_summary(both_fail_a, _fail_summary(sim="nvc", wall_ms=1))
    other = _fail_summary(sim="ghdl", sim_version="other", wall_ms=2)
    other["failures"][0]["what"] = "ne"
    other["failures"][0]["msg"] = "disagreement injected"
    _write_summary(both_fail_b, other)
    ident = run_tbf(["verify", "xsim", str(both_fail_a), str(both_fail_b)])
    assert ident.returncode != 0
    assert "failure identity differs" in ident.stdout

    junit_a = tmp_path / "a.xml"
    junit_b = tmp_path / "b.xml"
    junit_a.write_text(summary_to_junit(_fail_summary(), tb="tb"), encoding="utf-8")
    junit_b.write_text(summary_to_junit(other, tb="tb"), encoding="utf-8")
    junit_proc = run_tbf(["verify", "xsim", str(junit_a), str(junit_b), str(both_fail_a)])
    assert junit_proc.returncode != 0


def test_need_two_results_and_bad_input_exit_2(tmp_path: Path):
    one = tmp_path / "only"
    _write_summary(one / "tbf_summary.json", _pass_summary())
    missing = run_tbf(["verify", "xsim"])
    assert missing.returncode == 2
    single = run_tbf(["verify", "xsim", str(one)])
    assert single.returncode == 2
    assert "two or more" in single.stderr
    bad = run_tbf(["verify", "xsim", str(one), str(tmp_path / "missing")])
    assert bad.returncode == 2
    garbage = tmp_path / "nope.json"
    garbage.write_text("[]", encoding="utf-8")
    not_obj = run_tbf(["verify", "xsim", str(one), str(garbage)])
    assert not_obj.returncode == 2


def test_ghdl_nvc_tb_tbf_core_identical(tmp_path: Path):
    if not (have("ghdl") and have("nvc")):
        pytest.skip("need both ghdl and nvc")
    ghdl_dir = tmp_path / "ghdl"
    nvc_dir = tmp_path / "nvc"
    ghdl = run_summary("ghdl", "tb_tbf_core", ghdl_dir)
    nvc = run_summary("nvc", "tb_tbf_core", nvc_dir)
    assert ghdl["_returncode"] == 0, ghdl.get("_output")
    assert nvc["_returncode"] == 0, nvc.get("_output")
    assert int((ghdl.get("totals") or {}).get("failures") or 0) == 0
    assert int((nvc.get("totals") or {}).get("failures") or 0) == 0
    proc = run_tbf(["verify", "xsim", str(ghdl_dir), str(nvc_dir)])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "identical=yes" in proc.stdout
