"""Shared CLI helpers: RunSpec, generics, move_aside, and verdicts.

Keep this module free of ``tbf.cli`` imports so cache, fuzz, fault, shrink
and the CLI can all share it without a cycle. The process working directory
is left alone; only simulator subprocesses should be given
``cwd=repo_root()``.
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "RunSpec",
    "add_out_args",
    "add_run_args",
    "emit_format",
    "format_verdict",
    "move_aside",
    "parse_generics",
    "read_verdict",
    "repo_root",
    "resolve_out",
    "resolve_tb",
    "warn_deprecated",
]


def repo_root() -> Path:
    from tbf_cosim.sims import repo_root as _root

    return _root()


def format_repro(tbf_args: list[str], *, pythonpath: str | None = None, windows: bool | None = None) -> str:
    """Copy-pasteable ``python -m tbf <tbf_args>`` line for this platform.

    POSIX: ``[TBF_PROJECT_ROOT=..] PYTHONPATH=<py> python3 -m tbf ...`` (sh).
    Windows: cmd.exe syntax, ``set "PYTHONPATH=<py>" && "<sys.executable>" -m tbf ...``,
    because ``VAR=value cmd`` and ``python3`` do not work there. An interpreter
    named ``python3`` is replaced with the Windows ``py`` launcher.
    ``TBF_PROJECT_ROOT`` is carried over when set in the environment.
    """
    import os
    import shlex
    import subprocess
    import sys

    if windows is None:
        windows = os.name == "nt"
    env: list[tuple[str, str]] = []
    root = os.environ.get("TBF_PROJECT_ROOT", "").strip()
    if root:
        env.append(("TBF_PROJECT_ROOT", root))
    if pythonpath:
        env.append(("PYTHONPATH", pythonpath))
    if windows:
        # ``python3`` is not a Windows launcher. A Linux interpreter path
        # (this host's ``sys.executable``) must not be pasted into a cmd line.
        exe = sys.executable or "py"
        if Path(exe).name.lower() in {"python3", "python3.exe"}:
            exe = "py"
        tail = subprocess.list2cmdline([exe, "-m", "tbf", *tbf_args])
        pre = "".join(f'set "{k}={v}" && ' for k, v in env)
        return pre + tail
    parts = [f"{k}={v}" for k, v in env] + ["python3", "-m", "tbf", *tbf_args]
    return " ".join(shlex.quote(p) for p in parts)


@dataclass
class RunSpec:
    """Shared flags for ``tbf run``, ``tbf daemon``, and ``tbf verify``."""

    tb: str
    sim: str
    generics: dict[str, str] = field(default_factory=dict)
    src: list[str] = field(default_factory=list)
    workdir: Path | None = None
    accel: str | None = None
    no_cache: bool = False
    handlers: list[str] = field(default_factory=list)
    format: str = "human"


def warn_deprecated(old: str, new: str) -> None:
    """Print a one-line deprecation note to stderr."""
    import sys

    print(f"tbf: warning: {old} is deprecated; use {new}", file=sys.stderr)


def add_run_args(
    parser: argparse.ArgumentParser,
    *,
    positional_tb: bool = True,
    require_sim: bool = True,
    candidates: bool = False,
) -> argparse.ArgumentParser:
    """Flags shared by run, daemon, configs run, and every verify subcommand.

    ``candidates`` adds the optional forkline simulator to ``--sim``. Other
    callers keep the four reference simulators.
    """
    if positional_tb:
        parser.add_argument("tb", nargs="?", default=None, help="testbench entity")
        parser.add_argument(
            "--tb",
            dest="tb_flag",
            default=None,
            help="deprecated alias of the positional testbench",
        )
    sim_choices = ("ghdl", "nvc", "fork", "questa", "forkline") if candidates else ("ghdl", "nvc", "fork", "questa")
    # --sim is optional: explicit > TBF_SIM > .tbf.yaml > questa (see tbf_cosim.defsim).
    parser.add_argument(
        "--sim",
        default=None,
        choices=sim_choices,
        help="simulator (default: TBF_SIM, then .tbf.yaml, then questa; nvc when questa is missing)",
    )
    parser.add_argument(
        "--accel",
        choices=("auto", "on", "off"),
        default=None,
        help="HAL body: auto uses the NVC body only on fork NVC when --tbf-abi is present (env TBF_ACCEL)",
    )
    parser.add_argument("-g", dest="generic", action="append", default=[], metavar="NAME=VALUE", help="set a top-level generic (repeatable), e.g. -g g_FAIL=1")
    parser.add_argument("--src", action="append", default=[], metavar="FILE", help="extra VHDL source to analyse into work, in order (repeatable)")
    parser.add_argument("--workdir", default=None, metavar="DIR", help="run directory (default build/tbf-run/<sim>/<tb>)")
    parser.add_argument(
        "--handlers",
        action="append",
        default=[],
        help="Python file that registers extra co-sim handlers (repeatable)",
    )
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--format", choices=("human", "llm", "json"), default="human")
    parser.add_argument(
        "--pcapng",
        default=None,
        help="write a Wireshark .pcapng from tbf_rmii_frames.jsonl (RMII capture)",
    )
    parser.add_argument(
        "--netlist",
        choices=("ghdl", "quartus"),
        default=None,
        help="replace DUT RTL with a post-synth netlist (ghdl --synth, or Quartus EDA)",
    )
    parser.add_argument(
        "--netlist-entity",
        dest="netlist_entity",
        default=None,
        help="entity to synthesise (default: last non-package, non-testbench source)",
    )
    parser.add_argument(
        "--bloat-limit",
        dest="bloat_limit",
        type=int,
        default=None,
        help="warn when a synthesised entity reaches this many lines (default 50000, 0 disables)",
    )
    parser.add_argument(
        "--bloat-fail",
        dest="bloat_fail",
        action="store_true",
        help="exit 2 when the netlist bloat linter flags an entity",
    )
    parser.add_argument(
        "--netlist-timing",
        dest="netlist_timing",
        action="store_true",
        help="Quartus: run fit+sta before EDA (MAX 10 still emits a functional .vho)",
    )
    parser.add_argument(
        "-k",
        "--filter",
        dest="filter",
        default=None,
        help="glob/comma filter for tbf_run() sub-tests (or pass <tb>::<pattern>)",
    )
    parser.add_argument(
        "--keep-going",
        dest="keep_going",
        action="store_true",
        help="continue past failing checks (sets stop_on_fail=0 via tbf_run.cfg)",
    )
    parser.add_argument(
        "--legacy",
        action="store_true",
        help="force Tier-0 plain VHDL testbench mode (auto-detected when tbf_pkg is unused)",
    )
    parser.add_argument(
        "--allow-assert",
        dest="allow_assert",
        action="store_true",
        help="do not fail a tbf bench on a VHDL assert/report at severity error or failure that is not a tbf check (env TBF_ALLOW_ASSERT, or allow_assert: in .tbf.yaml)",
    )
    parser.add_argument(
        "--stop-time",
        dest="stop_time",
        default=None,
        help="simulator stop time ceiling (e.g. 10us, 1ms) for free-running legacy benches",
    )
    return parser


def add_out_args(parser: argparse.ArgumentParser, *, help: str = "output file or directory") -> None:
    """Canonical ``-o/--out``, plus deprecated ``--outdir``."""
    parser.add_argument("-o", "--out", dest="out", default=None, help=help)
    parser.add_argument("--outdir", dest="outdir", default=None, help="deprecated alias of --out")


def resolve_tb(args: argparse.Namespace) -> None:
    """Fill ``args.tb`` from a positional or the deprecated ``--tb`` flag, splitting ``::`` filters."""
    flag = getattr(args, "tb_flag", None)
    pos = getattr(args, "tb", None)
    if flag and pos and str(flag) != str(pos):
        raise SystemExit("tbf: give the testbench as a positional argument or as --tb, not both")
    if flag and not pos:
        warn_deprecated("--tb", "a positional <tb>")
        args.tb = flag
    raw_tb = getattr(args, "tb", None)
    if isinstance(raw_tb, str) and "::" in raw_tb:
        tb_part, flt_part = raw_tb.split("::", 1)
        args.tb = tb_part
        if flt_part:
            prev = getattr(args, "filter", None)
            args.filter = f"{prev},{flt_part}" if prev else flt_part


def resolve_out(args: argparse.Namespace) -> None:
    """Normalize ``--out`` / ``-o`` / ``--outdir`` onto ``args.out`` and ``args.outdir``.

    ``-o`` and ``--out`` are the canonical names. ``--outdir`` still works and
    prints a deprecation note. Legacy parsers that used dest ``o`` are accepted.
    """
    out = getattr(args, "out", None)
    outdir = getattr(args, "outdir", None)
    legacy_o = getattr(args, "o", None)
    picked = out or outdir or legacy_o
    if outdir and not out and not legacy_o:
        warn_deprecated("--outdir", "--out")
    if picked:
        args.out = picked
        args.outdir = picked
        if hasattr(args, "o"):
            args.o = picked


def emit_format(fmt: str | None, human_lines: list[str], data: dict) -> None:
    """Print a human block, a compact llm block (<= 15 lines), or JSON."""
    kind = (fmt or "human").lower()
    if kind == "json":
        print(json.dumps(data, indent=2))
        return
    lines = [line for line in human_lines if line is not None]
    if kind == "llm":
        lines = lines[:15]
    print("\n".join(lines))


def parse_generics(items: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise SystemExit(f"generic must be NAME=VALUE, got {item!r}")
        name, value = item.split("=", 1)
        out[name] = value
    return out


def move_aside(path: Path) -> None:
    """Rename ``path`` to ``<name>.aside-<stamp>``. Never deletes."""
    if not path.exists():
        return
    stamp = time.strftime("%Y%m%d%H%M%S")
    dest = path.with_name(f"{path.name}.aside-{stamp}")
    n = 0
    while dest.exists():
        n += 1
        dest = path.with_name(f"{path.name}.aside-{stamp}-{n}")
    path.rename(dest)


def read_verdict(workdir: str | Path, text: str | None = None) -> dict:
    """Read ``tbf_summary.json`` under ``workdir``.

    Returns a dict with ``status`` (``PASS``, ``FAIL``, or ``INVALID``),
    ``failures``, ``data`` (the summary object or None), and ``path``.
    When the summary is missing, ``text`` (CLI/simulator output) is used as
    a fallback for PASS/FAIL lines.
    """
    path = Path(workdir) / "tbf_summary.json"
    blob = text or ""
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"status": "INVALID", "failures": 0, "data": None, "path": path}
        if not isinstance(data, dict):
            return {"status": "INVALID", "failures": 0, "data": None, "path": path}
        totals = data.get("totals") if isinstance(data.get("totals"), dict) else {}
        try:
            failures = int(totals.get("failures") or 0)
        except (TypeError, ValueError):
            failures = 0
        failed = (
            data.get("totals") is None
            or bool(data.get("error"))
            or failures > 0
            or (isinstance(data.get("failures"), list) and bool(data.get("failures")))
        )
        status = "FAIL" if failed else "PASS"
        return {"status": status, "failures": failures, "data": data, "path": path}
    if "tbf: FAIL" in blob or "TBF RESULT FAIL" in blob:
        return {"status": "FAIL", "failures": 1, "data": None, "path": path}
    if "tbf: PASS" in blob or "TBF RESULT PASS" in blob:
        return {"status": "PASS", "failures": 0, "data": None, "path": path}
    return {"status": "INVALID", "failures": 0, "data": None, "path": path}


def format_verdict(fmt: str, data: dict, tb: str) -> str:
    """Format a summary dict. ``human`` is a one-line verdict; ``json`` is raw."""
    status = data.get("status") or ("FAIL" if data.get("error") else "PASS")
    if fmt == "json":
        return json.dumps(data, indent=2) + "\n"
    if fmt == "llm":
        from tbf.cli import format_llm

        return format_llm(data, tb)
    return f"{status} {tb}\n"
