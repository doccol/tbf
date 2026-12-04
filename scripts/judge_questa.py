#!/usr/bin/env python3
"""Judge a questa/Run-TbfQuesta.bat results folder.

Usage: python scripts/judge_questa.py <build/questa/results>

Each matrix.csv row is ``case,tb,kind,vsim_exit``. vsim exits 0 even when a
check fails, so the verdict comes from ``<case>/tbf_summary.json``:

* ``pass``: the summary exists, reports zero failures, and the transcript
  has no VHDL assert/report at severity error/failure that is not a tbf check.
* ``fail``: the summary reports at least one failure, or the transcript has a
  foreign VHDL assert (so a bare ``assert ... severity error`` still counts).
* ``trap``: the run must not look like a pass (no summary, a failure, or a
  nonzero vsim exit), because an LRM runtime trap stops the simulator.

``summary.txt`` must say ``compile_failures=0``. ``python/cli_exit.csv`` rows
named ``*_expect1`` must exit 1 and every other row must exit 0.
Exit code 0 means every verdict matched, 1 means a mismatch.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py"))
from tbf.foreign_assert import find_foreign_asserts  # noqa: E402


def _transcript(case_dir: Path) -> str:
    parts: list[str] = []
    for name in ("transcript.log", "stdout.txt"):
        path = case_dir / name
        if path.is_file():
            parts.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


def _failures(summary: Path) -> int | None:
    try:
        data = json.loads(summary.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    totals = data.get("totals") or {}
    if "failures" not in totals:
        return None
    return int(totals["failures"])


def judge(res: Path) -> tuple[list[str], int]:
    problems: list[str] = []
    summary_txt = res / "summary.txt"
    text = summary_txt.read_text(encoding="utf-8", errors="replace") if summary_txt.is_file() else ""
    if "compile_failures=0" not in text:
        problems.append("summary.txt: compile_failures is not 0 (or summary.txt missing)")
    for line in text.splitlines():
        if line.startswith("COMPILE FAILED"):
            problems.append(f"summary.txt: {line}")
    matrix = res / "matrix.csv"
    cases = 0
    if not matrix.is_file():
        problems.append("matrix.csv missing")
    else:
        with matrix.open(encoding="utf-8", errors="replace", newline="") as fh:
            for row in csv.DictReader(fh):
                cases += 1
                case, kind = row["case"].strip(), row["kind"].strip()
                rc = row.get("vsim_exit", "0").strip()
                fails = _failures(res / case / "tbf_summary.json")
                foreign = find_foreign_asserts(_transcript(res / case))
                if kind == "pass":
                    ok = fails == 0 and not foreign
                elif kind == "fail":
                    ok = (fails is not None and fails > 0) or bool(foreign)
                elif kind == "trap":
                    ok = fails != 0 or rc not in ("", "0")
                else:
                    ok = False
                if not ok:
                    problems.append(
                        f"{case}: expected {kind}, summary failures={fails}, "
                        f"foreign_assert={len(foreign)}, vsim_exit={rc}"
                    )
    cli = res / "python" / "cli_exit.csv"
    if cli.is_file():
        for line in cli.read_text(encoding="utf-8", errors="replace").splitlines():
            if "," not in line:
                continue
            name, code = (p.strip() for p in line.split(",", 1))
            want = "1" if name.endswith("_expect1") else "0"
            if code != want:
                problems.append(f"python/{name}: exit {code}, expected {want}")
    return problems, cases


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    problems, cases = judge(Path(argv[1]))
    for p in problems:
        print(f"MISMATCH {p}")
    if problems:
        print(f"JUDGE_FAIL cases={cases} mismatches={len(problems)}")
        return 1
    print(f"JUDGE_OK {cases}/{cases}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
