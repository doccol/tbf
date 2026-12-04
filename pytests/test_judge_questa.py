"""scripts/judge_questa.py turns the Questa bat results into a real exit code."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

JUDGE = Path(__file__).resolve().parents[1] / "scripts" / "judge_questa.py"


def _case(res: Path, case: str, failures: int | None) -> None:
    (res / case).mkdir(parents=True)
    if failures is not None:
        data = {"totals": {"tests": 1, "checks": 1, "failures": failures, "passed_tests": 1 - min(failures, 1)}}
        (res / case / "tbf_summary.json").write_text(json.dumps(data), encoding="utf-8")


def _results(tmp_path: Path, rows: list[tuple[str, str, str, int | None]], compile_failures: int = 0) -> Path:
    res = tmp_path / "results"
    res.mkdir()
    (res / "summary.txt").write_text(f"tbf Questa run\ncompile_failures={compile_failures}\n", encoding="utf-8")
    lines = ["case,tb,kind,vsim_exit"]
    for case, kind, rc, failures in rows:
        lines.append(f"{case},tb,{kind},{rc}")
        _case(res, case, failures)
    (res / "matrix.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return res


def _run(res: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(JUDGE), str(res)], capture_output=True, text=True)


def test_all_verdicts_match(tmp_path: Path) -> None:
    res = _results(tmp_path, [("a_pass", "pass", "0", 0), ("a_fail", "fail", "0", 1), ("a_trap", "trap", "0", None)])
    out = _run(res)
    assert out.returncode == 0, out.stdout
    assert "JUDGE_OK 3/3" in out.stdout


def test_deliberate_fail_that_passes_is_a_mismatch(tmp_path: Path) -> None:
    res = _results(tmp_path, [("a_pass", "pass", "0", 0), ("a_fail", "fail", "0", 0)])
    out = _run(res)
    assert out.returncode == 1
    assert "MISMATCH a_fail" in out.stdout


def test_missing_summary_on_pass_is_a_mismatch(tmp_path: Path) -> None:
    res = _results(tmp_path, [("a_pass", "pass", "0", None)])
    assert _run(res).returncode == 1


def test_compile_failure_is_a_mismatch(tmp_path: Path) -> None:
    res = _results(tmp_path, [("a_pass", "pass", "0", 0)], compile_failures=1)
    out = _run(res)
    assert out.returncode == 1 and "compile_failures" in out.stdout


def test_cli_exit_codes(tmp_path: Path) -> None:
    res = _results(tmp_path, [("a_pass", "pass", "0", 0)])
    (res / "python").mkdir()
    (res / "python" / "cli_exit.csv").write_text("cli_basic,0\ncli_err_expect1,0\n", encoding="utf-8")
    out = _run(res)
    assert out.returncode == 1 and "cli_err_expect1" in out.stdout


def test_bat_calls_the_judge_and_propagates_its_exit() -> None:
    bat = (Path(__file__).resolve().parents[1] / "questa" / "Run-TbfQuesta.bat").read_text(encoding="utf-8")
    assert "scripts\\judge_questa.py" in bat
    assert "exit /b !JUDGE_RC!" in bat


def test_foreign_assert_in_transcript_fails_a_pass_case(tmp_path: Path) -> None:
    res = _results(tmp_path, [("a_pass", "pass", "0", 0)])
    (res / "a_pass" / "transcript.log").write_text(
        "** Error: 0ms+0: raw assert from DUT side\n", encoding="utf-8"
    )
    out = _run(res)
    assert out.returncode == 1 and "foreign_assert" in out.stdout


def test_foreign_assert_counts_as_a_fail_case(tmp_path: Path) -> None:
    res = _results(tmp_path, [("a_fail", "fail", "0", 0)])
    (res / "a_fail" / "transcript.log").write_text(
        "** Error: 0ms+0: raw assert from DUT side\n", encoding="utf-8"
    )
    out = _run(res)
    assert out.returncode == 0, out.stdout
