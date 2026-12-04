"""``tbf run --repeat N``: mixed PASS/FAIL is flaky."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import pytest

from _tbf_cli_util import first_sim, run_tbf
from tbf import cli, flake


def test_mixed_pass_fail_is_flaky():
    info = flake.classify(["PASS", "FAIL"])
    assert info["flaky"] is True
    assert info["iterations"] == ["PASS", "FAIL"]
    assert flake.exit_code(["PASS", "FAIL"]) != 0


def test_fail_on_chosen_iteration_is_flaky():
    verdicts = ["PASS", "PASS", "FAIL", "PASS"]
    info = flake.classify(verdicts)
    assert info["flaky"] is True
    assert info["iterations"][2] == "FAIL"
    assert flake.is_flaky(verdicts) is True
    assert flake.exit_code(verdicts) != 0


def test_all_pass_is_not_flaky():
    info = flake.classify(["PASS", "PASS", "PASS"])
    assert info["flaky"] is False
    assert flake.exit_code(["PASS", "PASS", "PASS"]) == 0


def test_all_fail_is_consistent_failure():
    info = flake.classify(["FAIL", "FAIL"])
    assert info["flaky"] is False
    assert info["repeat"] == 2
    assert flake.exit_code(["FAIL", "FAIL"]) != 0


def test_summary_fields_for_repeat():
    fields = flake.summary_fields(["FAIL", "PASS"])
    assert set(fields) == {"flaky", "repeat", "iterations"}
    assert fields == {"flaky": True, "repeat": 2, "iterations": ["FAIL", "PASS"]}


def test_run_help_shows_repeat():
    proc = run_tbf(["run", "--help"])
    assert proc.returncode == 0, proc.stderr
    text = proc.stdout
    assert "--repeat N" in text
    assert "mixed PASS/FAIL is FLAKY" in text
    assert "(default: 1)" in text
    assert "--ci" not in text


def test_repeat_defaults_to_one_not_three():
    args = cli.build_parser().parse_args(["run", "tb_x", "--sim", "nvc"])
    assert args.repeat == 1
    assert getattr(args, "repeat_explicit", False) is False


def test_repeat_above_one_turns_memo_off():
    off = cli._memo_ineligible(argparse.Namespace(repeat=2, wave=None, gui=False))
    assert off == "--repeat"
    still = cli._memo_ineligible(argparse.Namespace(repeat=1, wave=None, gui=False, seeds=[1]))
    assert still == "--seeds"


def test_repeat_and_seeds_exit_2():
    proc = run_tbf(["run", "tb_x", "--sim", "nvc", "--repeat", "2", "--seeds", "1,2"])
    assert proc.returncode == 2
    assert "--repeat" in proc.stderr
    assert "--seeds" in proc.stderr
    assert "cannot be used together" in proc.stderr


def test_repeat_one_with_seeds_exit_2():
    proc = run_tbf(["run", "tb_x", "--sim", "nvc", "--repeat", "1", "--seeds", "1"])
    assert proc.returncode == 2
    assert "cannot be used together" in proc.stderr


def test_repeat_must_be_at_least_one():
    proc = run_tbf(["run", "tb_x", "--sim", "nvc", "--repeat", "0"])
    assert proc.returncode == 2
    assert "--repeat" in proc.stderr


def _bench_summary(verdict: str) -> dict:
    if verdict == "PASS":
        return {
            "suite": "tb_x",
            "totals": {"tests": 1, "checks": 1, "failures": 0},
            "failures": [],
        }
    return {
        "suite": "tb_x",
        "totals": {"tests": 1, "checks": 1, "failures": 1},
        "failures": [{"test": "t", "what": "eq", "expected": "1", "actual": "0"}],
    }


def _install_scripted(monkeypatch, verdicts: list[str]) -> None:
    """Replace the single-run path with a fixed PASS/FAIL sequence."""
    pending = list(verdicts)

    def fake_prepare(args):
        work = Path(args.workdir)
        work.mkdir(parents=True, exist_ok=True)
        args._extra_libs = None
        args._is_legacy = False
        args._stop_time = None
        return object(), [], {}, work, "miss", None, time.perf_counter()

    def fake_execute(_sim, workdir, *_args, **_kwargs):
        verdict = pending.pop(0)
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "tbf_summary.json").write_text(
            json.dumps(_bench_summary(verdict)) + "\n",
            encoding="utf-8",
        )
        rc = 0 if verdict == "PASS" else 1
        output = "TBF RESULT PASS\n" if verdict == "PASS" else "TBF RESULT FAIL\n"
        return rc, output, 5, "miss"

    def forbidden_seeds(*_args, **_kwargs):
        raise AssertionError("--repeat must not call the --seeds path")

    monkeypatch.setattr(cli, "_prepare_run", fake_prepare)
    monkeypatch.setattr(cli, "_execute", fake_execute)
    monkeypatch.setattr(cli, "sim_version", lambda _sim: "scripted")
    monkeypatch.setattr(cli, "_run_seeds", forbidden_seeds)


def _run_scripted(tmp_path: Path, *extra: str) -> tuple[int, dict, Path]:
    work = tmp_path / "w"
    rc = cli.main(
        [
            "run",
            "tb_x",
            "--sim",
            "nvc",
            "--workdir",
            str(work),
            "--format",
            "json",
            "--no-memo",
            *extra,
        ]
    )
    path = work / "tbf_summary.json"
    assert path.is_file(), f"rc={rc}"
    data = json.loads(path.read_text(encoding="utf-8"))
    return rc, data, work


def test_repeat_one_matches_single_run(monkeypatch, tmp_path):
    _install_scripted(monkeypatch, ["PASS", "PASS"])
    plain_rc, plain, _plain_dir = _run_scripted(tmp_path / "plain")
    once_rc, once, once_dir = _run_scripted(tmp_path / "once", "--repeat", "1")
    assert plain_rc == 0
    assert once_rc == 0
    assert "flaky" not in plain
    assert "flaky" not in once
    assert "iterations" not in once
    assert set(plain) == set(once)
    assert plain["totals"] == once["totals"]
    assert not (once_dir / "repeat_1").exists()


def test_repeat_mixed_marks_summary_flaky(monkeypatch, tmp_path):
    _install_scripted(monkeypatch, ["PASS", "FAIL", "PASS"])
    rc, data, work = _run_scripted(tmp_path, "--repeat", "3")
    assert rc != 0
    assert data["flaky"] is True
    assert data["repeat"] == 3
    assert data["iterations"] == ["PASS", "FAIL", "PASS"]
    first = json.loads((work / "repeat_1" / "tbf_summary.json").read_text(encoding="utf-8"))
    second = json.loads((work / "repeat_2" / "tbf_summary.json").read_text(encoding="utf-8"))
    third = json.loads((work / "repeat_3" / "tbf_summary.json").read_text(encoding="utf-8"))
    assert first["totals"]["failures"] == 0
    assert second["totals"]["failures"] == 1
    assert third["totals"]["failures"] == 0


def test_repeat_all_pass_exits_zero(monkeypatch, tmp_path):
    _install_scripted(monkeypatch, ["PASS", "PASS"])
    rc, data, _work = _run_scripted(tmp_path, "--repeat", "2")
    assert rc == 0
    assert data["flaky"] is False
    assert data["iterations"] == ["PASS", "PASS"]


def test_repeat_all_fail_is_not_flaky(monkeypatch, tmp_path):
    _install_scripted(monkeypatch, ["FAIL", "FAIL"])
    rc, data, _work = _run_scripted(tmp_path, "--repeat", "2")
    assert rc != 0
    assert data["flaky"] is False
    assert data["iterations"] == ["FAIL", "FAIL"]


def test_seeds_alone_still_uses_seed_path(monkeypatch, tmp_path, capsys):
    called = {}

    def fake_prepare(args):
        work = Path(args.workdir)
        work.mkdir(parents=True, exist_ok=True)
        return object(), [], {}, work, "miss", None, time.perf_counter()

    def fake_seeds(*_args, **_kwargs):
        called["seeds"] = True
        return 0, None

    monkeypatch.setattr(cli, "_prepare_run", fake_prepare)
    monkeypatch.setattr(cli, "_run_seeds", fake_seeds)
    rc = cli.main(
        [
            "run",
            "tb_x",
            "--sim",
            "nvc",
            "--seeds",
            "1,2",
            "--workdir",
            str(tmp_path / "w"),
            "--no-memo",
        ]
    )
    err = capsys.readouterr().err
    assert rc == 0
    assert called.get("seeds") is True
    assert "cannot be used together" not in err


def test_repeat_two_on_simulator_when_present(tmp_path):
    sim = first_sim()
    if sim is None:
        pytest.skip("no simulator")
    work = tmp_path / "w"
    proc = run_tbf(
        [
            "run",
            "tb_tbf_core",
            "--sim",
            sim,
            "--repeat",
            "2",
            "--workdir",
            str(work),
            "--no-memo",
            "-g",
            "g_FAIL=0",
        ]
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["flaky"] is False
    assert data["iterations"] == ["PASS", "PASS"]
