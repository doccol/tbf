"""Oracle-free metamorphic laws for TBF runs and flows.

A baseline universe U0 is compared to one or more perturbed universes.
The laws assert invariance with no golden reference model: the baseline
run is the only oracle. Absolute timestamps are ignored unless a law
asks for scaled-time comparison.

On Linux fork NVC with TBF_CAP_CKPT, later universes may reuse a
checkpointed parent. Everywhere else the runner falls back to the
ordinary elab cache (and to a fresh run when the cache cannot be used).

``cross-sim`` compares one flow across simulators, or, when only a
testbench name is given, the plain ``tbf run`` event stream
(``equiv=stream``). ``forkline`` is an optional candidate simulator and
is not part of the four-simulator identical-verdict invariant.
"""

from __future__ import annotations

import importlib.util
import re
import inspect
import json
import os
import sys
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from tbf._common import (
    emit_format,
    move_aside,
    parse_generics,
    read_verdict,
    repo_root,
)
from tbf.riggen import RiggenError, apply_clock_overrides, generate, sources
from tbf_flow.runner import Event, FlowResult, parse_run, run_flows

LAWS = (
    "dirty-reset",
    "clock-skew",
    "backpressure",
    "generic-sweep",
    "cross-sim",
    "rtl-vs-synth",
)

# Half-period 9998/10002 ps in tb_de10_eth_top is ±200 ppm of a 20 ns clock.
# riggen's period_ps is the full period, so 19996 / 20004 ps.
ETH_REFCLK_FAST_PS = 19996
ETH_REFCLK_SLOW_PS = 20004
# Prime offset near the handwritten 7 ns ETH_REFCLK phase.
PRIME_PHASE_PS = 7001

RunnerFn = Callable[[list[str]], tuple[int, str]]


@dataclass
class Observation:
    """Comparable record of one universe."""

    name: str
    kind: str
    status: str  # PASS, FAIL, ERROR
    sim: str
    events: list[Event] = field(default_factory=list)
    stream: list[tuple[str, str, str]] = field(default_factory=list)
    flow_status: list[tuple[str, str]] = field(default_factory=list)
    generics: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    output: str = ""
    workdir: str = ""

    def flows(self, names: Iterable[str] | None = None) -> list[tuple[str, str]]:
        if names is None:
            return list(self.flow_status)
        wanted = set(names)
        return [item for item in self.flow_status if item[0] in wanted]


@dataclass
class LawResult:
    law: str
    status: str  # PASS, FAIL, ERROR
    universes: list[Observation] = field(default_factory=list)
    diffs: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    ckpt: str = "off"

    def to_dict(self) -> dict[str, Any]:
        return {
            "law": self.law,
            "status": self.status,
            "ckpt": self.ckpt,
            "diffs": list(self.diffs),
            "notes": list(self.notes),
            "universes": [
                {
                    "name": obs.name,
                    "kind": obs.kind,
                    "status": obs.status,
                    "sim": obs.sim,
                    "flow_status": [list(item) for item in obs.flow_status],
                    "event_count": len(obs.events),
                    "stream": [list(item) for item in obs.stream],
                    "generics": dict(obs.generics),
                    "notes": list(obs.notes),
                    "workdir": obs.workdir,
                }
                for obs in self.universes
            ],
        }


def events_from_text(text: str) -> list[Event]:
    """Parse ``TBF EVT`` lines from simulator or flow output."""
    dummy = type("Flow", (), {"name": "_", "post_checks": []})()
    parsed = parse_run(text or "", [dummy])  # type: ignore[arg-type]
    events: list[Event] = []
    for rec in parsed:
        events.extend(rec.events)
    # parse_run may miss a dump that is not preceded by TBF FLOW; scan raw too.
    if events:
        return events
    from tbf_flow.runner import _EVT, strip_sim_prefix

    for raw in (text or "").splitlines():
        m = _EVT.match(strip_sim_prefix(raw.strip()))
        if m:
            events.append(Event(int(m.group(1)), m.group(2), m.group(3), m.group(4)))
    return events


def stream_of(events: Iterable[Event]) -> list[tuple[str, str, str]]:
    """Decoded stream: src, kind, val. Timestamps are dropped."""
    return [(ev.src, ev.kind, ev.val) for ev in events]


_BIT_EDGE = re.compile(r"^b\d+_(rise|fall)$")


def is_physical_edge(ev: Event) -> bool:
    """True for pin-monitor bit edges and un-indexed rise/fall (not payload)."""
    if ev.src == "rig" and ev.kind == "step":
        return True
    if _BIT_EDGE.match(ev.kind):
        return True
    if ev.kind in {"rise", "fall"}:
        return True
    return False


def data_stream(events: Iterable[Event]) -> list[tuple[str, str, str]]:
    """Functional decoded stream: commands and payload, not pin-bit edges.

    Cold vs warm SoC runs toggle a different number of HEX/LED bits because
    power-on defaults differ from a post-reset already-blank display. The
    law still requires the same endpoint commands and the same payload
    events, plus matching flow verdicts. Events that share a timestamp are
    ordered by (src, kind, val) so simultaneous commands compare stably.
    """
    kept = [ev for ev in events if not is_physical_edge(ev)]
    kept.sort(key=lambda ev: (ev.t_ns, ev.src, ev.kind, ev.val))
    return stream_of(kept)


