"""Optional Forkline-native workflow adapters (CoW what-if, fuzz, mutate, fault, cdc, chaos, slice).

These helpers wrap Forkline's native in-process CoW and static engines
(``forkline why``, ``forkline fuzz``, ``forkline mutate``, ``forkline fault``,
``forkline cdc``, ``forkline chaos``, and ``forkline slice``) while reusing
TBF's DAG/workspace discovery, custom libraries, and ``tbf`` library staging.
They are strictly optional and never affect the four reference simulators
(GHDL, NVC, Fork-NVC, Questa).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from tbf_cosim.sims import (
    FORKLINE_DEFAULT_STOP,
    FORKLINE_MISSING,
    ForklineSim,
    default_tbf_sources,
    resolve_hal_kind,
)

__all__ = [
    "ForklineNativeResult",
    "available_smt_solvers",
    "build_cdc_cmd",
    "build_chaos_cmd",
    "build_close_cmd",
    "build_diff_cmd",
    "build_eq_cmd",
    "build_fault_cmd",
    "build_fix_cmd",
    "build_formal_cmd",
    "build_fuzz_cmd",
    "build_hw_replay_cmd",
    "build_mine_cmd",
    "build_mutate_cmd",
    "build_slice_cmd",
    "build_tree_cmd",
    "build_why_cmd",
    "emit_forkline_compile_error",
    "find_smt_solver",
    "parse_json_output",
    "run_forkline_cdc",
    "run_forkline_chaos",
    "run_forkline_close",
    "run_forkline_diff",
    "run_forkline_eq",
    "run_forkline_fault",
    "run_forkline_fix",
    "run_forkline_formal",
    "run_forkline_fuzz",
    "run_forkline_hw_replay",
    "run_forkline_mine",
    "run_forkline_mutate",
    "run_forkline_slice",
    "run_forkline_tree",
    "run_forkline_why",
    "why_payload_to_cone",
    "why_payload_to_counterfactual",
]

_SMT_SOLVERS = ("z3", "bitwuzla", "cvc5")


def available_smt_solvers() -> dict[str, str]:
    """Return executable paths (or empty string) for supported SMT solvers."""
    return {name: shutil.which(name) or "" for name in _SMT_SOLVERS}


def find_smt_solver(preferred: str | None = None) -> tuple[str | None, str | None]:
    """Resolve ``(solver_name, binary_path)`` or ``(None, None)`` when unavailable."""
    pref = (preferred or "").strip()
    if pref and pref.lower() != "auto":
        hit = shutil.which(pref)
        if not hit:
            cand = Path(pref)
            if cand.is_file() and os.access(cand, os.X_OK):
                hit = str(cand)
        if hit:
            stem = Path(hit).name.lower()
            name = next((s for s in _SMT_SOLVERS if s in stem), pref)
            return name, hit
        return None, None
    env_solver = os.environ.get("TBF_SMT_SOLVER", "").strip()
    if env_solver and env_solver.lower() != "auto":
        return find_smt_solver(env_solver)
    solvers = available_smt_solvers()
    for name in _SMT_SOLVERS:
        if solvers.get(name):
            return name, solvers[name]
    return None, None


@dataclass
class ForklineNativeResult:
    """Structured result from a native ``forkline`` subcommand."""

    subcommand: str
    argv: list[str]
    returncode: int
    payload: dict[str, Any] | None
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and self.payload is not None


def _generic_flags(generics: dict[str, object] | Sequence[str] | None) -> list[str]:
    if not generics:
        return []
    if isinstance(generics, dict):
        return [f"-g{k}={v}" for k, v in generics.items()]
    out: list[str] = []
    for item in generics:
        txt = str(item).strip()
        if not txt:
            continue
        out.append(txt if txt.startswith("-g") else f"-g{txt}")
    return out


def _resolve_sources_and_libs(
    tb: str,
    src: list[str] | None,
    *,
    start_cwd: Path | None = None,
) -> tuple[str, list[str], list[tuple[str, str]]]:
    """Resolve ``(top_entity, work_sources, extra_libs)`` using TBF's workspace/DAG logic."""
    from tbf.cli import _split_vunit_compat_sources
    from tbf.osvvm import find_osvvm_dir, osvvm_sources, uses_osvvm
    from tbf.sources import tb_dag
    from tbf.workspace import entity_in_file, load_workspace_config

    top = str(tb or "")
    extra_libs: list[tuple[str, str]] = []
    if src:
        resolved = [str(Path(item).resolve()) for item in src]
        if top.lower().endswith((".vhd", ".vhdl")) or "/" in top or "\\" in top:
            p_tb = Path(top)
            if p_tb.is_file():
                resolved_tb = str(p_tb.resolve())
                if resolved_tb not in resolved:
                    resolved.append(resolved_tb)
                top = entity_in_file(p_tb) or p_tb.stem
            else:
                top = p_tb.stem
        work_sources, extra_libs = _split_vunit_compat_sources(resolved)
    else:
        dag = tb_dag(top, start_cwd=start_cwd)
        top = dag.top
        work_sources, vunit_libs = _split_vunit_compat_sources(dag.work_sources)
        extra_libs = list(dag.lib_sources)
        seen = set(extra_libs)
        for item in vunit_libs:
            if item not in seen:
                seen.add(item)
                extra_libs.append(item)

    all_srcs = [*work_sources, *(s for _lib, s in extra_libs)]
    if uses_osvvm(all_srcs) and not any(ln.lower() == "osvvm" for ln, _s in extra_libs):
        ws_cfg = load_workspace_config(start_cwd)
        ov_dir = find_osvvm_dir(ws_cfg, start_cwd=start_cwd)
        if ov_dir is not None:
            for ov_src in osvvm_sources(ov_dir):
                extra_libs.append(("osvvm", str(ov_src)))

    return top, work_sources, extra_libs


