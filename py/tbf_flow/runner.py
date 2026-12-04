"""Run compiled flows on a VHDL rig and parse TBF result lines."""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .flow import Flow, PostCheck, materialize
from .script import compile_flows

_STEP = re.compile(r"^TBF STEP\s+(\d+)\s+(.+?)\s+t_ns=(\d+)\s*$")
_EVT = re.compile(
    r"^TBF EVT\s+t_ns=(\d+)\s+src=(\S+)\s+kind=(\S+)\s+val=(\S*)\s*$"
)
_SIM_PREFIX = re.compile(r"^(?:#\s*)+")
_FLOW = re.compile(
    r"^TBF FLOW\s+(\S+)\s+RESULT=(PASS|FAIL)\s+fails=(\d+)\s+"
    r"t_start_ns=(\d+)\s+t_end_ns=(\d+)\s*$"
)
_FAIL = re.compile(r"(TBF FAIL\b.*)")
_FAIL_NS = re.compile(r"@\s+(\d+)\s+ns")
_MON = re.compile(r"\bmon=(\S+)|\bmon (\w+) \w+:")
_SEED = re.compile(r"\bseed=(\d+)")
_MEAS = re.compile(
    r"^TBF MEAS\s+op=(\S+)\s+target=(\S+)\s+expected=(\S+)\s+"
    r"actual=(\S+)\s+glitches=(\d+)\s+status=(PASS|FAIL)\s+t_ns=(\d+)\s*$"
)


@dataclass
class StepRec:
    idx: int
    name: str
    t_ns: int


@dataclass
class Event:
    t_ns: int
    src: str
    kind: str
    val: str


@dataclass
class MeasureRec:
    op: str
    target: str
    expected: str
    actual: str
    glitches: int
    status: str
    t_ns: int


@dataclass
class FlowResult:
    name: str
    status: str
    steps: list[StepRec] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    measurements: list[MeasureRec] = field(default_factory=list)
    fail_line: str | None = None
    fail_ns: int | None = None
    active_step: str | None = None
    monitor: str | None = None
    seed: int | None = None
    reproducer: str = ""
    profile: str | None = None
    generics: dict[str, str] = field(default_factory=dict)
    t_start_ns: int | None = None
    t_end_ns: int | None = None
    compile_error: dict | None = None


RunnerFn = Callable[[list[str]], tuple[int, str]]


def _repo_root() -> Path:
    from tbf_cosim.sims import repo_root

    return repo_root()


def _split_kind(token: str) -> tuple[str, str]:
    src, _, kind = token.partition(".")
    return src, kind


def strip_sim_prefix(line: str) -> str:
    """Drop Questa's ``# `` transcript prefix so TBF lines still match."""
    return _SIM_PREFIX.sub("", line)


def _has_tbf_records(text: str) -> bool:
    for raw in (text or "").splitlines():
        line = strip_sim_prefix(raw.strip())
        if _FLOW.match(line) or _EVT.match(line):
            return True
    return False


def attach_sim_logs(text: str, workdir: str | Path | None) -> str:
    """Append vsim ``transcript.log`` / ``stdout.txt`` when the runner missed them.

    vsim often writes the same ``# TBF ...`` lines to stdout and
    ``transcript.log``. Concatenating both doubles the event stream and
    makes the cross-sim law fail (exact 2x counts). Use the primary
    output when it already has TBF records, otherwise the first log file
    that does.
    """
    primary = text or ""
    if workdir is None or _has_tbf_records(primary):
        return primary
    root = Path(workdir)
    for name in ("transcript.log", "stdout.txt"):
        path = root / name
        if not path.is_file():
            continue
        extra = path.read_text(encoding="utf-8", errors="replace")
        if _has_tbf_records(extra):
            return primary + "\n" + extra
    return primary


def apply_post_checks(result: FlowResult, checks: list[PostCheck]) -> None:
    for check in checks:
        s1, k1 = _split_kind(check.src1)
        s2, k2 = _split_kind(check.src2)
        e1 = next((e for e in result.events if e.src == s1 and e.kind == k1), None)
        e2 = next((e for e in result.events if e.src == s2 and e.kind == k2), None)
        if e1 is None or e2 is None:
            result.status = "FAIL"
            result.fail_line = f"TBF FAIL post {check.what}: missing event"
            result.fail_ns = result.fail_ns if result.fail_ns is not None else (e2 or e1).t_ns if (e1 or e2) else None
            return
        delta = e2.t_ns - e1.t_ns
        if delta < check.lo_ns or delta > check.hi_ns:
            result.status = "FAIL"
            result.fail_line = (
                f"TBF FAIL post {check.what}: delta {delta} ns outside {check.lo_ns}..{check.hi_ns}"
            )
            result.fail_ns = e2.t_ns
            return