def observation_from_flows(
    name: str,
    kind: str,
    sim: str,
    results: list[FlowResult],
    *,
    generics: dict[str, str] | None = None,
    only: Iterable[str] | None = None,
    output: str = "",
    workdir: str | Path = "",
    notes: list[str] | None = None,
) -> Observation:
    picked = list(results)
    if only is not None:
        wanted = set(only)
        picked = [rec for rec in results if rec.name in wanted]
    events: list[Event] = []
    for rec in picked:
        events.extend(rec.events)
    statuses = [(rec.name, rec.status) for rec in picked]
    if not picked:
        status = "ERROR"
    elif any(rec.status not in {"PASS", "FAIL", "LEAK", "SKIP", "NOT_RUN"} for rec in picked):
        status = "ERROR"
    elif any(rec.status == "NOT_RUN" for rec in picked):
        status = "ERROR"
    elif any(rec.status in {"FAIL", "LEAK"} for rec in picked):
        status = "FAIL"
    else:
        status = "PASS"
    return Observation(
        name=name,
        kind=kind,
        status=status,
        sim=sim,
        events=events,
        stream=stream_of(events),
        flow_status=statuses,
        generics=dict(generics or {}),
        notes=list(notes or []),
        output=output,
        workdir=str(workdir),
    )



def grouped_stream(events: Iterable[Event]) -> dict[tuple[str, str], list[str]]:
    """Value sequence for each (src, kind), ignoring physical edges and time.

    Handshake stalls and FIFO depth change when wr and rd interleave, but
    each payload kind must stay in the same order.
    """
    out: dict[tuple[str, str], list[str]] = {}
    for ev in events:
        if is_physical_edge(ev):
            continue
        out.setdefault((ev.src, ev.kind), []).append(ev.val)
    return out


def compare_value_lists(left: list[str], right: list[str], *, label: str) -> list[str]:
    diffs: list[str] = []
    if len(left) != len(right):
        diffs.append(f"{label}: event count {len(left)} vs {len(right)}")
    n = min(len(left), len(right))
    shown = 0
    for i in range(n):
        if left[i] != right[i]:
            diffs.append(f"{label}: event[{i}] {left[i]!r} vs {right[i]!r}")
            shown += 1
            if shown >= 12:
                diffs.append(f"{label}: further diffs omitted")
                break
    if len(left) > n:
        diffs.append(f"{label}: extra baseline events starting at {n}: {left[n]!r}")
    if len(right) > n:
        diffs.append(f"{label}: extra perturbed events starting at {n}: {right[n]!r}")
    return diffs


def compare_grouped(
    left: dict[tuple[str, str], list[str]],
    right: dict[tuple[str, str], list[str]],
    *,
    label: str,
) -> list[str]:
    diffs: list[str] = []
    keys = sorted(set(left) | set(right))
    for key in keys:
        src, kind = key
        tag = f"{label}: {src}.{kind}"
        diffs.extend(compare_value_lists(list(left.get(key, [])), list(right.get(key, [])), label=tag))
    return diffs


def compare_streams(
    left: list[tuple[str, str, str]],
    right: list[tuple[str, str, str]],
    *,
    label: str,
) -> list[str]:
    diffs: list[str] = []
    if len(left) != len(right):
        diffs.append(f"{label}: event count {len(left)} vs {len(right)}")
    n = min(len(left), len(right))
    shown = 0
    for i in range(n):
        if left[i] != right[i]:
            diffs.append(f"{label}: event[{i}] {left[i]} vs {right[i]}")
            shown += 1
            if shown >= 12:
                diffs.append(f"{label}: further diffs omitted")
                break
    if len(left) > n:
        diffs.append(f"{label}: extra baseline events starting at {n}: {left[n]}")
    if len(right) > n:
        diffs.append(f"{label}: extra perturbed events starting at {n}: {right[n]}")
    return diffs


def compare_statuses(
    left: list[tuple[str, str]],
    right: list[tuple[str, str]],
    *,
    label: str,
) -> list[str]:
    if left != right:
        return [f"{label}: statuses {left} vs {right}"]
    return []


def compare_observations(
    baseline: Observation,
    other: Observation,
    *,
    ignore_time: bool = True,
    equiv: str = "data",
) -> list[str]:
    """Invariance: same flow verdicts and the same decoded event stream.

    ``equiv`` is ``data`` (payload and commands, default), ``stream``
    (every EVT except time), or ``status`` (verdicts only).
    """
    label = f"{baseline.name} vs {other.name}"
    diffs = compare_statuses(baseline.flow_status, other.flow_status, label=label)
    if equiv == "status":
        return diffs
    if equiv == "data":
        diffs.extend(
            compare_grouped(
                grouped_stream(baseline.events),
                grouped_stream(other.events),
                label=label,
            )
        )
    else:
        diffs.extend(compare_streams(baseline.stream, other.stream, label=label))
    if not ignore_time:
        tleft = [ev.t_ns for ev in baseline.events]
        tright = [ev.t_ns for ev in other.events]
        if tleft != tright:
            diffs.append(f"{label}: timestamps differ")
    return diffs