def _resolve_sources(tb: str, src: list[str] | None) -> list[str]:
    _top, work_sources, _libs = _resolve_sources_and_libs(tb, src)
    return work_sources


def _stage_for_forkline(
    sim: ForklineSim,
    workdir: Path,
    sources: list[str],
    *,
    accel: str = "auto",
    extra_libs: Sequence[tuple[str, str]] | None = None,
) -> tuple[list[str], list[str]]:
    hal_kind, _warn = resolve_hal_kind("forkline", accel, sim.binary)
    tbf_srcs = default_tbf_sources(hal=hal_kind)
    return sim.stage_sources(str(workdir), tbf_srcs, sources, extra_libs=extra_libs)


def parse_json_output(text: str) -> dict[str, Any] | None:
    """Extract the final JSON object emitted by ``forkline <subcmd> --json``."""
    stripped = (text or "").strip()
    if not stripped:
        return None
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    # Fast path: scan line-start '{' positions from last to first.
    idx = len(stripped)
    while idx > 0:
        nl = stripped.rfind("\n{", 0, idx)
        if nl >= 0:
            pos = nl + 1
        elif stripped.startswith("{"):
            pos = 0
        else:
            break
        try:
            parsed = json.loads(stripped[pos:])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
        if pos == 0:
            break
        idx = nl
    # Fallback: tolerate inline prefixes, nested objects, and trailing non-JSON text.
    decoder = json.JSONDecoder()
    best: dict[str, Any] | None = None
    best_end = -1
    scan = 0
    while True:
        brace = stripped.find("{", scan)
        if brace < 0:
            break
        try:
            obj, end = decoder.raw_decode(stripped, brace)
        except json.JSONDecodeError:
            scan = brace + 1
            continue
        if isinstance(obj, dict):
            if end == len(stripped):
                return obj
            if end >= best_end:
                best = obj
                best_end = end
        scan = end
    return best


