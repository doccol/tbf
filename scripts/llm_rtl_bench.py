#!/usr/bin/env python3
"""Run the 12-scenario LLM RTL development benchmark (Baseline CLI vs TBF + Forkline)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_DIR = ROOT / "py"
if str(PY_DIR) not in sys.path:
    sys.path.insert(0, str(PY_DIR))

from tbf.bench import SCENARIO_NAMES, format_markdown_table, run_benchmark  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark Baseline CLI vs TBF + Forkline on 12 RTL scenarios")
    parser.add_argument(
        "--scenarios",
        default=None,
        help=f"comma-separated scenario names (default: all {len(SCENARIO_NAMES)})",
    )
    parser.add_argument("--workdir", default=None, help="optional directory to preserve per-scenario artifacts")
    parser.add_argument("--json", action="store_true", help="emit full JSON report to stdout")
    parser.add_argument("--markdown", action="store_true", help="emit Markdown comparison table")
    parser.add_argument("--out", default=None, help="write full JSON report to PATH")
    args = parser.parse_args(argv)

    selected = [s.strip() for s in args.scenarios.split(",") if s.strip()] if args.scenarios else None
    report = run_benchmark(scenarios=selected, work_root=args.workdir)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_markdown_table(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