def generate_with_clocks(yaml_path: str | Path, clocks: dict[str, dict] | None = None) -> str:
    """Generate a rig, optionally overlaying clock fields first."""
    return generate(yaml_path, clocks=clocks)


def clock_skew_overlays(
    clock: str,
    *,
    ppm: int = 200,
    phase_ps: int = PRIME_PHASE_PS,
    period_ps: int | None = None,
) -> list[tuple[str, dict[str, dict]]]:
    """Named clock perturbations: -ppm, +ppm (faster), and a prime phase offset.

    When ``period_ps`` is set it is the nominal full period. Faster means a
    shorter period (``period * (1 - ppm/1e6)``).
    """
    overlays: list[tuple[str, dict[str, dict]]] = []
    if period_ps is not None:
        fast = int(round(period_ps * (1.0 - float(ppm) / 1e6)))
        slow = int(round(period_ps * (1.0 + float(ppm) / 1e6)))
        overlays.append((f"plus-{ppm}ppm", {clock: {"period_ps": fast}}))
        overlays.append((f"minus-{ppm}ppm", {clock: {"period_ps": slow}}))
        overlays.append((f"phase-{phase_ps}ps", {clock: {"period_ps": period_ps, "phase_ps": phase_ps}}))
    else:
        overlays.append((f"plus-{ppm}ppm", {clock: {"ppm": -int(ppm)}}))
        overlays.append((f"minus-{ppm}ppm", {clock: {"ppm": int(ppm)}}))
        overlays.append((f"phase-{phase_ps}ps", {clock: {"phase_ps": phase_ps}}))
    return overlays


def ckpt_supported(sim: str) -> bool:
    """True when Linux fork NVC advertises the checkpoint capability."""
    if sim != "fork" or os.name == "nt":
        return False
    raw = os.environ.get("TBF_CAP_CKPT", "").strip()
    if raw and raw not in {"0", "false", "no"}:
        return True
    caps = os.environ.get("TBF_CAPS", "").strip()
    if caps:
        try:
            # TBF_CAP_CKPT is bit 1 (0x2) in tbf_abi_v1.
            return bool(int(caps, 0) & 0x2)
        except ValueError:
            return False
    return False