def why_payload_to_cone(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """Convert ``forkline why --json`` causes into a normalized TBF ``causal_cone`` dict."""
    if not isinstance(payload, dict):
        return None
    causes = payload.get("causes")
    if not isinstance(causes, list) or not causes:
        return None
    events: list[dict[str, Any]] = []
    for cause in causes[:16]:
        if not isinstance(cause, dict):
            continue
        sig = str(cause.get("signal") or "").strip()
        if not sig:
            continue
        time_fs = int(cause.get("time_fs") or 0)
        events.append(
            {
                "signal": sig,
                "process": str(cause.get("kind") or "forkline_why"),
                "file": str(cause.get("file") or ""),
                "line": int(cause.get("line") or 0),
                "old": str(cause.get("counterfactual_val") or ""),
                "new": str(cause.get("original_val") or ""),
                "time_fs": time_fs,
                "time_ps": time_fs // 1000,
                "delta": 0,
            }
        )
    if not events:
        return None
    return {
        "signal": events[0]["signal"],
        "depth": len(events),
        "events": events,
    }


def why_payload_to_counterfactual(payload: dict[str, Any]) -> dict[str, Any]:
    """Convert ``forkline why --json`` payload into a compact ``tbf_summary.counterfactual`` dict."""
    causes = payload.get("causes")
    first = causes[0] if isinstance(causes, list) and causes and isinstance(causes[0], dict) else {}
    explicit_proven = payload.get("proven")
    if isinstance(explicit_proven, bool):
        proven = explicit_proven
    else:
        proven = bool(payload.get("root_cause") or first)
    fail_ns = payload.get("fail_time_ns")
    sig = first.get("signal") or payload.get("root_cause")
    kind = first.get("kind")
    val = first.get("counterfactual_val")
    if proven and sig:
        at = f" @{fail_ns}ns" if isinstance(fail_ns, int) else ""
        if val is not None:
            line = f"PROVEN TRIGGER: forcing {sig}={val}{at} flips FAIL->PASS"
        else:
            line = f"PROVEN TRIGGER: counterfactual intervention on {sig}{at} flips FAIL->PASS"
    else:
        line = "NO TRIGGER: no single counterfactual intervention flipped FAIL->PASS"
    return {
        "proven": proven,
        "trigger": str(sig) if sig else None,
        "kind": str(kind) if kind else None,
        "fail_ns": fail_ns if isinstance(fail_ns, int) else None,
        "line": line,
        "mode": "forkline_cow",
        "forkline": payload,
    }


def build_why_cmd(
    sim: ForklineSim,
    tb: str,
    workdir: Path,
    sources: list[str],
    *,
    stop: str | None = None,
    scope: str | None = None,
    sig: str | None = None,
    window: str | None = None,
    max_trials: int | None = None,
    whatif: list[str] | None = None,
    emit_wave: str | Path | None = None,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline why --json`` with staged ``tbf`` library."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [sim.binary, "why", "--top", tb, "--stop", stop or sim.stop or FORKLINE_DEFAULT_STOP]
    if scope:
        argv.extend(["--scope", scope])
    if sig:
        argv.extend(["--sig", sig])
    if window:
        argv.extend(["--window", window])
    if max_trials is not None:
        argv.extend(["--max-trials", str(int(max_trials))])
    for spec in whatif or []:
        argv.extend(["--whatif", spec])
    if emit_wave is not None:
        argv.extend(["--emit-wave", str(emit_wave)])
    argv.extend(_generic_flags(generics))
    argv.append("--json")
    argv.extend(libs)
    argv.extend(files)
    return argv


def build_fuzz_cmd(
    sim: ForklineSim,
    top: str,
    workdir: Path,
    sources: list[str],
    *,
    budget: str = "5s",
    iters: int | None = None,
    jobs: int | None = None,
    seed: int | None = None,
    clock: str | None = None,
    reset: str | None = None,
    xguard: bool = False,
    concolic: str | None = None,
    target: str | None = None,
    pin: list[str] | None = None,
    clock_period: str | None = None,
    reset_cycles: int | None = None,
    keep_going: bool = False,
    no_shrink: bool = False,
    emit_tb: str | Path | None = None,
    emit_wave: str | Path | None = None,
    cov_out: str | Path | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline fuzz --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [sim.binary, "fuzz", "--top", top, "--budget", budget]
    if iters is not None and int(iters) > 0:
        argv.extend(["--iters", str(int(iters))])
    if jobs is not None:
        argv.extend(["--jobs", str(int(jobs))])
    if seed is not None:
        argv.extend(["--seed", str(int(seed))])
    if clock:
        argv.extend(["--clock", clock])
    if reset:
        argv.extend(["--reset", reset])
    if xguard:
        argv.append("--xguard")
    if concolic:
        argv.extend(["--concolic", concolic])
    if target:
        argv.extend(["--target", target])
    for p in pin or []:
        argv.extend(["--pin", p])
    if clock_period:
        argv.extend(["--clock-period", clock_period])
    if reset_cycles is not None:
        argv.extend(["--reset-cycles", str(int(reset_cycles))])
    if keep_going:
        argv.append("--keep-going")
    if no_shrink:
        argv.append("--no-shrink")
    if emit_tb is not None:
        argv.extend(["--emit-tb", str(emit_tb)])
    if emit_wave is not None:
        argv.extend(["--emit-wave", str(emit_wave)])
    if cov_out is not None:
        argv.extend(["--cov", str(cov_out)])
    argv.append("--json")
    argv.extend(libs)
    argv.extend(files)
    return argv


def build_mutate_cmd(
    sim: ForklineSim,
    tb: str,
    workdir: Path,
    sources: list[str],
    *,
    dut: str | None = None,
    stop: str | None = None,
    elim_equiv: str | None = None,
    eq_cycles: int | None = None,
    eq_bounded: bool = False,
    max_mutants: int | None = None,
    min_score: float | None = None,
    jobs: int | None = None,
    file_filter: str | None = None,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline mutate --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [sim.binary, "mutate", "--top", tb, "--stop", stop or "100us"]
    if dut:
        argv.extend(["--dut", dut])
    if elim_equiv:
        argv.extend(["--elim-equiv", elim_equiv])
    if eq_cycles is not None:
        argv.extend(["--eq-cycles", str(int(eq_cycles))])
    if eq_bounded:
        argv.append("--eq-bounded")
    if max_mutants is not None:
        argv.extend(["--max-mutants", str(int(max_mutants))])
    if min_score is not None:
        argv.extend(["--min-score", str(min_score)])
    if jobs is not None:
        argv.extend(["--jobs", str(int(jobs))])
    if file_filter:
        argv.extend(["--file", file_filter])
    argv.extend(_generic_flags(generics))
    argv.append("--json")
    argv.extend(libs)
    argv.extend(files)
    return argv


def build_fault_cmd(
    sim: ForklineSim,
    tb: str,
    workdir: Path,
    sources: list[str],
    *,
    scope: str | None = None,
    include: str | None = None,
    exclude: str | None = None,
    at: str | None = None,
    stop: str | None = None,
    model: str = "seu",
    detect: str | None = None,
    out_substr: str | None = None,
    coi_prune: bool = True,
    force: bool = False,
    seed: int | None = None,
    jobs: int | None = None,
    manifest_out: str | Path | None = None,
    csv_out: str | Path | None = None,
    html_out: str | Path | None = None,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline fault --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [sim.binary, "fault", "--top", tb, "--model", model, "--stop", stop or "100us"]
    if scope:
        argv.extend(["--scope", scope])
    if include:
        argv.extend(["--include", include])
    if exclude:
        argv.extend(["--exclude", exclude])
    if at:
        argv.extend(["--at", at])
    if detect:
        argv.extend(["--detect", detect])
    if out_substr:
        argv.extend(["--out", out_substr])
    if coi_prune:
        argv.append("--coi-prune")
    if force:
        argv.append("--force")
    if seed is not None:
        argv.extend(["--seed", str(int(seed))])
    if jobs is not None:
        argv.extend(["-j", str(int(jobs))])
    if manifest_out is not None:
        argv.extend(["--manifest-out", str(manifest_out)])
    if csv_out is not None:
        argv.extend(["--csv", str(csv_out)])
    if html_out is not None:
        argv.extend(["--html", str(html_out)])
    argv.extend(_generic_flags(generics))
    argv.append("--json")
    argv.extend(libs)
    argv.extend(files)
    return argv


def build_cdc_cmd(
    sim: ForklineSim,
    top: str,
    workdir: Path,
    sources: list[str],
    *,
    related_clocks: list[str] | None = None,
    sdc: str | Path | None = None,
    waive: list[str] | None = None,
    async_inputs: bool = False,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline cdc --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [sim.binary, "cdc", "--top", top]
    for rc in related_clocks or []:
        argv.extend(["--related-clocks", rc])
    if sdc is not None:
        argv.extend(["--sdc", str(sdc)])
    for w in waive or []:
        argv.extend(["--waive", w])
    if async_inputs:
        argv.append("--async-inputs")
    argv.extend(_generic_flags(generics))
    argv.append("--json")
    argv.extend(libs)
    argv.extend(files)
    return argv


def build_chaos_cmd(
    sim: ForklineSim,
    tb: str,
    workdir: Path,
    sources: list[str],
    *,
    scope: str | None = None,
    at: str | None = None,
    stop: str | None = None,
    xprop: bool = True,
    rdw: bool = False,
    seeds: int | None = None,
    qual: list[str] | None = None,
    observe: str | None = None,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline chaos --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [sim.binary, "chaos", "--top", tb, "--stop", stop or "100us"]
    if scope:
        argv.extend(["--scope", scope])
    if at:
        argv.extend(["--at", at])
    if xprop:
        argv.append("--xprop")
    if rdw:
        argv.append("--rdw")
    if seeds is not None:
        argv.extend(["--seeds", str(int(seeds))])
    for q in qual or []:
        argv.extend(["--qual", q])
    if observe:
        argv.extend(["--observe", observe])
    argv.extend(_generic_flags(generics))
    argv.append("--json")
    argv.extend(libs)
    argv.extend(files)
    return argv


def build_slice_cmd(
    sim: ForklineSim,
    tb: str,
    workdir: Path,
    sources: list[str],
    *,
    sig: str,
    at: str | None = None,
    stop: str | None = None,
    depth: int | None = None,
    inject: str | None = None,
    bit: int | None = None,
    at_inject: str | None = None,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline slice --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [sim.binary, "slice", "--top", tb, "--sig", sig, "--stop", stop or "100us"]
    if at:
        argv.extend(["--at", at])
    if depth is not None:
        argv.extend(["--depth", str(int(depth))])
    if inject:
        argv.extend(["--inject", inject])
        if bit is not None:
            argv.extend(["--bit", str(int(bit))])
        if at_inject:
            argv.extend(["--at-inject", at_inject])
    argv.extend(_generic_flags(generics))
    argv.append("--json")
    argv.extend(libs)
    argv.extend(files)
    return argv


def _exec_native(
    subcommand: str,
    argv: list[str],
    workdir: Path,
    *,
    timeout: float | None = 300.0,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
) -> ForklineNativeResult:
    workdir.mkdir(parents=True, exist_ok=True)
    if runner is not None:
        rc, out, err = runner(argv, workdir)
    else:
        proc = subprocess.run(
            argv,
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        rc, out, err = proc.returncode, proc.stdout or "", proc.stderr or ""
    return ForklineNativeResult(
        subcommand=subcommand,
        argv=argv,
        returncode=rc,
        payload=parse_json_output(out),
        stdout=out,
        stderr=err,
    )


def _require_sim(binary: str | None = None) -> ForklineSim:
    sim = ForklineSim(binary=binary)
    if not sim.available():
        raise FileNotFoundError(FORKLINE_MISSING)
    return sim


def _prepare_native_args(
    tb: str,
    src: list[str] | None,
    extra_libs: Sequence[tuple[str, str]] | None,
    start_cwd: Path | None,
) -> tuple[str, list[str], Sequence[tuple[str, str]]]:
    top, work_srcs, auto_libs = _resolve_sources_and_libs(tb, src, start_cwd=start_cwd)
    merged_libs = list(extra_libs) if extra_libs is not None else auto_libs
    return top, work_srcs, merged_libs


def run_forkline_why(
    tb: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's CoW counterfactual root-cause / what-if engine."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    top, work_srcs, libs = _prepare_native_args(tb, src, extra_libs, start_cwd)
    argv = build_why_cmd(sim, top, wd, work_srcs, extra_libs=libs, **kwargs)
    return _exec_native("why", argv, wd, timeout=timeout, runner=runner)


def run_forkline_fuzz(
    top: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's CoW coverage-guided RTL fuzzer + auto-shrinker."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    resolved_top, work_srcs, libs = _prepare_native_args(top, src, extra_libs, start_cwd)
    argv = build_fuzz_cmd(sim, resolved_top, wd, work_srcs, extra_libs=libs, **kwargs)
    return _exec_native("fuzz", argv, wd, timeout=timeout, runner=runner)


def run_forkline_mutate(
    tb: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's parallel formal-aware mutation testing campaign."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    top, work_srcs, libs = _prepare_native_args(tb, src, extra_libs, start_cwd)
    argv = build_mutate_cmd(sim, top, wd, work_srcs, extra_libs=libs, **kwargs)
    return _exec_native("mutate", argv, wd, timeout=timeout, runner=runner)


def run_forkline_fault(
    tb: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's parallel CoW timeline fault-injection campaign."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    top, work_srcs, libs = _prepare_native_args(tb, src, extra_libs, start_cwd)
    argv = build_fault_cmd(sim, top, wd, work_srcs, extra_libs=libs, **kwargs)
    return _exec_native("fault", argv, wd, timeout=timeout, runner=runner)


def run_forkline_cdc(
    top: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's static Clock-Domain-Crossing & async-reset glitch analyzer."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    resolved_top, work_srcs, libs = _prepare_native_args(top, src, extra_libs, start_cwd)
    argv = build_cdc_cmd(sim, resolved_top, wd, work_srcs, extra_libs=libs, **kwargs)
    return _exec_native("cdc", argv, wd, timeout=timeout, runner=runner)


def run_forkline_chaos(
    tb: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's CoW power-up randomization, X-prop & BRAM RDW engine."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    top, work_srcs, libs = _prepare_native_args(tb, src, extra_libs, start_cwd)
    argv = build_chaos_cmd(sim, top, wd, work_srcs, extra_libs=libs, **kwargs)
    return _exec_native("chaos", argv, wd, timeout=timeout, runner=runner)


def run_forkline_slice(
    tb: str,
    workdir: str | Path,
    *,
    sig: str,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's dynamic backward causal slice for a signal."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    top, work_srcs, libs = _prepare_native_args(tb, src, extra_libs, start_cwd)
    argv = build_slice_cmd(sim, top, wd, work_srcs, sig=sig, extra_libs=libs, **kwargs)
    return _exec_native("slice", argv, wd, timeout=timeout, runner=runner)


def build_tree_cmd(
    sim: ForklineSim,
    top: str,
    workdir: Path,
    sources: list[str],
    *,
    arch: str | None = None,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline static-model --top <top>`` (full JSON hierarchy)."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [sim.binary, "static-model", "--top", top]
    if arch:
        argv.extend(["--arch", arch])
    argv.extend(_generic_flags(generics))
    argv.extend(libs)
    argv.extend(files)
    return argv


def run_forkline_tree(
    top: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Elaborate and return Forkline's static hierarchy & signal JSON model."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    resolved_top, work_srcs, libs = _prepare_native_args(top, src, extra_libs, start_cwd)
    argv = build_tree_cmd(sim, resolved_top, wd, work_srcs, extra_libs=libs, **kwargs)
    return _exec_native("tree", argv, wd, timeout=timeout, runner=runner)


def build_diff_cmd(
    sim: ForklineSim,
    tb: str,
    workdir: Path,
    sources: list[str],
    *,
    inject: str,
    at: str,
    stop: str | None = None,
    bit: int | None = None,
    sig: str | None = None,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline diff --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [
        sim.binary,
        "diff",
        "--top",
        tb,
        "--inject",
        inject,
        "--at",
        at,
        "--stop",
        stop or "100us",
    ]
    if bit is not None:
        argv.extend(["--bit", str(int(bit))])
    if sig:
        argv.extend(["--sig", sig])
    argv.extend(_generic_flags(generics))
    argv.append("--json")
    argv.extend(libs)
    argv.extend(files)
    return argv


def run_forkline_diff(
    tb: str,
    workdir: str | Path,
    *,
    inject: str,
    at: str,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's golden-vs-faulty lockstep CoW timeline diff."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    top, work_srcs, libs = _prepare_native_args(tb, src, extra_libs, start_cwd)
    argv = build_diff_cmd(sim, top, wd, work_srcs, inject=inject, at=at, extra_libs=libs, **kwargs)
    return _exec_native("diff", argv, wd, timeout=timeout, runner=runner)


def build_fix_cmd(
    sim: ForklineSim,
    top: str,
    workdir: Path,
    sources: list[str],
    *,
    stop: str | None = None,
    scope: str | None = None,
    file_filter: str | None = None,
    psl: bool = False,
    prove: bool = False,
    solver: str | None = None,
    cycles: int | None = None,
    max_candidates: int | None = None,
    find_all: bool = False,
    apply: bool = False,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline fix --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [sim.binary, "fix", "--top", top]
    if stop:
        argv.extend(["--stop", stop])
    if scope:
        argv.extend(["--scope", scope])
    if file_filter:
        argv.extend(["--file", file_filter])
    if psl:
        argv.append("--psl")
    if prove:
        argv.append("--prove")
    if solver:
        argv.extend(["--solve", solver])
    if cycles is not None:
        argv.extend(["--cycles", str(int(cycles))])
    if max_candidates is not None:
        argv.extend(["--max-candidates", str(int(max_candidates))])
    if find_all:
        argv.append("--all")
    if apply:
        argv.append("--apply")
    argv.extend(_generic_flags(generics))
    argv.append("--json")
    argv.extend(libs)
    argv.extend(files)
    return argv


def run_forkline_fix(
    top: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's CEGAR automated VHDL repair synthesizer."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    resolved_top, work_srcs, libs = _prepare_native_args(top, src, extra_libs, start_cwd)
    argv = build_fix_cmd(sim, resolved_top, wd, work_srcs, extra_libs=libs, **kwargs)
    return _exec_native("fix", argv, wd, timeout=timeout, runner=runner)


def build_mine_cmd(
    sim: ForklineSim,
    tb: str,
    workdir: Path,
    sources: list[str],
    *,
    scope: str | None = None,
    clock: str | None = None,
    reset: str | None = None,
    start: str | None = None,
    stop: str | None = None,
    rank_mutants: bool = False,
    max_mutants: int | None = None,
    emit_hw_monitor: str | Path | None = None,
    monitor_entity: str | None = None,
    top_n: int | None = None,
    out_json: str | Path | None = None,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline mine --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [sim.binary, "mine", "--top", tb]
    if scope:
        argv.extend(["--scope", scope])
    if clock:
        argv.extend(["--clock", clock])
    if reset:
        argv.extend(["--reset", reset])
    if start:
        argv.extend(["--start", start])
    if stop:
        argv.extend(["--stop", stop])
    if rank_mutants:
        argv.append("--rank-mutants")
    if max_mutants is not None:
        argv.extend(["--max-mutants", str(int(max_mutants))])
    if emit_hw_monitor is not None:
        argv.extend(["--emit-hw-monitor", str(emit_hw_monitor)])
    if monitor_entity:
        argv.extend(["--monitor-entity", monitor_entity])
    if top_n is not None:
        argv.extend(["--top-n", str(int(top_n))])
    if out_json is not None:
        argv.extend(["-o", str(out_json)])
    argv.extend(_generic_flags(generics))
    argv.append("--json")
    argv.extend(libs)
    argv.extend(files)
    return argv


def run_forkline_mine(
    tb: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's dynamic RTL invariant miner and monitor generator."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    top, work_srcs, libs = _prepare_native_args(tb, src, extra_libs, start_cwd)
    argv = build_mine_cmd(sim, top, wd, work_srcs, extra_libs=libs, **kwargs)
    return _exec_native("mine", argv, wd, timeout=timeout, runner=runner)


def build_hw_replay_cmd(
    sim: ForklineSim,
    capture: str | Path,
    workdir: Path,
    sources: list[str] | None = None,
    *,
    top: str | None = None,
    scope: str | None = None,
    tick_ns: int | None = None,
    start: str | None = None,
    skip: int | None = None,
    maps: Sequence[str] | None = None,
    emit_tb: str | Path | None = None,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline hw-replay --json``."""
    argv = [sim.binary, "hw-replay", "--capture", str(capture)]
    if top:
        argv.extend(["--top", top])
    if scope:
        argv.extend(["--scope", scope])
    if tick_ns is not None:
        argv.extend(["--tick-ns", str(int(tick_ns))])
    if start:
        argv.extend(["--start", start])
    if skip is not None:
        argv.extend(["--skip", str(int(skip))])
    for item in maps or []:
        argv.extend(["--map", str(item)])
    if emit_tb is not None:
        argv.extend(["--emit-tb", str(emit_tb)])
    argv.extend(_generic_flags(generics))
    argv.append("--json")
    if sources or extra_libs:
        libs, files = _stage_for_forkline(sim, workdir, list(sources or []), accel=accel, extra_libs=extra_libs)
        argv.extend(libs)
        argv.extend(files)
    return argv


def run_forkline_hw_replay(
    capture: str | Path,
    workdir: str | Path,
    *,
    top: str | None = None,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Replay a VCD/CSV/JSON silicon capture against RTL or emit a VHDL testbench."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    resolved_top = top
    work_srcs: list[str] = []
    libs: Sequence[tuple[str, str]] = list(extra_libs or [])
    if top or src:
        resolved_top, work_srcs, libs = _prepare_native_args(top or "", src, extra_libs, start_cwd)
        if not top:
            resolved_top = None
    argv = build_hw_replay_cmd(
        sim,
        capture,
        wd,
        work_srcs,
        top=resolved_top,
        extra_libs=libs or None,
        **kwargs,
    )
    return _exec_native("hw-replay", argv, wd, timeout=timeout, runner=runner)


def build_formal_cmd(
    sim: ForklineSim,
    top: str,
    workdir: Path,
    sources: list[str],
    *,
    cycles: int | None = None,
    psl: bool = False,
    prove: bool = False,
    from_sim_cycles: int | None = None,
    target: str | None = None,
    clock: str | None = None,
    solver: str | None = None,
    verify_witness: bool = False,
    allow_partial: bool = False,
    smt2_out: str | Path | None = None,
    btor2_out: str | Path | None = None,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline formal --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [sim.binary, "formal", "--top", top]
    if cycles is not None:
        argv.extend(["--cycles", str(int(cycles))])
    if psl:
        argv.append("--psl")
    if prove:
        argv.append("--prove")
    if from_sim_cycles is not None:
        argv.extend(["--from-sim-cycles", str(int(from_sim_cycles))])
    if target:
        argv.extend(["--target", target])
    if clock:
        argv.extend(["--clock", clock])
    if solver:
        argv.extend(["--solve", solver])
    if verify_witness:
        argv.append("--verify-witness")
    if allow_partial:
        argv.append("--allow-partial")
    if smt2_out is not None:
        argv.extend(["-o", str(smt2_out)])
    if btor2_out is not None:
        argv.extend(["--btor2", str(btor2_out)])
    argv.extend(_generic_flags(generics))
    argv.append("--json")
    argv.extend(libs)
    argv.extend(files)
    return argv


def run_forkline_formal(
    top: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's BMC / k-induction / PSL formal verifier."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    resolved_top, work_srcs, libs = _prepare_native_args(top, src, extra_libs, start_cwd)
    argv = build_formal_cmd(sim, resolved_top, wd, work_srcs, extra_libs=libs, **kwargs)
    return _exec_native("formal", argv, wd, timeout=timeout, runner=runner)


def build_eq_cmd(
    sim: ForklineSim,
    ref: str,
    impl: str,
    workdir: Path,
    sources: list[str],
    *,
    ref_arch: str | None = None,
    impl_arch: str | None = None,
    cycles: int | None = None,
    prove: bool = False,
    outputs: Sequence[str] | None = None,
    clock: str | None = None,
    solver: str | None = None,
    no_solve: bool = False,
    smt2_out: str | Path | None = None,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline eq --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [sim.binary, "eq", "--ref", ref, "--impl", impl]
    if ref_arch:
        argv.extend(["--ref-arch", ref_arch])
    if impl_arch:
        argv.extend(["--impl-arch", impl_arch])
    if cycles is not None:
        argv.extend(["--cycles", str(int(cycles))])
    if prove:
        argv.append("--prove")
    for port in outputs or []:
        argv.extend(["--output", str(port)])
    if clock:
        argv.extend(["--clock", clock])
    if no_solve:
        argv.append("--no-solve")
    elif solver:
        argv.extend(["--solve", solver])
    if smt2_out is not None:
        argv.extend(["-o", str(smt2_out)])
    argv.extend(_generic_flags(generics))
    argv.append("--json")
    argv.extend(libs)
    argv.extend(files)
    return argv


def run_forkline_eq(
    ref: str,
    impl: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's formal combinational/sequential equivalence checker."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    resolved_ref, work_srcs, libs = _prepare_native_args(ref, src, extra_libs, start_cwd)
    resolved_impl = impl
    if not src:
        try:
            resolved_impl, impl_srcs, impl_libs = _prepare_native_args(impl, None, extra_libs, start_cwd)
            seen_s = set(work_srcs)
            for s in impl_srcs:
                if s not in seen_s:
                    seen_s.add(s)
                    work_srcs.append(s)
            merged_l = list(libs)
            seen_l = set(merged_l)
            for item in impl_libs:
                if item not in seen_l:
                    seen_l.add(item)
                    merged_l.append(item)
            libs = merged_l
        except Exception:
            pass
    argv = build_eq_cmd(sim, resolved_ref, resolved_impl, wd, work_srcs, extra_libs=libs, **kwargs)
    return _exec_native("eq", argv, wd, timeout=timeout, runner=runner)


def build_close_cmd(
    sim: ForklineSim,
    top: str,
    workdir: Path,
    sources: list[str],
    *,
    cov: str | Path,
    cycles: int | None = None,
    solver: str | None = None,
    out_dir: str | Path | None = None,
    generics: dict[str, object] | Sequence[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline close --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel, extra_libs=extra_libs)
    argv = [sim.binary, "close", "--cov", str(cov), "--top", top]
    if cycles is not None:
        argv.extend(["--cycles", str(int(cycles))])
    if solver:
        argv.extend(["--solve", solver])
    if out_dir is not None:
        argv.extend(["-o", str(out_dir)])
    argv.extend(_generic_flags(generics))
    argv.append("--json")
    argv.extend(libs)
    argv.extend(files)
    return argv


def run_forkline_close(
    top: str,
    workdir: str | Path,
    *,
    cov: str | Path,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's SMT-guided uncovered hole closure engine."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    resolved_top, work_srcs, libs = _prepare_native_args(top, src, extra_libs, start_cwd)
    argv = build_close_cmd(sim, resolved_top, wd, work_srcs, cov=cov, extra_libs=libs, **kwargs)
    return _exec_native("close", argv, wd, timeout=timeout, runner=runner)


def emit_forkline_compile_error(
    cmd_name: str,
    res: ForklineNativeResult,
    *,
    format_name: str | None = "human",
    workdir: str | Path,
    top: str | None = None,
    src: list[str] | None = None,
    extra_libs: Sequence[tuple[str, str]] | None = None,
    start_cwd: Path | None = None,
    accel: str = "auto",
) -> int:
    """Normalize non-JSON Forkline compile/tool errors into structured output and return exit code 2."""
    from tbf._common import emit_format
    from tbf.compile_diag import parse_compile_output

    base_cwd = Path(start_cwd).resolve() if start_cwd else Path.cwd()
    wd_raw = Path(workdir)
    wd = (wd_raw if wd_raw.is_absolute() else (base_cwd / wd_raw)).resolve()
    wd.mkdir(parents=True, exist_ok=True)
    raw_log = "\n".join(part.strip() for part in (res.stderr, res.stdout) if part and part.strip())
    if not raw_log:
        raw_log = f"forkline {cmd_name} exited {res.returncode}"

    src_list = [
        str((Path(s) if Path(s).is_absolute() else (base_cwd / s)).resolve())
        for s in (src or [])
        if s
    ]
    if not src_list:
        for tok in res.argv[1:]:
            if tok.startswith("-"):
                continue
            if tok.lower().endswith((".vhd", ".vhdl")) and "forkline-tbf" not in tok:
                p_tok = Path(tok)
                src_list.append(str((p_tok if p_tok.is_absolute() else (base_cwd / p_tok)).resolve()))

    report = parse_compile_output(
        raw_log,
        sim="forkline",
        command=" ".join(res.argv),
        sources=src_list,
        search_root=base_cwd,
        enrich=True,
    )

    if not any(d.file for d in report.diagnostics) and (top or src_list):
        try:
            sim_chk = ForklineSim()
            if sim_chk.available():
                resolved_top, work_srcs, libs = _prepare_native_args(
                    top or src_list[0],
                    list(src_list) if src_list else None,
                    extra_libs,
                    start_cwd,
                )
                lib_flags, files = _stage_for_forkline(sim_chk, wd, work_srcs, accel=accel, extra_libs=libs)
                chk_argv = [sim_chk.binary, "check"]
                if resolved_top:
                    chk_argv.extend(["--top", resolved_top])
                chk_argv.extend(lib_flags)
                chk_argv.extend(files)
                proc = subprocess.run(
                    chk_argv,
                    cwd=str(wd),
                    capture_output=True,
                    text=True,
                    timeout=15.0,
                )
                chk_raw = "\n".join(p.strip() for p in (proc.stderr, proc.stdout) if p and p.strip())
                if chk_raw:
                    chk_rep = parse_compile_output(
                        chk_raw,
                        sim="forkline",
                        command=" ".join(chk_argv),
                        sources=src_list,
                        search_root=base_cwd,
                        enrich=True,
                    )
                    if any(d.file for d in chk_rep.diagnostics):
                        raw_log = f"{chk_raw}\n{raw_log}".strip()
                        report = chk_rep
                        report.command = " ".join(res.argv)
        except Exception:  # noqa: BLE001
            pass

    clog_path = wd / "compile.log"
    clog_path.write_text(raw_log + "\n", encoding="utf-8")
    report.compile_log = str(clog_path)
    diag_dict = report.to_dict()
    (wd / "tbf_compile_diag.json").write_text(json.dumps(diag_dict, indent=2) + "\n", encoding="utf-8")

    fmt = (format_name or "human").lower()
    if fmt == "json":
        out_payload = {
            "status": "ERROR",
            "command": cmd_name,
            "sim": "forkline",
            "returncode": int(res.returncode),
            "workdir": str(wd),
            "error": report.summary_line(),
            "compile_diagnostics": diag_dict,
        }
        emit_format("json", [report.summary_line()], out_payload)
    elif fmt == "llm":
        llm_lines = [
            f"ERROR {cmd_name} sim=forkline errors={report.total_errors} cascades={report.cascade_count}"
        ]
        prim = report.primary_errors(3)
        for d in prim:
            disp_f = ""
            if d.file:
                p_f = Path(str(d.file))
                try:
                    disp_f = p_f.resolve().relative_to(base_cwd).as_posix()
                except (OSError, ValueError):
                    disp_f = p_f.name if not p_f.parent.name else f"{p_f.parent.name}/{p_f.name}"
            loc = (
                f"{disp_f}:{d.line}:{d.col}"
                if (disp_f and d.line and d.col)
                else (f"{disp_f}:{d.line}" if (disp_f and d.line) else (d.stage or "compile"))
            )
            code_pfx = (
                f"[{d.code}] "
                if (d.code and f"[{d.code}]" not in d.message and f"({d.code})" not in d.message)
                else ""
            )
            row = f"- {loc}: {code_pfx}{d.message}"
            if d.hints:
                row += f" [hint: {d.hints[0]}]"
            llm_lines.append(row[:240])
        if prim and prim[0].snippet:
            target_no = str(prim[0].line or "")
            picked = next(
                (s for s in prim[0].snippet if target_no and s.lstrip().startswith(f"{target_no} |")),
                prim[0].snippet[0],
            )
            llm_lines.append(f"src: {picked[:120]}")
        llm_lines.append(f"compile_log: {clog_path}")
        emit_format("llm", llm_lines[:12], diag_dict)
    else:
        print(f"tbf: {cmd_name}: {report.summary_line()}", file=sys.stderr)
        prim = report.primary_errors(1)
        if prim and prim[0].hints:
            print(f"  hint: {prim[0].hints[0]}", file=sys.stderr)
    return 2