def parse_run(text: str, flows: list[Flow]) -> list[FlowResult]:
    results = [
        FlowResult(name=fl.name, status="NOT_RUN")
        for fl in flows
    ]
    by_name = {r.name: r for r in results}
    order = [fl.name for fl in flows]
    idx = 0
    current: FlowResult | None = None
    dump: FlowResult | None = None  # the TBF EVT dump follows the TBF FLOW line

    def ensure_current() -> FlowResult | None:
        nonlocal idx, current
        if current is not None and current.status == "NOT_RUN":
            return current
        if idx >= len(order):
            return current
        current = by_name[order[idx]]
        return current

    for raw in text.splitlines():
        line = strip_sim_prefix(raw.strip())
        if not line:
            continue
        m = _FLOW.match(line)
        if m:
            name = m.group(1)
            rec = by_name.get(name)
            if rec is None:
                continue
            rec.status = m.group(2)
            rec.t_start_ns = int(m.group(4))
            rec.t_end_ns = int(m.group(5))
            current = None
            dump = rec
            if name in order:
                idx = order.index(name) + 1
            continue
        m = _STEP.match(line)
        if m:
            dump = None
            rec = ensure_current()
            if rec is None:
                continue
            step = StepRec(int(m.group(1)), m.group(2), int(m.group(3)))
            rec.steps.append(step)
            rec.active_step = step.name
            continue
        m = _EVT.match(line)
        if m:
            rec = dump if dump is not None else ensure_current()
            if rec is None:
                continue
            rec.events.append(Event(int(m.group(1)), m.group(2), m.group(3), m.group(4)))
            continue
        mm = _MEAS.match(line)
        if mm:
            rec = ensure_current()
            if rec is None and order and idx > 0:
                rec = by_name[order[idx - 1]]
            if rec is None:
                continue
            rec.measurements.append(
                MeasureRec(
                    op=mm.group(1),
                    target=mm.group(2),
                    expected=mm.group(3),
                    actual=mm.group(4),
                    glitches=int(mm.group(5)),
                    status=mm.group(6),
                    t_ns=int(mm.group(7)),
                )
            )
            continue
        fm = _FAIL.search(line)
        if fm:
            rec = ensure_current()
            if rec is None and order and idx > 0:
                # Raised after the last flow finished (finish rules such as
                # no_checks): it belongs to that last flow, not to nobody.
                rec = by_name[order[idx - 1]]
            if rec is None or rec.fail_line is not None:
                continue
            rec.status = "FAIL"
            line = fm.group(1)
            rec.fail_line = line
            ns = _FAIL_NS.search(line)
            if ns:
                rec.fail_ns = int(ns.group(1))
            mon = _MON.search(line)
            if mon:
                rec.monitor = (mon.group(1) or mon.group(2)).rstrip(":")
            seed = _SEED.search(line)
            if seed:
                rec.seed = int(seed.group(1))
            continue
    return results


def _is_windows() -> bool:
    import os

    return os.name == "nt"


def _env() -> dict[str, str]:
    import os

    env = dict(os.environ)
    if not env.get("HOME") and not _is_windows():
        home = os.path.expanduser("~")
        if home and home != "~":
            env["HOME"] = home
    py = str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"] = py + os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else py
    return env