def load_flows(
    path: str | Path,
    names: list[str] | None = None,
    make_args: dict[str, Any] | None = None,
):
    """Load ``make_flows()`` or ``FLOWS`` from a Python module path."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"flows file not found: {path}")
    spec = importlib.util.spec_from_file_location("tbf_meta_flows", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot import flows from {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.modules.pop(spec.name, None)
    args = dict(make_args or {})
    if hasattr(mod, "make_flows"):
        func = mod.make_flows
        accepted = {
            key: args[key]
            for key in args
            if key in inspect.signature(func).parameters
        }
        flows = func(**accepted)
    elif hasattr(mod, "FLOWS"):
        flows = mod.FLOWS
    else:
        raise ValueError(f"{path} has neither make_flows() nor FLOWS")
    if isinstance(flows, dict):
        if names:
            missing = [name for name in names if name not in flows]
            if missing:
                raise KeyError(f"unknown flows {missing}; have {sorted(flows)}")
            return [flows[name] for name in names]
        return list(flows.values())
    selected = list(flows)
    if names:
        by_name = {}
        for item in selected:
            name = getattr(item, "name", None)
            if name:
                by_name[name] = item
        return [by_name[name] for name in names]
    return selected


def discover_flows_path(rig: Path) -> Path | None:
    """``<rig-dir>/*_flows.py`` if exactly one such file exists."""
    matches = sorted(Path(rig).parent.glob("*_flows.py"))
    if len(matches) == 1:
        return matches[0]
    return None


def write_rig(
    yaml_path: str | Path,
    dest: Path,
    clocks: dict[str, dict] | None = None,
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(generate(yaml_path, clocks=clocks), encoding="utf-8")
    return dest


def _filter_results(results: list[FlowResult], names: list[str] | None) -> list[FlowResult]:
    if not names:
        return list(results)
    wanted = set(names)
    return [rec for rec in results if rec.name in wanted]


def run_flow_universe(
    *,
    name: str,
    kind: str,
    flows,
    tb: str,
    sim: str,
    workdir: Path,
    generics: dict[str, str] | None = None,
    src: list[str] | None = None,
    isolate: bool = True,
    runner: RunnerFn | None = None,
    only: list[str] | None = None,
    notes: list[str] | None = None,
) -> Observation:
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        results = run_flows(
            list(flows),
            tb,
            sim,
            workdir,
            generics=generics,
            isolate=isolate,
            runner=runner,
            src=src,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        return Observation(
            name=name,
            kind=kind,
            status="ERROR",
            sim=sim,
            generics=dict(generics or {}),
            notes=[*list(notes or []), str(exc)],
            workdir=str(workdir),
        )
    return observation_from_flows(
        name,
        kind,
        sim,
        results,
        generics=generics,
        only=only,
        workdir=workdir,
        notes=notes,
    )


def judge_law(
    baseline: Observation,
    others: list[Observation],
    law: str,
    *,
    equiv: str = "data",
) -> LawResult:
    """PASS when every perturbed universe matches the passing baseline stream."""
    notes: list[str] = []
    diffs: list[str] = []
    universes = [baseline, *others]
    if baseline.status == "ERROR" or any(obs.status == "ERROR" for obs in others):
        for obs in universes:
            if obs.status == "ERROR":
                notes.extend(obs.notes or [f"{obs.name} did not run"])
        return LawResult(law=law, status="ERROR", universes=universes, diffs=diffs, notes=notes)
    if baseline.status != "PASS":
        notes.append(f"baseline {baseline.name} is {baseline.status}; the law needs a passing U0")
        return LawResult(law=law, status="ERROR", universes=universes, diffs=diffs, notes=notes)
    for obs in others:
        diffs.extend(compare_observations(baseline, obs, ignore_time=True, equiv=equiv))
    status = "FAIL" if diffs else "PASS"
    return LawResult(law=law, status=status, universes=universes, diffs=diffs, notes=notes)


def run_law(
    law: str,
    *,
    baseline: Observation | None = None,
    others: list[Observation] | None = None,
    ckpt: str = "off",
    equiv: str = "data",
) -> LawResult:
    if law not in LAWS:
        raise ValueError(f"unknown law {law!r}; choose one of {', '.join(LAWS)}")
    if baseline is None:
        raise ValueError("baseline observation is required")
    result = judge_law(baseline, list(others or []), law, equiv=equiv)
    result.ckpt = ckpt
    if ckpt_supported(baseline.sim) and ckpt == "auto":
        result.ckpt = "available"
        result.notes.append("TBF_CAP_CKPT is present; universes used elab-cached or CoW-capable runs")
    elif ckpt == "auto":
        result.ckpt = "elab-cache"
    return result


def run_dirty_reset(
    *,
    probe_flows,
    history_flows,
    tb: str,
    sim: str,
    workdir: Path,
    generics: dict[str, str] | None = None,
    src: list[str] | None = None,
    runner: RunnerFn | None = None,
    probe_names: list[str] | None = None,
) -> LawResult:
    """Cold probe vs. history then warm-reset probe, same decoded stream."""
    workdir = Path(workdir)
    names = probe_names or [getattr(fl, "name", f"probe{i}") for i, fl in enumerate(probe_flows)]
    u0 = run_flow_universe(
        name="U0",
        kind="cold",
        flows=probe_flows,
        tb=tb,
        sim=sim,
        workdir=workdir / "U0",
        generics=generics,
        src=src,
        isolate=True,
        runner=runner,
        only=names,
    )
    u1 = run_flow_universe(
        name="U1",
        kind="dirty-reset",
        flows=list(history_flows) + list(probe_flows),
        tb=tb,
        sim=sim,
        workdir=workdir / "U1",
        generics=generics,
        src=src,
        isolate=False,
        runner=runner,
        only=names,
        notes=["history ran in the same warm session; probe events are compared after it"],
    )
    result = run_law("dirty-reset", baseline=u0, others=[u1], ckpt="auto")
    return result


def run_clock_skew(
    *,
    flows,
    yaml_path: str | Path,
    tb: str,
    sim: str,
    workdir: Path,
    clock: str,
    generics: dict[str, str] | None = None,
    runner: RunnerFn | None = None,
    ppm: int = 200,
    phase_ps: int = PRIME_PHASE_PS,
    period_ps: int | None = None,
    extra_src: list[str] | None = None,
    dut_src: list[str] | None = None,
) -> LawResult:
    """Nominal clocks vs. ±ppm and a prime phase offset."""
    workdir = Path(workdir)
    yaml_path = Path(yaml_path)
    base_src = list(dut_src if dut_src is not None else sources(yaml_path))
    if extra_src:
        base_src.extend(extra_src)
    overlays = [("nominal", None), *clock_skew_overlays(clock, ppm=ppm, phase_ps=phase_ps, period_ps=period_ps)]
    observations: list[Observation] = []
    for index, (kind, clocks) in enumerate(overlays):
        dest = workdir / f"U{index}"
        vhd = write_rig(yaml_path, dest / f"{tb}.vhd", clocks=clocks)
        src = list(base_src) + [str(vhd)]
        notes = [] if clocks is None else [f"clocks={clocks}"]
        observations.append(
            run_flow_universe(
                name=f"U{index}",
                kind=kind,
                flows=flows,
                tb=tb,
                sim=sim,
                workdir=dest,
                generics=generics,
                src=src,
                isolate=True,
                runner=runner,
                notes=notes,
            )
        )
    return run_law("clock-skew", baseline=observations[0], others=observations[1:], ckpt="auto")


def run_backpressure(
    *,
    quiet_flows,
    stalled_flows,
    tb: str,
    sim: str,
    workdir: Path,
    generics: dict[str, str] | None = None,
    stalled_generics: dict[str, str] | None = None,
    src: list[str] | None = None,
    runner: RunnerFn | None = None,
    yaml_path: str | Path | None = None,
    clocks: dict[str, dict] | None = None,
) -> LawResult:
    """Zero-stall traffic vs. ready/valid/pause/flush perturbations."""
    workdir = Path(workdir)
    src_quiet = list(src or [])
    src_stall = list(src or [])
    if yaml_path is not None:
        v0 = write_rig(yaml_path, workdir / "U0" / f"{tb}.vhd")
        v1 = write_rig(yaml_path, workdir / "U1" / f"{tb}.vhd", clocks=clocks)
        src_quiet = list(sources(yaml_path)) + src_quiet + [str(v0)]
        src_stall = list(sources(yaml_path)) + src_stall + [str(v1)]
    u0 = run_flow_universe(
        name="U0",
        kind="no-stall",
        flows=quiet_flows,
        tb=tb,
        sim=sim,
        workdir=workdir / "U0",
        generics=generics,
        src=src_quiet or src,
        runner=runner,
    )
    u1 = run_flow_universe(
        name="U1",
        kind="backpressure",
        flows=stalled_flows,
        tb=tb,
        sim=sim,
        workdir=workdir / "U1",
        generics=stalled_generics if stalled_generics is not None else generics,
        src=src_stall or src,
        runner=runner,
        notes=["decoded stream is compared; handshake timing may differ"],
    )
    return run_law("backpressure", baseline=u0, others=[u1], ckpt="auto")


def run_generic_sweep(
    *,
    flows,
    tb: str,
    sim: str,
    workdir: Path,
    small: dict[str, str],
    large: dict[str, str],
    src: list[str] | None = None,
    runner: RunnerFn | None = None,
    yaml_path: str | Path | None = None,
) -> LawResult:
    """Tiny vs. large resource generics on traffic that must not overflow."""
    workdir = Path(workdir)
    src0 = list(src or [])
    src1 = list(src or [])
    if yaml_path is not None:
        v0 = write_rig(yaml_path, workdir / "U0" / f"{tb}.vhd")
        v1 = write_rig(yaml_path, workdir / "U1" / f"{tb}.vhd")
        src0 = list(sources(yaml_path)) + src0 + [str(v0)]
        src1 = list(sources(yaml_path)) + src1 + [str(v1)]
    u0 = run_flow_universe(
        name="U0",
        kind="small",
        flows=flows,
        tb=tb,
        sim=sim,
        workdir=workdir / "U0",
        generics=small,
        src=src0 or src,
        runner=runner,
        notes=[f"generics={small}"],
    )
    u1 = run_flow_universe(
        name="U1",
        kind="large",
        flows=flows,
        tb=tb,
        sim=sim,
        workdir=workdir / "U1",
        generics=large,
        src=src1 or src,
        runner=runner,
        notes=[f"generics={large}"],
    )
    return run_law("generic-sweep", baseline=u0, others=[u1], ckpt="auto")


def run_cross_sim(
    *,
    flows,
    tb: str,
    sims: list[str],
    workdir: Path,
    generics: dict[str, str] | None = None,
    src: list[str] | None = None,
    runner: RunnerFn | None = None,
    yaml_path: str | Path | None = None,
) -> LawResult:
    """Same flow and seed across simulators; decoded streams must match."""
    if len(sims) < 2:
        raise ValueError("cross-sim needs at least two simulators")
    workdir = Path(workdir)
    observations: list[Observation] = []
    for index, sim in enumerate(sims):
        src_u = list(src or [])
        if yaml_path is not None:
            vhd = write_rig(yaml_path, workdir / f"U{index}" / f"{tb}.vhd")
            src_u = list(sources(yaml_path)) + src_u + [str(vhd)]
        observations.append(
            run_flow_universe(
                name=f"U{index}",
                kind=f"sim-{sim}",
                flows=flows,
                tb=tb,
                sim=sim,
                workdir=workdir / f"U{index}",
                generics=generics,
                src=src_u or src,
                runner=runner,
                notes=[f"sim={sim}"],
            )
        )
    return run_law("cross-sim", baseline=observations[0], others=observations[1:], ckpt="off")


def run_cross_sim_tb(
    *,
    tb: str,
    sims: list[str],
    workdir: Path,
    generics: dict[str, str] | None = None,
    src: list[str] | None = None,
    runner: RunnerFn | None = None,
) -> LawResult:
    """Same plain testbench across simulators. Streams must match event for event.

    The first differing ``TBF EVT`` is reported, for example
    ``U0 vs U1: event[5] (lrm, sh_bv_sll_p3, 10011000) vs (lrm, sh_bv_sll_p3, XXXXXXXX)``.
    ``forkline`` may be named; it stays a candidate and is not required.
    """
    if len(sims) < 2:
        raise ValueError("cross-sim needs at least two simulators")
    workdir = Path(workdir)
    observations: list[Observation] = []
    for index, sim in enumerate(sims):
        observations.append(
            run_tb_universe(
                name=f"U{index}",
                kind=f"sim-{sim}",
                tb=tb,
                sim=sim,
                workdir=workdir / f"U{index}",
                generics=generics,
                src=src,
                runner=runner,
                notes=[f"sim={sim}"],
            )
        )
    return run_law("cross-sim", baseline=observations[0], others=observations[1:], ckpt="off", equiv="stream")



def _default_tb_runner(cmd: list[str]) -> tuple[int, str]:
    import subprocess

    from tbf_flow.runner import _env

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(repo_root()),
        env=_env(),
        check=False,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def run_tb_universe(
    *,
    name: str,
    kind: str,
    tb: str,
    sim: str,
    workdir: Path,
    generics: dict[str, str] | None = None,
    src: list[str] | None = None,
    runner: RunnerFn | None = None,
    notes: list[str] | None = None,
    extra: list[str] | None = None,
) -> Observation:
    """Run ``tbf run`` and build an observation from TBF EVT plus the summary."""
    from tbf.ckpt import tbf_run_cmd

    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    cmd = tbf_run_cmd(
        tb,
        sim,
        workdir,
        src=list(src or []),
        generics=dict(generics or {}),
        extra=list(extra or []),
    )
    invoke = runner or _default_tb_runner
    try:
        rc, output = invoke(cmd)
        from tbf_flow.runner import attach_sim_logs

        output = attach_sim_logs(output, workdir)
    except (OSError, ValueError, RuntimeError) as exc:
        return Observation(
            name=name,
            kind=kind,
            status="ERROR",
            sim=sim,
            generics=dict(generics or {}),
            notes=[*list(notes or []), str(exc)],
            workdir=str(workdir),
        )
    events = events_from_text(output)
    verdict = read_verdict(workdir, output)
    status = str(verdict.get("status") or "ERROR")
    if status not in {"PASS", "FAIL", "INVALID"}:
        status = "ERROR" if rc != 0 else "PASS"
    if status == "INVALID":
        status = "ERROR"
    if rc != 0 and status == "PASS":
        status = "FAIL"
    return Observation(
        name=name,
        kind=kind,
        status=status,
        sim=sim,
        events=events,
        stream=stream_of(events),
        flow_status=[(tb, status)],
        generics=dict(generics or {}),
        notes=list(notes or []),
        output=output,
        workdir=str(workdir),
    )


def run_tb_variants(
    law: str,
    *,
    tb: str,
    sim: str,
    workdir: Path,
    variants: list[tuple[str, dict[str, str]]],
    src: list[str] | None = None,
    runner: RunnerFn | None = None,
    equiv: str = "data",
) -> LawResult:
    """Run the same testbench with one generics dict per universe."""
    if len(variants) < 2:
        raise ValueError("need a baseline and at least one perturbation")
    workdir = Path(workdir)
    observations: list[Observation] = []
    for index, (kind, generics) in enumerate(variants):
        observations.append(
            run_tb_universe(
                name=f"U{index}",
                kind=kind,
                tb=tb,
                sim=sim,
                workdir=workdir / f"U{index}",
                generics=generics,
                src=src,
                runner=runner,
                notes=[f"generics={generics}"],
            )
        )
    return run_law(law, baseline=observations[0], others=observations[1:], ckpt="auto", equiv=equiv)


def run_rtl_vs_synth(
    *,
    tb: str,
    sim: str,
    workdir: Path,
    generics: dict[str, str] | None = None,
    src: list[str] | None = None,
    backend: str = "ghdl",
    entity: str | None = None,
    runner: RunnerFn | None = None,
    equiv: str = "stream",
) -> LawResult:
    """Same testbench on RTL (U0) vs a post-synth netlist (U1).

    Event traces are compared bit-for-bit without timestamps (``equiv=stream``).
    A seeded ``signal r := '1'`` vs async-reset mismatch is killed because
    ``--netlist ghdl`` drops VHDL signal initialisers.
    """
    workdir = Path(workdir)
    u0 = run_tb_universe(
        name="U0",
        kind="rtl",
        tb=tb,
        sim=sim,
        workdir=workdir / "U0",
        generics=generics,
        src=src,
        runner=runner,
        notes=["rtl"],
    )
    extra = ["--netlist", backend]
    if entity:
        extra.extend(["--netlist-entity", entity])
    u1 = run_tb_universe(
        name="U1",
        kind="synth",
        tb=tb,
        sim=sim,
        workdir=workdir / "U1",
        generics=generics,
        src=src,
        runner=runner,
        notes=[f"netlist={backend}"],
        extra=extra,
    )
    return run_law("rtl-vs-synth", baseline=u0, others=[u1], ckpt="auto", equiv=equiv)


def format_lines(result: LawResult) -> list[str]:
    base = result.universes[0] if result.universes else None
    others = result.universes[1:] if len(result.universes) > 1 else []
    kinds = ",".join(obs.kind for obs in others) if others else "-"
    sims = ",".join(dict.fromkeys(obs.sim for obs in result.universes)) if result.universes else "-"
    line = (
        f"tbf: metamorphic law={result.law} status={result.status} "
        f"universes={len(result.universes)} sims={sims} ckpt={result.ckpt} "
        f"perturbed={kinds}"
    )
    lines = [line]
    if base is not None:
        lines.append(f"U0 {base.kind} {base.status} events={len(base.events)} sim={base.sim}")
    for obs in others:
        lines.append(f"{obs.name} {obs.kind} {obs.status} events={len(obs.events)} sim={obs.sim}")
    for diff in result.diffs[:8]:
        lines.append(diff)
    if len(result.diffs) > 8:
        lines.append(f"... {len(result.diffs) - 8} more diffs")
    for note in result.notes[:4]:
        lines.append(note)
    return lines


def write_summary(result: LawResult, outdir: Path) -> Path:
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / "metamorphic_summary.json"
    move_aside(path)
    path.write_text(json.dumps(result.to_dict(), indent=2) + "\n", encoding="utf-8")
    return path


def _tb_name(args) -> str:
    tb = getattr(args, "tb", None)
    if tb:
        return str(tb)
    rig = getattr(args, "rig", None)
    if rig:
        # Default testbench entity is the rig: key, else the yaml stem.
        from tbf.configs.yaml_subset import load_yaml

        try:
            spec = load_yaml(Path(rig).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return Path(rig).stem
        return str(spec.get("rig") or Path(rig).stem)
    raise SystemExit("tbf: metamorphic: give a testbench or --rig")


def _make_args_from_generics(generics: dict[str, str]) -> dict[str, Any]:
    args: dict[str, Any] = {}
    if "g_DEBOUNCE" in generics:
        try:
            args["deb"] = int(generics["g_DEBOUNCE"])
        except ValueError:
            pass
    return args


def cmd_metamorphic(args) -> int:
    """CLI entry for ``tbf verify metamorphic``."""
    law = getattr(args, "law", None)
    if not law:
        print("tbf: metamorphic: --law is required (" + ", ".join(LAWS) + ")", file=sys.stderr)
        return 2
    if law not in LAWS:
        print(f"tbf: metamorphic: unknown law {law!r}", file=sys.stderr)
        return 2
    try:
        generics = parse_generics(list(getattr(args, "generic", None) or []))
    except SystemExit as exc:
        print(f"tbf: metamorphic: {exc}", file=sys.stderr)
        return 2
    try:
        tb = getattr(args, "tb", None) or _tb_name(args)
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 2
    sim = getattr(args, "sim", None)
    rig = getattr(args, "rig", None)
    flows_path = getattr(args, "flows", None)
    flow_names = list(getattr(args, "flow", None) or [])
    history_names = list(getattr(args, "history", None) or [])
    src = list(getattr(args, "src", None) or [])
    workdir = Path(args.workdir) if getattr(args, "workdir", None) else (
        repo_root() / "build" / "tbf-metamorphic" / (sim or "multi") / tb
    )
    outdir = Path(args.out) if getattr(args, "out", None) else workdir / "out"

    try:
        result = _dispatch_cli(
            law=law,
            tb=tb,
            sim=sim,
            rig=rig,
            flows_path=flows_path,
            flow_names=flow_names,
            history_names=history_names,
            generics=generics,
            src=src,
            workdir=workdir,
            args=args,
        )
    except (ValueError, FileNotFoundError, KeyError, RiggenError, OSError) as exc:
        print(f"tbf: metamorphic: {exc}", file=sys.stderr)
        return 2

    write_summary(result, outdir)
    emit_format(getattr(args, "format", "human"), format_lines(result), result.to_dict())
    if result.status == "ERROR":
        return 2
    return 0 if result.status == "PASS" else 1


def _dispatch_cli(
    *,
    law: str,
    tb: str,
    sim: str | None,
    rig,
    flows_path,
    flow_names: list[str],
    history_names: list[str],
    generics: dict[str, str],
    src: list[str],
    workdir: Path,
    args,
) -> LawResult:
    yaml_path = Path(rig) if rig else None
    if flows_path:
        flows_file = Path(flows_path)
    elif yaml_path is not None:
        flows_file = discover_flows_path(yaml_path)
    else:
        flows_file = None
    make_args = _make_args_from_generics(generics)
    clock = getattr(args, "clock", None)
    ppm = int(getattr(args, "ppm", 200) or 200)
    phase_ps = int(getattr(args, "phase_ps", PRIME_PHASE_PS) or PRIME_PHASE_PS)

    if law == "cross-sim":
        sims = _parse_sims(getattr(args, "sims", None), sim)
        if flows_file is None:
            if not tb:
                raise ValueError("cross-sim needs --rig or --flows")
            return run_cross_sim_tb(
                tb=tb,
                sims=sims,
                workdir=workdir,
                generics=generics,
                src=src or None,
            )
        flows = load_flows(flows_file, flow_names or None, make_args)
        return run_cross_sim(
            flows=flows,
            tb=tb,
            sims=sims,
            workdir=workdir,
            generics=generics,
            src=src or None,
            yaml_path=yaml_path,
        )

    if not sim:
        raise ValueError("--sim is required for this law")

    if law == "dirty-reset":
        if flows_file is None:
            raise ValueError("dirty-reset needs --rig or --flows")
        if not flow_names:
            raise ValueError("dirty-reset needs --flow for the cold/probe flow")
        if not history_names:
            raise ValueError("dirty-reset needs --history for the dirty prefix")
        probe = load_flows(flows_file, flow_names, make_args)
        history = load_flows(flows_file, history_names, make_args)
        extra = list(src)
        if yaml_path is not None:
            vhd = write_rig(yaml_path, workdir / f"{tb}.vhd")
            extra = list(sources(yaml_path)) + extra + [str(vhd)]
        return run_dirty_reset(
            probe_flows=probe,
            history_flows=history,
            tb=tb,
            sim=sim,
            workdir=workdir,
            generics=generics,
            src=extra or None,
            probe_names=flow_names,
        )

    if law == "clock-skew":
        if yaml_path is None or flows_file is None:
            raise ValueError("clock-skew needs --rig and flows")
        if not clock:
            clocks = _clock_names(yaml_path)
            clock = "eth_refclk" if "eth_refclk" in clocks else (clocks[-1] if clocks else None)
        if not clock:
            raise ValueError("clock-skew needs --clock")
        flows = load_flows(flows_file, flow_names or None, make_args)
        period_ps = getattr(args, "period_ps", None)
        period_ps = int(period_ps) if period_ps not in (None, "") else None
        return run_clock_skew(
            flows=flows,
            yaml_path=yaml_path,
            tb=tb,
            sim=sim,
            workdir=workdir,
            clock=clock,
            generics=generics,
            ppm=ppm,
            phase_ps=phase_ps,
            period_ps=period_ps,
            extra_src=src or None,
        )

    if law == "backpressure":
        if flows_file is None:
            raise ValueError("backpressure needs --rig or --flows")
        quiet_names = flow_names or None
        stall_names = list(getattr(args, "stall_flow", None) or []) or quiet_names
        quiet = load_flows(flows_file, quiet_names, make_args)
        stalled = load_flows(flows_file, stall_names, make_args)
        stalled_generics = dict(generics)
        stall = getattr(args, "stall", None)
        if stall not in (None, ""):
            stalled_generics["g_STALL"] = str(stall)
        extra = list(src)
        return run_backpressure(
            quiet_flows=quiet,
            stalled_flows=stalled,
            tb=tb,
            sim=sim,
            workdir=workdir,
            generics=generics,
            stalled_generics=stalled_generics,
            src=extra or None,
            yaml_path=yaml_path,
        )

    if law == "generic-sweep":
        if flows_file is None:
            raise ValueError("generic-sweep needs --rig or --flows")
        sweep = list(getattr(args, "sweep", None) or [])
        if not sweep:
            raise ValueError("generic-sweep needs --sweep NAME=VALUE for the large side")
        large = dict(generics)
        large.update(parse_generics(sweep))
        flows = load_flows(flows_file, flow_names or None, make_args)
        return run_generic_sweep(
            flows=flows,
            tb=tb,
            sim=sim,
            workdir=workdir,
            small=generics,
            large=large,
            src=src or None,
            yaml_path=yaml_path,
        )

    if law == "rtl-vs-synth":
        backend = getattr(args, "netlist", None) or "ghdl"
        entity = getattr(args, "netlist_entity", None)
        return run_rtl_vs_synth(
            tb=tb,
            sim=sim,
            workdir=workdir,
            generics=generics,
            src=src or None,
            backend=backend,
            entity=entity,
        )

    raise ValueError(f"unhandled law {law}")


def _clock_names(yaml_path: Path) -> list[str]:
    from tbf.configs.yaml_subset import load_yaml

    spec = load_yaml(Path(yaml_path).read_text(encoding="utf-8"))
    clocks = spec.get("clocks") or {}
    return list(clocks) if isinstance(clocks, dict) else []


def _parse_sims(raw: str | None, sim: str | None) -> list[str]:
    from tbf_cosim.defsim import parse_sims

    if raw:
        sims = parse_sims(raw)
    else:
        raise ValueError("cross-sim compares simulators: pass --sims all or --sims ghdl,nvc,questa (or a subset)")
    allowed = {"ghdl", "nvc", "fork", "questa", "forkline"}
    bad = [name for name in sims if name not in allowed]
    if bad:
        raise ValueError(f"unknown sim {bad}")
    if len(sims) < 2:
        raise ValueError("cross-sim needs at least two simulators")
    return sims
