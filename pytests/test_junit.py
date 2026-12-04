"""JUnit XML from tbf_summary.json, including a failing bench on NVC and GHDL."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from _tbf_cli_util import have, run_tbf
from tbf.cli import _emit_junit_dirs, _resolve_run_paths, build_parser
from tbf.junit import junit_from_summary, summaries_to_junit, summary_to_junit, write_junit_text


def _fail_summary(**overrides) -> dict:
    data = {
        "schema_version": 2,
        "suite": "tb_demo",
        "seed": 7,
        "sim": "nvc",
        "wall_ms": 40,
        "tests": [
            {"name": "checks_pass", "status": "PASS", "checks": 3, "failures": 0, "t_start_ns": 0, "t_end_ns": 1000},
            {"name": "a&b", "status": "FAIL", "checks": 1, "failures": 1, "t_start_ns": 1000, "t_end_ns": 2500},
        ],
        "failures": [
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
        "totals": {"tests": 2, "checks": 4, "failures": 1, "passed_tests": 1},
        "first_fail_ns": 120,
    }
    data.update(overrides)
    return data


def _parse(xml: str) -> ET.Element:
    root = ET.fromstring(xml)
    assert root.tag == "testsuites"
    return root


def _props(root: ET.Element) -> dict[str, str]:
    return {node.attrib["name"]: node.attrib["value"] for node in root.findall(".//property")}


def test_pass_summary_has_no_failure():
    xml = summary_to_junit(
        {
            "suite": "tb_demo",
            "sim": "ghdl",
            "seed": 1,
            "schema_version": 2,
            "wall_ms": 15,
            "tests": [
                {"name": "checks_pass", "status": "PASS", "failures": 0},
                {"name": "await", "status": "PASS", "failures": 0},
            ],
            "failures": [],
            "totals": {"tests": 2, "checks": 4, "failures": 0, "passed_tests": 2},
        },
        tb="tb_demo",
    )
    root = _parse(xml)
    assert root.attrib["tests"] == "2"
    assert root.attrib["failures"] == "0"
    assert root.attrib["errors"] == "0"
    assert root.find(".//failure") is None
    assert root.find(".//error") is None
    names = [case.attrib["name"] for case in root.findall(".//testcase")]
    assert names == ["checks_pass", "await"]
    props = {node.attrib["name"]: node.attrib["value"] for node in root.findall(".//property")}
    assert props["sim"] == "ghdl"
    assert props["schema_version"] == "2"
    assert '<?xml version="1.0" encoding="utf-8"?>' in xml


def test_fail_summary_has_failure_and_escapes():
    root = _parse(summary_to_junit(_fail_summary(), tb="tb_demo"))
    assert root.attrib["tests"] == "2"
    assert root.attrib["failures"] == "1"
    case = root.find(".//testcase[@name='a&b']")
    assert case is not None
    assert case.attrib["classname"] == "tb_demo"
    failure = case.find("failure")
    assert failure is not None
    assert failure.attrib["type"] == "tbf.failure"
    text = failure.attrib["message"] + (failure.text or "")
    assert "eq" in text
    assert "<1>" in text
    assert "2" in text
    assert 'say "hi"' in text
    passed = root.find(".//testcase[@name='checks_pass']")
    assert passed is not None and passed.find("failure") is None


def test_flaky_repeat_summary_marks_junit():
    data = _fail_summary(flaky=True, repeat=2, iterations=["PASS", "FAIL"])
    xml = summary_to_junit(data, tb="tb_demo")
    root = _parse(xml)
    props = _props(root)
    assert props["tbf_flaky"] == "true"
    assert props["tbf_repeat"] == "2"
    assert props["sim"] == "nvc"
    assert props["schema_version"] == "2"
    assert "FLAKY" in xml
    failure = root.find(".//failure")
    assert failure is not None
    text = failure.attrib["message"] + (failure.text or "")
    assert "FLAKY" in text
    assert root.attrib["failures"] == "1"


def test_stable_pass_has_no_flaky_marker():
    plain = {
        "suite": "tb_demo",
        "sim": "ghdl",
        "seed": 1,
        "schema_version": 2,
        "wall_ms": 15,
        "tests": [
            {"name": "checks_pass", "status": "PASS", "failures": 0},
            {"name": "await", "status": "PASS", "failures": 0},
        ],
        "failures": [],
        "totals": {"tests": 2, "checks": 4, "failures": 0, "passed_tests": 2},
    }
    xml = summary_to_junit(plain, tb="tb_demo")
    root = _parse(xml)
    assert root.attrib["failures"] == "0"
    assert root.find(".//failure") is None
    assert root.find(".//error") is None
    names = [case.attrib["name"] for case in root.findall(".//testcase")]
    assert names == ["checks_pass", "await"]
    assert "tbf_flaky" not in _props(root)
    assert "FLAKY" not in xml

    once = dict(plain)
    once.update(flaky=False, repeat=1, iterations=["PASS"])
    xml_once = summary_to_junit(once, tb="tb_demo")
    root_once = _parse(xml_once)
    props = _props(root_once)
    assert "tbf_flaky" not in props
    assert "tbf_repeat" not in props
    assert "FLAKY" not in xml_once
    assert root_once.find(".//failure") is None
    assert root_once.attrib["failures"] == "0"
    once_names = [case.attrib["name"] for case in root_once.findall(".//testcase")]
    assert once_names == ["checks_pass", "await"]


def test_consistent_fail_repeat_is_not_flaky():
    data = _fail_summary(flaky=False, repeat=2, iterations=["FAIL", "FAIL"])
    xml = summary_to_junit(data, tb="tb_demo")
    root = _parse(xml)
    props = _props(root)
    assert "tbf_flaky" not in props
    assert props["tbf_repeat"] == "2"
    assert props["sim"] == "nvc"
    assert props["schema_version"] == "2"
    assert "FLAKY" not in xml
    assert root.attrib["failures"] == "1"
    failure = root.find(".//failure")
    assert failure is not None
    assert failure.attrib["type"] == "tbf.failure"
    text = failure.attrib["message"] + (failure.text or "")
    assert "eq" in text
    assert "FLAKY" not in text


def test_missing_summary_is_an_error_not_a_failure():
    xml = summary_to_junit(
        {"suite": "tb_x", "totals": None, "error": "simulator exit 2, no tbf_summary.json"},
        tb="tb_x",
    )
    root = _parse(xml)
    assert root.find(".//failure") is None
    error = root.find(".//error")
    assert error is not None
    assert "no tbf_summary.json" in error.attrib["message"]
    assert root.attrib["errors"] == "1"
    assert root.attrib["failures"] == "0"


def test_junit_from_summary_file_and_atomic_write(tmp_path: Path):
    path = tmp_path / "tbf_summary.json"
    path.write_text(json.dumps(_fail_summary()), encoding="utf-8")
    xml = junit_from_summary(path, tb="tb_demo")
    assert _parse(xml).find(".//failure") is not None
    dest = tmp_path / "nested" / "report.xml"
    write_junit_text(dest, xml)
    assert dest.is_file()
    assert not dest.with_suffix(".xml.tmp").exists()
    assert ET.parse(dest).getroot().find(".//failure") is not None
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="not an object"):
        junit_from_summary(path)


def test_summaries_to_junit_counts_each_suite():
    passed = {
        "suite": "tb/seed_1",
        "tests": [{"name": "only", "status": "PASS", "failures": 0}],
        "failures": [],
        "totals": {"tests": 1, "checks": 1, "failures": 0, "passed_tests": 1},
    }
    failed = _fail_summary(suite="tb/seed_2")
    root = _parse(summaries_to_junit([passed, failed], tb="tb"))
    assert len(root.findall("testsuite")) == 2
    assert root.attrib["tests"] == "3"
    assert root.attrib["failures"] == "1"
    names = {suite.attrib["name"] for suite in root.findall("testsuite")}
    assert names == {"tb/seed_1", "tb/seed_2"}


def test_run_parser_accepts_junit_flags():
    args = build_parser().parse_args(
        ["run", "tb_tbf_core", "--sim", "nvc", "--format", "junit", "--junit-xml", "out/report.xml"]
    )
    assert args.format == "junit"
    assert args.junit_xml == "out/report.xml"
    with pytest.raises(SystemExit):
        build_parser().parse_args(["env", "sims", "--format", "junit"])


def test_junit_xml_path_resolves_from_cwd(tmp_path: Path):
    args = argparse.Namespace(junit_xml="out/report.xml")
    _resolve_run_paths(args, tmp_path)
    assert args.junit_xml == str((tmp_path / "out" / "report.xml").resolve())


def test_emit_reads_summary_files(tmp_path: Path, capsys):
    passed = tmp_path / "pass"
    failed = tmp_path / "fail"
    passed.mkdir()
    failed.mkdir()
    (passed / "tbf_summary.json").write_text(
        json.dumps(
            {
                "suite": "tb_demo",
                "tests": [{"name": "only", "status": "PASS", "failures": 0}],
                "failures": [],
                "totals": {"tests": 1, "checks": 1, "failures": 0, "passed_tests": 1},
            }
        ),
        encoding="utf-8",
    )
    (failed / "tbf_summary.json").write_text(json.dumps(_fail_summary()), encoding="utf-8")
    dest = tmp_path / "report.xml"
    args = argparse.Namespace(format="human", junit_xml=str(dest), tb="tb_demo", sim="nvc")
    _emit_junit_dirs(args, [passed, failed], ["tb_demo/seed_1", "tb_demo/seed_2"])
    captured = capsys.readouterr()
    assert "<?xml" not in captured.out
    root = ET.parse(dest).getroot()
    assert root.attrib["failures"] == "1"
    assert root.find(".//failure") is not None

    stdout_dest = tmp_path / "stdout.xml"
    args.format = "junit"
    args.junit_xml = str(stdout_dest)
    missing = tmp_path / "missing"
    missing.mkdir()
    _emit_junit_dirs(args, [missing])
    out = capsys.readouterr().out
    assert out.startswith("<?xml")
    assert "<error" in out
    assert "<failure" not in out
    assert "<error" in stdout_dest.read_text(encoding="utf-8")


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_run_junit_pass_and_fail(sim: str, tmp_path: Path):
    if not have(sim):
        pytest.skip(f"{sim} is not available")
    passed_xml = tmp_path / "pass.xml"
    passed = run_tbf(
        [
            "run",
            "tb_tbf_core",
            "--sim",
            sim,
            "--workdir",
            str(tmp_path / "pass"),
            "--junit-xml",
            str(passed_xml),
        ]
    )
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert "tbf: PASS" in passed.stdout
    assert (tmp_path / "pass" / "tbf_summary.json").is_file()
    pass_root = ET.parse(passed_xml).getroot()
    assert pass_root.tag == "testsuites"
    assert int(pass_root.attrib["tests"]) >= 1
    assert pass_root.attrib["failures"] == "0"
    assert pass_root.find(".//failure") is None
    assert pass_root.find(".//error") is None
    assert any(case.attrib.get("name") == "checks_pass" for case in pass_root.findall(".//testcase"))
    props = {node.attrib["name"]: node.attrib["value"] for node in pass_root.findall(".//property")}
    assert props.get("sim") == sim

    failed_xml = tmp_path / "fail.xml"
    failed = run_tbf(
        [
            "run",
            "tb_tbf_core",
            "--sim",
            sim,
            "-g",
            "g_FAIL=1",
            "--workdir",
            str(tmp_path / "fail"),
            "--format",
            "junit",
            "--junit-xml",
            str(failed_xml),
        ]
    )
    assert failed.returncode != 0, failed.stdout + failed.stderr
    assert failed.stdout.lstrip().startswith("<?xml")
    stdout_root = _parse(failed.stdout)
    assert stdout_root.find(".//failure") is not None
    file_root = ET.parse(failed_xml).getroot()
    assert int(file_root.attrib["failures"]) >= 1
    failure = file_root.find(".//failure")
    assert failure is not None
    names = [case.attrib.get("name") for case in file_root.findall(".//testcase")]
    assert "deliberate_fail" in names
    from_file = junit_from_summary(tmp_path / "fail" / "tbf_summary.json", tb="tb_tbf_core")
    assert ET.fromstring(from_file).find(".//failure") is not None