def _default_runner(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(_repo_root()),
        env=_env(),
        check=False,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _annotate(results: list[FlowResult], repro: str, generics: dict[str, str], profile: str | None) -> None:
    for rec in results:
        rec.reproducer = repro
        rec.generics = dict(generics)
        rec.profile = profile
        if rec.seed is None and "g_SEED" in generics:
            try:
                rec.seed = int(generics["g_SEED"])
            except ValueError:
                pass


def _extract_compile_error(workdir: Path, sim: str, out: str, src: list[str] | None) -> tuple[str, dict]:
    import json
    from tbf.compile_diag import CompileReport, parse_compile_output

    clog = workdir / "compile.log"
    clog_str = str(clog) if clog.is_file() else None
    sfile = workdir / "tbf_summary.json"
    if sfile.is_file():
        try:
            sdata = json.loads(sfile.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            sdata = None
        if isinstance(sdata, dict):
            cd = sdata.get("compile_diagnostics")
            if isinstance(cd, dict) and cd.get("diagnostics"):
                if clog_str and not cd.get("compile_log"):
                    cd = dict(cd)
                    cd["compile_log"] = clog_str
                return CompileReport.from_dict(cd).summary_line(), cd

    raw = clog.read_text(encoding="utf-8", errors="replace") if clog.is_file() else out
    report = parse_compile_output(raw, sim=sim, sources=src, compile_log=clog_str)
    return report.summary_line(), report.to_dict()


def _invoke(
    flows: list[Flow],
    tb: str,
    sim: str,
    workdir: Path,
    generics: dict[str, str],
    runner: RunnerFn,
    tag: str,
    src: list[str] | None = None,
    verbose: bool = False,
) -> tuple[list[FlowResult], str, str]:
    workdir.mkdir(parents=True, exist_ok=True)
    script_path = (workdir / f"{tag}.script").resolve()
    script_path.write_text(compile_flows(flows), encoding="utf-8")
    cmd = [
        sys.executable,
        "-m",
        "tbf",
        "run",
        tb,
        "--sim",
        sim,
        "--workdir",
        str(workdir),
        "-g",
        f"g_SCRIPT={script_path}",
    ]
    if verbose:
        cmd.append("-v")
    for key, val in generics.items():
        cmd.extend(["-g", f"{key}={val}"])
    for item in src or []:
        cmd.extend(["--src", str(item)])
    _rc, out = runner(cmd)
    if verbose and out:
        sys.stderr.write(out if out.endswith("\n") else out + "\n")
    out = attach_sim_logs(out, workdir)
    parsed = parse_run(out, flows)
    repro = " ".join(cmd)
    is_compile_err = _rc == 2 or (
        _rc != 0
        and not any(_started(r) for r in parsed)
        and (
            (workdir / "compile.log").is_file()
            or "tbf elab cache failed" in out
            or "** Error:" in out
            or ":error:" in out.lower()
        )
    )
    if is_compile_err:
        summary_line, cd_dict = _extract_compile_error(workdir, sim, out, src)
        for rec in parsed:
            rec.status = "ERROR"
            rec.fail_line = summary_line
            rec.compile_error = cd_dict
    return parsed, out, repro


def _started(rec: FlowResult) -> bool:
    return bool(rec.steps) or rec.fail_line is not None or rec.status in ("PASS", "FAIL", "ERROR")


def run_flows(
    flows: list,
    tb: str,
    sim: str,
    workdir: str | Path,
    generics: dict[str, str] | None = None,
    profile: str | None = None,
    isolate: bool = True,
    runner: RunnerFn | None = None,
    src: list[str] | None = None,
    verbose: bool = False,
) -> list[FlowResult]:
    gens = {str(k): str(v) for k, v in (generics or {}).items()}
    selected: list[Flow] = []
    for item in flows:
        fl = materialize(item)
        if profile is None or fl.profiles is None or profile in fl.profiles:
            selected.append(fl)
    root = Path(workdir)
    invoke = runner or _default_runner
    warm, _out, repro = _invoke(selected, tb, sim, root / "warm", gens, invoke, "warm", src, verbose=verbose)
    checks = {fl.name: fl.post_checks for fl in selected}
    for rec in warm:
        if rec.status == "PASS":
            apply_post_checks(rec, checks.get(rec.name, []))
    _annotate(warm, repro, gens, profile)

    if any(r.compile_error is not None for r in warm):
        return warm

    warm_failed = any(r.status != "PASS" for r in warm)
    if not isolate or not warm_failed:
        return warm

    merged: list[FlowResult] = []
    for fl, rec in zip(selected, warm):
        if rec.status == "PASS":
            merged.append(rec)
            continue
        alone_dir = root / "iso" / fl.name
        alone, _o, alone_repro = _invoke([fl], tb, sim, alone_dir, gens, invoke, "iso", src, verbose=verbose)
        one = alone[0]
        if one.status == "PASS":
            apply_post_checks(one, fl.post_checks)
        _annotate([one], alone_repro, gens, profile)
        if rec.status == "FAIL" and _started(rec) and one.status == "PASS":
            one.status = "LEAK"
            one.fail_line = rec.fail_line
            one.fail_ns = rec.fail_ns
            one.monitor = rec.monitor
            one.active_step = rec.active_step or one.active_step
            one.seed = rec.seed if rec.seed is not None else one.seed
        elif one.status == "NOT_RUN":
            one.status = "FAIL" if rec.fail_line else "NOT_RUN"
            one.fail_line = one.fail_line or rec.fail_line
            one.fail_ns = one.fail_ns if one.fail_ns is not None else rec.fail_ns
            one.monitor = one.monitor or rec.monitor
            one.active_step = one.active_step or rec.active_step
        merged.append(one)
    return merged
