"""Optional Forkline-native workflow adapters (CoW what-if, fuzz, mutate, fault).

These helpers wrap Forkline's native in-process CoW engines (``forkline why``,
``forkline fuzz``, ``forkline mutate``, and ``forkline fault``) while reusing
TBF's source discovery and ``tbf`` library staging. They are strictly optional
and never affect the four reference simulators (GHDL, NVC, Fork-NVC, Questa).
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from tbf_cosim.sims import (
    FORKLINE_DEFAULT_STOP,
    FORKLINE_MISSING,
    ForklineSim,
    default_tbf_sources,
    resolve_hal_kind,
)

__all__ = [
    "ForklineNativeResult",
    "build_fault_cmd",
    "build_fuzz_cmd",
    "build_mutate_cmd",
    "build_why_cmd",
    "parse_json_output",
    "run_forkline_fault",
    "run_forkline_fuzz",
    "run_forkline_mutate",
    "run_forkline_why",
]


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


def _resolve_sources(tb: str, src: list[str] | None) -> list[str]:
    if src:
        return [str(Path(item).resolve()) for item in src]
    from tbf.sources import tb_sources

    return [str(Path(item).resolve()) for item in tb_sources(tb)]


def _stage_for_forkline(
    sim: ForklineSim,
    workdir: Path,
    sources: list[str],
    *,
    accel: str = "auto",
) -> tuple[list[str], list[str]]:
    hal_kind, _warn = resolve_hal_kind("forkline", accel, sim.binary)
    tbf_srcs = default_tbf_sources(hal=hal_kind)
    return sim.stage_sources(str(workdir), tbf_srcs, sources)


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
    # Simulation stdout (e.g. TBF banners) may precede the final JSON object.
    start = stripped.rfind("\n{")
    if start >= 0:
        candidate = stripped[start + 1 :]
    else:
        brace = stripped.find("{")
        if brace < 0:
            return None
        candidate = stripped[brace:]
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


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
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline why --json`` with staged ``tbf`` library."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel)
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
    emit_tb: str | Path | None = None,
    emit_wave: str | Path | None = None,
    cov_out: str | Path | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline fuzz --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel)
    argv = [sim.binary, "fuzz", "--top", top, "--budget", budget]
    if iters is not None:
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
    max_mutants: int | None = None,
    min_score: float | None = None,
    jobs: int | None = None,
    file_filter: str | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline mutate --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel)
    argv = [sim.binary, "mutate", "--top", tb, "--stop", stop or "100us"]
    if dut:
        argv.extend(["--dut", dut])
    if elim_equiv:
        argv.extend(["--elim-equiv", elim_equiv])
    if max_mutants is not None:
        argv.extend(["--max-mutants", str(int(max_mutants))])
    if min_score is not None:
        argv.extend(["--min-score", str(min_score)])
    if jobs is not None:
        argv.extend(["--jobs", str(int(jobs))])
    if file_filter:
        argv.extend(["--file", file_filter])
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
    at: str | None = None,
    stop: str | None = None,
    model: str = "seu",
    detect: str | None = None,
    coi_prune: bool = True,
    jobs: int | None = None,
    accel: str = "auto",
) -> list[str]:
    """Build argv for ``forkline fault --json``."""
    libs, files = _stage_for_forkline(sim, workdir, sources, accel=accel)
    argv = [sim.binary, "fault", "--top", tb, "--model", model, "--stop", stop or "100us"]
    if scope:
        argv.extend(["--scope", scope])
    if include:
        argv.extend(["--include", include])
    if at:
        argv.extend(["--at", at])
    if detect:
        argv.extend(["--detect", detect])
    if coi_prune:
        argv.append("--coi-prune")
    if jobs is not None:
        argv.extend(["-j", str(int(jobs))])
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


def run_forkline_why(
    tb: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's CoW counterfactual root-cause / what-if engine."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    argv = build_why_cmd(sim, tb, wd, _resolve_sources(tb, src), **kwargs)
    return _exec_native("why", argv, wd, timeout=timeout, runner=runner)


def run_forkline_fuzz(
    top: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's CoW coverage-guided RTL fuzzer + auto-shrinker."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    argv = build_fuzz_cmd(sim, top, wd, _resolve_sources(top, src), **kwargs)
    return _exec_native("fuzz", argv, wd, timeout=timeout, runner=runner)


def run_forkline_mutate(
    tb: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's parallel formal-aware mutation testing campaign."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    argv = build_mutate_cmd(sim, tb, wd, _resolve_sources(tb, src), **kwargs)
    return _exec_native("mutate", argv, wd, timeout=timeout, runner=runner)


def run_forkline_fault(
    tb: str,
    workdir: str | Path,
    *,
    src: list[str] | None = None,
    binary: str | None = None,
    runner: Callable[[list[str], Path], tuple[int, str, str]] | None = None,
    timeout: float | None = 300.0,
    **kwargs: Any,
) -> ForklineNativeResult:
    """Run Forkline's parallel CoW timeline fault-injection campaign."""
    sim = ForklineSim(binary=binary) if runner is not None else _require_sim(binary)
    wd = Path(workdir).resolve()
    argv = build_fault_cmd(sim, tb, wd, _resolve_sources(tb, src), **kwargs)
    return _exec_native("fault", argv, wd, timeout=timeout, runner=runner)
