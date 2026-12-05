"""``tbf run --failed`` and ``tbf run --repro``."""

from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf, sim_params
from tbf.repro import apply_failed_rerun, load_fail_list


def _write(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def test_load_isolated_pass_and_fail(tmp_path: Path) -> None:
    path = tmp_path / "isolated_tests.json"
    repro = "python3 -m tbf run tb_tbf_axil::record_api --sim nvc -g g_FAIL=1 --seeds 3"
    _write(
        path,
        {
            "tb": "tb_tbf_axil",
            "sim": "nvc",
            "status": "FAIL",
            "tests": [
                {"test": "record_api", "verdict": "FAIL", "repro_cmd": repro},
                {
                    "test": "flat_pins",
                    "verdict": "PASS",
                    "repro_cmd": "python3 -m tbf run tb_tbf_axil::flat_pins --sim nvc -g g_FAIL=1 --seeds 3",
                },
            ],
        },
    )
    info = load_fail_list(path)
    assert info.names == ("record_api",)
    assert info.tb == "tb_tbf_axil"
    assert info.sim == "nvc"
    assert info.generics == ("g_FAIL=1",)
    assert info.seed == 3
    assert info.repro_cmd == repro
    assert info.nothing is False
    assert info.rerun_all is False


def test_load_isolated_empty_and_all_pass(tmp_path: Path) -> None:
    empty = tmp_path / "empty.json"
    _write(empty, {"tb": "tb_tbf_core", "sim": "nvc", "status": "PASS", "tests": []})
    info = load_fail_list(empty)
    assert info.names == ()
    assert info.nothing is True

    passed = tmp_path / "passed.json"
    _write(
        passed,
        {
            "tb": "tb_tbf_core",
            "sim": "ghdl",
            "status": "PASS",
            "tests": [
                {"test": "one", "verdict": "PASS"},
                {"test": "two", "verdict": "PASS"},
            ],
        },
    )
    info = load_fail_list(passed)
    assert info.names == ()
    assert info.nothing is True
    assert info.sim == "ghdl"


def test_load_summary_failure_name(tmp_path: Path) -> None:
    path = tmp_path / "tbf_summary.json"
    repro = "python3 -m tbf run tb_tbf_axil --sim ghdl -g g_FAIL=1"
    _write(
        path,
        {
            "suite": "tb_tbf_axil",
            "sim": "ghdl",
            "seed": 1,
            "repro_cmd": repro,
            "failures": [{"test": "flat_pins", "what": "register"}],
            "totals": {"tests": 3, "failures": 1},
        },
    )
    info = load_fail_list(path)
    assert info.names == ("flat_pins",)
    assert info.tb == "tb_tbf_axil"
    assert info.sim == "ghdl"
    assert info.generics == ("g_FAIL=1",)
    assert info.seed == 1
    assert info.repro_cmd == repro
    assert info.nothing is False


def test_load_summary_failure_without_name_reruns_bench(tmp_path: Path) -> None:
    path = tmp_path / "tbf_summary.json"
    _write(
        path,
        {
            "suite": "tb_tbf_core",
            "sim": "nvc",
            "failures": [{"what": "filter_empty"}],
            "totals": {"failures": 1},
        },
    )
    info = load_fail_list(path)
    assert info.names == ()
    assert info.nothing is False
    assert info.rerun_all is True
    assert info.tb == "tb_tbf_core"


def test_load_summary_pass_is_nothing(tmp_path: Path) -> None:
    path = tmp_path / "tbf_summary.json"
    _write(
        path,
        {
            "suite": "tb_tbf_core",
            "sim": "nvc",
            "seed": 1,
            "failures": [],
            "totals": {"tests": 1, "failures": 0},
        },
    )
    info = load_fail_list(path)
    assert info.names == ()
    assert info.nothing is True


def test_load_junit_failed_testcase(tmp_path: Path) -> None:
    path = tmp_path / "cases.xml"
    path.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuite name="tb_tbf_axil" tests="2" failures="1">
  <properties>
    <property name="sim" value="nvc"/>
    <property name="seed" value="4"/>
  </properties>
  <testcase classname="tb_tbf_axil" name="record_api" time="0"/>
  <testcase classname="tb_tbf_axil" name="flat_pins" time="0">
    <failure message="register" type="tbf.failure"/>
  </testcase>
  <system-out>python3 -m tbf run tb_tbf_axil::flat_pins --sim nvc -g g_FAIL=1</system-out>
</testsuite>
""",
        encoding="utf-8",
    )
    info = load_fail_list(path)
    assert info.names == ("flat_pins",)
    assert info.tb == "tb_tbf_axil"
    assert info.sim == "nvc"
    assert info.seed == 4
    assert info.generics == ("g_FAIL=1",)
    assert info.nothing is False


def test_load_junit_suite_named_tb_dot_test(tmp_path: Path) -> None:
    path = tmp_path / "iso.xml"
    path.write_text(
        """<testsuites>
  <testsuite name="tb_tbf_axil.record_api">
    <testcase name="record_api"><failure message="x"/></testcase>
  </testsuite>
  <testsuite name="tb_tbf_axil.flat_pins">
    <testcase name="flat_pins"/>
  </testsuite>
</testsuites>
""",
        encoding="utf-8",
    )
    info = load_fail_list(path)
    assert info.tb == "tb_tbf_axil"
    assert info.names == ("record_api",)


def _args(**overrides: object) -> Namespace:
    base = dict(
        failed=False,
        repro=None,
        filter=None,
        tb=None,
        sim=None,
        _sim_explicit=None,
        generic=[],
        seeds=None,
        list_tests=False,
        workdir=None,
        _start_cwd=None,
    )
    base.update(overrides)
    return Namespace(**base)


def test_apply_fills_filter_generics_and_seed(tmp_path: Path) -> None:
    path = tmp_path / "isolated_tests.json"
    repro = "PYTHONPATH=py python3 -m tbf run tb_tbf_axil::record_api --sim nvc -g g_FAIL=1 --seeds 3"
    _write(
        path,
        {
            "tb": "tb_tbf_axil",
            "sim": "nvc",
            "status": "FAIL",
            "tests": [
                {"test": "record_api", "verdict": "FAIL", "repro_cmd": repro},
                {"test": "flat_pins", "verdict": "PASS"},
            ],
        },
    )
    args = _args(repro=str(path), _start_cwd=tmp_path)
    assert apply_failed_rerun(args) is None
    assert args.filter == "record_api"
    assert args.generic == ["g_FAIL=1"]
    assert args.seeds == [3]
    assert args.tb == "tb_tbf_axil"
    assert args.sim == "nvc"

    overridden = _args(
        repro=str(path),
        _start_cwd=tmp_path,
        generic=["g_OTHER=2"],
        seeds=[9],
        _sim_explicit="nvc",
        sim="nvc",
        tb="tb_tbf_axil",
    )
    assert apply_failed_rerun(overridden) is None
    assert overridden.generic == ["g_OTHER=2"]
    assert overridden.seeds == [9]
    assert overridden.filter == "record_api"


def test_failed_on_passing_summary_exits_0(tmp_path: Path) -> None:
    work = tmp_path / "pass"
    work.mkdir()
    _write(
        work / "tbf_summary.json",
        {
            "suite": "tb_tbf_core",
            "sim": "nvc",
            "seed": 1,
            "failures": [],
            "totals": {"tests": 1, "failures": 0},
            "repro_cmd": "python3 -m tbf run tb_tbf_core --sim nvc",
        },
    )
    before = (work / "tbf_summary.json").read_bytes()
    proc = run_tbf(["run", "tb_tbf_core", "--failed", "--sim", "nvc", "--workdir", str(work)])
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    assert "tbf: --failed: nothing to rerun" in blob
    assert (work / "tbf_summary.json").read_bytes() == before


def test_run_help_lists_failed_and_repro() -> None:
    proc = run_tbf(["run", "--help"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    text = proc.stdout
    assert "--failed" in text
    assert "--repro" in text
    other = run_tbf(["verify", "fuzz", "--help"])
    assert other.returncode == 0, other.stdout + other.stderr
    assert "--failed" not in other.stdout
    assert "--repro" not in other.stdout


def test_failed_without_summary_exits_2(tmp_path: Path) -> None:
    work = tmp_path / "empty"
    work.mkdir()
    proc = run_tbf(["run", "tb_tbf_core", "--failed", "--workdir", str(work), "--sim", "nvc"])
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 2, blob
    assert "nothing to rerun" not in blob


def test_failed_combined_with_filter_exits_2(tmp_path: Path) -> None:
    proc = run_tbf(["run", "tb_tbf_core", "--failed", "-k", "foo", "--workdir", str(tmp_path)])
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 2, blob
    assert "do not combine --failed/--repro with -k" in blob

    patterned = run_tbf(["run", "tb_tbf_core::flat_pins", "--failed", "--workdir", str(tmp_path / "pat")])
    blob = patterned.stdout + patterned.stderr
    assert patterned.returncode == 2, blob
    assert "do not combine --failed/--repro with -k" in blob


def test_sim_mismatch_exits_2(tmp_path: Path) -> None:
    path = tmp_path / "tbf_summary.json"
    _write(
        path,
        {
            "suite": "tb_tbf_core",
            "sim": "ghdl",
            "failures": [{"test": "flat_pins"}],
            "totals": {"failures": 1},
            "repro_cmd": "python3 -m tbf run tb_tbf_core::flat_pins --sim ghdl",
        },
    )
    proc = run_tbf(["run", "tb_tbf_core", "--repro", str(path), "--sim", "nvc", "--list-tests"])
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 2, blob
    assert "does not match recorded ghdl" in blob


def test_list_tests_failed_does_not_simulate(tmp_path: Path) -> None:
    path = tmp_path / "isolated_tests.json"
    _write(
        path,
        {
            "tb": "tb_tbf_axil",
            "sim": "nvc",
            "status": "FAIL",
            "tests": [
                {"test": "record_api", "verdict": "FAIL"},
                {"test": "flat_pins", "verdict": "PASS"},
            ],
        },
    )
    proc = run_tbf(["run", "--repro", str(path), "--list-tests"])
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    assert "record_api" in proc.stdout
    assert "flat_pins" not in proc.stdout.splitlines()
    assert "--failed rerunning" in blob
    assert "nvc" in blob


def _scheduled(workdir: Path) -> list[str]:
    summary = json.loads((workdir / "tbf_summary.json").read_text(encoding="utf-8"))
    rows = summary.get("tests") or []
    return [str(row.get("name")) for row in rows if isinstance(row, dict) and row.get("name")]


def _assert_rerun(proc, failing: list[str], passing: list[str], sim: str, workdir: Path) -> None:
    blob = proc.stdout + proc.stderr
    assert proc.returncode != 0, blob
    assert "repro:" in blob or "--failed rerunning" in blob, blob
    for name in failing:
        assert name in blob, blob
    assert sim in blob
    ran = _scheduled(workdir)
    assert set(ran) == set(failing), blob
    assert not (set(ran) & set(passing)), blob


@pytest.mark.parametrize("sim", sim_params())
def test_failed_reruns_only_failures(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    work = tmp_path / "iso"
    first = run_tbf(
        [
            "run",
            "tb_tbf_axil",
            "-g",
            "g_FAIL=1",
            "--sim",
            sim,
            "--isolate-tests",
            "--workdir",
            str(work),
        ]
    )
    blob = first.stdout + first.stderr
    assert first.returncode != 0, blob
    isolated = json.loads((work / "isolated_tests.json").read_text(encoding="utf-8"))
    failing = [row["test"] for row in isolated["tests"] if row["verdict"] != "PASS"]
    passing = [row["test"] for row in isolated["tests"] if row["verdict"] == "PASS"]
    assert failing and passing, blob

    listed = run_tbf(
        ["run", "tb_tbf_axil", "--failed", "--list-tests", "--sim", sim, "--workdir", str(work)]
    )
    listed_blob = listed.stdout + listed.stderr
    assert listed.returncode == 0, listed_blob
    for name in failing:
        assert name in listed.stdout, listed_blob
    for name in passing:
        assert name not in listed.stdout.splitlines(), listed_blob

    rerun = run_tbf(["run", "tb_tbf_axil", "--failed", "--sim", sim, "--workdir", str(work)])
    _assert_rerun(rerun, failing, passing, sim, work)


@pytest.mark.parametrize("sim", sim_params())
def test_repro_path_reruns_only_failures(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    work = tmp_path / "iso"
    first = run_tbf(
        [
            "run",
            "tb_tbf_axil",
            "-g",
            "g_FAIL=1",
            "--sim",
            sim,
            "--isolate-tests",
            "--workdir",
            str(work),
        ]
    )
    blob = first.stdout + first.stderr
    assert first.returncode != 0, blob
    isolated = json.loads((work / "isolated_tests.json").read_text(encoding="utf-8"))
    failing = [row["test"] for row in isolated["tests"] if row["verdict"] != "PASS"]
    passing = [row["test"] for row in isolated["tests"] if row["verdict"] == "PASS"]
    assert failing and passing, blob
    rerun_dir = tmp_path / "repro"
    rerun = run_tbf(
        [
            "run",
            "--repro",
            str(work / "isolated_tests.json"),
            "--sim",
            sim,
            "--workdir",
            str(rerun_dir),
        ]
    )
    _assert_rerun(rerun, failing, passing, sim, rerun_dir)


@pytest.mark.parametrize("sim", sim_params())
def test_passing_run_then_failed_is_nothing(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    work = tmp_path / "pass"
    first = run_tbf(["run", "tb_tbf_core", "--sim", sim, "--workdir", str(work)])
    blob = first.stdout + first.stderr
    assert first.returncode == 0, blob
    summary = work / "tbf_summary.json"
    before = summary.read_bytes()
    stamp = summary.stat().st_mtime_ns
    again = run_tbf(["run", "tb_tbf_core", "--failed", "--sim", sim, "--workdir", str(work)])
    again_blob = again.stdout + again.stderr
    assert again.returncode == 0, again_blob
    assert "nothing to rerun" in again_blob
    assert summary.read_bytes() == before
    assert summary.stat().st_mtime_ns == stamp
