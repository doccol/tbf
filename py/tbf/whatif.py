"""Counterfactual proof: which single-signal force flips FAIL to PASS."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from io import StringIO
from pathlib import Path

from tbf._common import move_aside


def _argv_from_runner_cmd(cmd: list[str]) -> list[str]:
    """Strip a ``python -m tbf`` prefix so :func:`tbf.cli.main` can run the rest."""
    parts = [str(item) for item in cmd]
    if len(parts) >= 3 and parts[1] == "-m" and parts[2].rsplit(".", 1)[-1] == "tbf":
        return parts[3:]
    if "run" in parts:
        return parts[parts.index("run") :]
    return parts


def inprocess_tbf_runner(cmd: list[str], _env=None) -> tuple[int, str]:
    """Run ``tbf run`` in this interpreter.

    Each intervention used to spawn ``python -m tbf``, which on Windows added
    about 0.5 s of interpreter start on top of a 0.3 s cached nvc run. The
    child environment is already applied by the fault runner before this is
    called.
    """
    from tbf.cli import main

    argv = _argv_from_runner_cmd(cmd)
    buf = StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    try:
        sys.stdout = buf
        sys.stderr = buf
        try:
            rc = main(argv)
        except SystemExit as exc:
            code = exc.code
            rc = 0 if code is None else (code if isinstance(code, int) else 1)
    finally:
        sys.stdout = old_out
        sys.stderr = old_err
    return int(rc or 0), buf.getvalue()


__all__ = [
    "Intervention",
    "WhatIfResult",
    "attach_counterfactual",
    "counterfactual_block",
    "counterfactual_section",
    "cmd_whatif",
    "format_trigger_line",
    "hold_kind",
    "inprocess_tbf_runner",
    "run_whatif",
    "suspects_from_cone",
]

_VERDICT = {"KILL": "FAIL", "SURVIVE": "PASS", "INVALID": "INVALID"}


def suspects_from_cone(cone: dict | None, extra: list[str] | None = None) -> list[str]:
    """Unique signals in cone order, then ``extra``. Paths are kept as given."""
    found: list[str] = []
    seen: set[str] = set()

    def add(item: object) -> None:
        if not isinstance(item, str):
            return
        text = item.strip()
        if not text or text in seen:
            return
        seen.add(text)
        found.append(text)

    if isinstance(cone, dict):
        add(cone.get("signal"))
        events = cone.get("events")
        if isinstance(events, list):
            for event in events:
                if isinstance(event, dict):
                    add(event.get("signal"))
    for item in extra or []:
        add(item)
    return found


def hold_kind(value: object) -> str | None:
    """Map a cone value to ``sa0`` or ``sa1``. Unknown values return None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        if value == 0:
            return "sa0"
        if value == 1:
            return "sa1"
        return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        inner = text[1:-1].strip()
        if inner in {"0", "1"}:
            text = inner
    key = "".join(text.split()).lower()
    if key in {"0", "00", 'x"00"', "x00", "0x00"}:
        return "sa0"
    if key in {"1", "ff", 'x"ff"', "xff", "0xff"}:
        return "sa1"
    hexbody = _hex_body(key)
    if hexbody is not None and hexbody and set(hexbody) <= set("0123456789abcdef"):
        if set(hexbody) == {"0"}:
            return "sa0"
        if set(hexbody) == {"f"}:
            return "sa1"
    return None


def _hex_body(key: str) -> str | None:
    if key.startswith('x"') and key.endswith('"') and len(key) >= 4:
        return key[2:-1]
    if key.startswith("0x") and len(key) > 2:
        return key[2:]
    if key.startswith("x") and len(key) > 1 and all(ch in "0123456789abcdef" for ch in key[1:]):
        return key[1:]
    return None


def format_trigger_line(signal, kind, fail_ns, flipped: bool) -> str:
    if not flipped:
        return "NO TRIGGER: no single-signal force flipped FAIL->PASS"
    bit = "0" if kind == "sa0" else "1"
    ns = fail_ns if isinstance(fail_ns, int) and not isinstance(fail_ns, bool) and fail_ns >= 0 else 0
    return f"PROVEN TRIGGER: forcing {signal}={bit} @{ns}ns flips FAIL->PASS"


def counterfactual_block(data: dict) -> dict:
    if not isinstance(data, dict):
        return {}
    block = data.get("counterfactual")
    if isinstance(block, dict):
        return dict(block)
    return {}


def counterfactual_section(data: dict) -> list[str]:
    block = data.get("counterfactual") if isinstance(data, dict) else None
    if not isinstance(block, dict):
        return []
    line = block.get("line")
    if not isinstance(line, str) or not line.strip():
        line = format_trigger_line(
            block.get("trigger"),
            block.get("kind"),
            block.get("fail_ns"),
            bool(block.get("proven")),
        )
    lines = ["counterfactual:", "  " + line]
    interventions = block.get("interventions")
    if isinstance(interventions, list) and interventions:
        mode = block.get("mode") if isinstance(block.get("mode"), str) else ""
        lines.append(f"  tried {len(interventions)} interventions mode={mode}")
    return lines


@dataclass
class Intervention:
    signal: str
    kind: str
    verdict: str
    wall_s: float = 0.0
    workdir: Path | None = None
    spec: dict | None = None

    def as_dict(self) -> dict:
        return {
            "signal": self.signal,
            "kind": self.kind,
            "verdict": self.verdict,
            "wall_s": self.wall_s,
        }


@dataclass
class WhatIfResult:
    proven: bool
    trigger: str | None
    kind: str | None
    fail_ns: int | None
    window_ns: int
    line: str
    suspects: list[str]
    interventions: list[Intervention]
    mode: str
    shrink_script: Path | None = None
    wall_s: float = 0.0
    summary: dict | None = None

    def as_dict(self) -> dict:
        return {
            "proven": self.proven,
            "trigger": self.trigger,
            "kind": self.kind,
            "fail_ns": self.fail_ns,
            "window_ns": self.window_ns,
            "line": self.line,
            "suspects": list(self.suspects),
            "interventions": [item.as_dict() for item in self.interventions],
            "mode": self.mode,
            "shrink_script": str(self.shrink_script) if self.shrink_script else None,
            "wall_s": self.wall_s,
        }


def attach_counterfactual(data: dict, result: WhatIfResult) -> dict:
    data["counterfactual"] = result.as_dict()
    return data


def _fail_ns(summary: dict) -> int | None:
    value = summary.get("first_fail_ns")
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 0:
        return None
    return value


def _load_summary(summary, workdir: Path) -> tuple[dict, bool]:
    """Return ``(data, explicit)``. ``explicit`` is false when nothing was on disk."""
    if isinstance(summary, dict):
        return dict(summary), True
    path: Path | None
    if isinstance(summary, (str, Path)):
        path = Path(summary)
    else:
        path = workdir / "tbf_summary.json"
        if not path.is_file():
            return {}, False
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}, False
    if isinstance(loaded, dict):
        return loaded, True
    return {}, False


def _hold_for_signal(cone: dict | None, signal: str) -> str | None:
    if not isinstance(cone, dict):
        return None
    events = cone.get("events")
    if not isinstance(events, list):
        return None
    for event in events:
        if not isinstance(event, dict) or event.get("signal") != signal:
            continue
        if "new" in event:
            mapped = hold_kind(event.get("new"))
            if mapped:
                return mapped
        if "old" in event:
            mapped = hold_kind(event.get("old"))
            if mapped:
                return mapped
        return None
    return None


def _expand_kinds(signal: str, kinds: list[str] | None, cone: dict | None) -> list[str]:
    requested = list(kinds) if kinds else ["sa0", "sa1"]
    chosen: list[str] = []
    for item in requested:
        if not isinstance(item, str):
            continue
        kind = item.strip().lower()
        if not kind:
            continue
        if kind == "hold":
            mapped = _hold_for_signal(cone, signal)
            if mapped and mapped not in chosen:
                chosen.append(mapped)
            continue
        if kind not in chosen:
            chosen.append(kind)
    return chosen


def _safe_signal(signal: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in signal)
    cleaned = cleaned.strip("._-") or "sig"
    return cleaned[:80]


def _map_verdict(raw: str) -> str:
    return _VERDICT.get(raw, "INVALID")


def _write_summary(workdir: Path, payload: dict) -> None:
    text = json.dumps(payload, indent=2) + "\n"
    tmp = workdir / "tbf_summary.json.tmp"
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, workdir / "tbf_summary.json")


def _script_text(script) -> str | None:
    if script is None:
        return None
    if isinstance(script, Path):
        return script.read_text(encoding="utf-8")
    if isinstance(script, str):
        if script.startswith("flow "):
            return script
        path = Path(script)
        if path.is_file():
            return path.read_text(encoding="utf-8")
    return None


def _empty_result(
    *,
    fail_ns: int | None,
    window_ns: int,
    suspects: list[str],
    mode: str,
) -> WhatIfResult:
    return WhatIfResult(
        proven=False,
        trigger=None,
        kind=None,
        fail_ns=fail_ns,
        window_ns=window_ns,
        line=format_trigger_line(None, None, fail_ns, False),
        suspects=list(suspects),
        interventions=[],
        mode=mode,
    )


def run_whatif(
    tb,
    sim,
    workdir,
    *,
    summary=None,
    signals=None,
    kinds=None,
    window_ns=1000,
    src=None,
    generics=None,
    accel="on",
    script=None,
    mutate_dut=None,
    mutate_fallback=True,
    runner=None,
    shrink_runner=None,
) -> WhatIfResult:
    """Search the causal cone for one force that flips FAIL to PASS."""
    from tbf.fault import run_fault_spec, run_mutate_force

    if runner is None:
        runner = inprocess_tbf_runner
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    loaded, explicit = _load_summary(summary, workdir)
    fail_ns = _fail_ns(loaded)
    cone = loaded.get("causal_cone")
    suspects = suspects_from_cone(cone if isinstance(cone, dict) else None, signals)
    window = int(window_ns)
    if not suspects:
        result = _empty_result(fail_ns=fail_ns, window_ns=window, suspects=[], mode="none")
        _finish(workdir, loaded, explicit, fail_ns, result)
        return result

    cap_accel = "on" if sim in ("fork", "forkline") else accel
    used_cap_valid = False
    used_mutate = False
    interventions: list[Intervention] = []
    proven = False
    trigger: str | None = None
    trigger_kind: str | None = None
    index = 0
    t_wall = 0.0

    for signal in suspects:
        for kind in _expand_kinds(signal, kinds, cone if isinstance(cone, dict) else None):
            index += 1
            slot = workdir / f"whatif_{index}_{_safe_signal(signal)}_{kind}"
            spec = {"kind": kind, "signal": signal}
            started = time.perf_counter()
            raw = run_fault_spec(
                tb,
                sim,
                slot,
                spec,
                src=src,
                generics=generics,
                accel=cap_accel,
                runner=runner,
            )
            mapped = _map_verdict(raw)
            if mapped != "INVALID":
                used_cap_valid = True
            elif mutate_fallback and isinstance(mutate_dut, Path):
                value = "0" if kind == "sa0" else "1"
                try:
                    raw_m = run_mutate_force(
                        tb,
                        sim,
                        slot,
                        mutate_dut,
                        signal,
                        value,
                        src=src,
                        generics=generics,
                        runner=runner,
                    )
                    mapped = _map_verdict(raw_m)
                    used_mutate = True
                except Exception:
                    mapped = "INVALID"
            elapsed = time.perf_counter() - started
            t_wall += elapsed
            interventions.append(
                Intervention(
                    signal=signal,
                    kind=kind,
                    verdict=mapped,
                    wall_s=elapsed,
                    workdir=slot,
                    spec=spec,
                )
            )
            if mapped == "PASS":
                proven = True
                trigger = signal
                trigger_kind = kind
                break
        if proven:
            break

    if used_cap_valid:
        mode = "elab-cache"
    elif used_mutate:
        mode = "mutate"
    elif interventions:
        mode = "elab-cache"
    else:
        mode = "none"

    if proven:
        line = format_trigger_line(trigger, trigger_kind, fail_ns, True)
    else:
        line = format_trigger_line(None, None, fail_ns, False)
        trigger = None
        trigger_kind = None

    result = WhatIfResult(
        proven=proven,
        trigger=trigger,
        kind=trigger_kind,
        fail_ns=fail_ns,
        window_ns=window,
        line=line,
        suspects=suspects,
        interventions=interventions,
        mode=mode,
        wall_s=t_wall,
    )
    _maybe_shrink(tb, sim, workdir, script, src, generics, runner, shrink_runner, result)
    _finish(workdir, loaded, explicit, fail_ns, result)
    return result


def _maybe_shrink(tb, sim, workdir, script, src, generics, runner, shrink_runner, result: WhatIfResult) -> None:
    try:
        text = _script_text(script)
    except OSError:
        return
    if text is None:
        return
    from tbf.shrink import shrink_script

    invoke = shrink_runner or runner
    gens = generics if isinstance(generics, dict) else None
    try:
        shrunk = shrink_script(
            text,
            invoke,
            tb=tb,
            sim=sim,
            workdir=workdir,
            generics=gens,
            src=src,
        )
        dest = workdir / "shrunk.script"
        move_aside(dest)
        dest.write_text(shrunk.shrunk_script, encoding="utf-8")
        result.shrink_script = dest
    except Exception:
        result.shrink_script = None


def _finish(workdir: Path, loaded: dict, explicit: bool, fail_ns: int | None, result: WhatIfResult) -> None:
    if explicit:
        payload = dict(loaded)
    else:
        payload = {"schema_version": 2, "totals": {}, "first_fail_ns": fail_ns}
    attach_counterfactual(payload, result)
    result.summary = payload
    _write_summary(workdir, payload)


def cmd_whatif(args) -> int:
    """CLI entry for ``tbf verify whatif`` and the ``tbf whatif`` alias."""
    import sys

    from tbf._common import emit_format, repo_root

    tb = args.tb
    sim = args.sim
    workdir = Path(args.workdir) if getattr(args, "workdir", None) else repo_root() / "build" / "tbf-whatif" / tb
    signals = list(args.signal) if getattr(args, "signal", None) else None
    kinds = None
    if getattr(args, "kinds", None):
        kinds = [part.strip() for part in str(args.kinds).split(",") if part.strip()] or None
    window_ns = getattr(args, "window_ns", 1000)
    summary = Path(args.summary) if getattr(args, "summary", None) else None
    script = getattr(args, "script", None)
    mutate_dut = Path(args.dut) if getattr(args, "dut", None) else None
    src = list(args.src) if getattr(args, "src", None) else None
    generics = list(args.generic) if getattr(args, "generic", None) else None
    accel = getattr(args, "accel", None) or "on"
    if sim == "forkline":
        from tbf.forkline_native import (
            run_forkline_why,
            why_payload_to_cone,
            why_payload_to_counterfactual,
        )

        try:
            res = run_forkline_why(
                tb,
                workdir,
                src=src,
                generics=generics,
                stop=getattr(args, "stop_time", None),
                start_cwd=getattr(args, "_start_cwd", None),
                sig=(signals[0] if signals else None),
                window=(f"{window_ns}ns" if window_ns else None),
                accel=accel,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
            print(f"tbf: whatif: {exc}", file=sys.stderr)
            return 2
        if not isinstance(res.payload, dict):
            msg = (res.stderr or res.stdout or f"forkline why exited {res.returncode}").strip()
            print(f"tbf: whatif: {msg}", file=sys.stderr)
            return 2
        raw_payload = dict(res.payload)
        causes = raw_payload.get("causes")
        root_cause = raw_payload.get("root_cause")
        explicit_proven = raw_payload.get("proven")
        if isinstance(explicit_proven, bool):
            proven = explicit_proven
        else:
            proven = bool(root_cause or (isinstance(causes, list) and len(causes) > 0))
        lines = [f"tbf: whatif {'PROVEN' if proven else 'NO TRIGGER'} mode=forkline_cow tb={tb} sim=forkline"]
        if root_cause:
            lines.append(f"  root_cause: {root_cause}")
        elif isinstance(causes, list) and causes:
            lines.append(f"  causes: {causes[0]}")
        cf_block = why_payload_to_counterfactual(raw_payload)
        cf_block["proven"] = proven
        cone_block = why_payload_to_cone(raw_payload)
        workdir.mkdir(parents=True, exist_ok=True)
        loaded_doc, _explicit = _load_summary(summary, workdir)
        sum_doc = dict(loaded_doc) if loaded_doc else {"schema_version": 2, "totals": {}, "sim": "forkline"}
        sum_doc["counterfactual"] = cf_block
        if cone_block is not None:
            sum_doc["causal_cone"] = cone_block
        if isinstance(raw_payload.get("fail_time_ns"), int):
            sum_doc["first_fail_ns"] = raw_payload["fail_time_ns"]
        _write_summary(workdir, sum_doc)
        out_payload = {
            "status": "PASS" if proven else "FAIL",
            "mode": "forkline_cow",
            "tb": tb,
            "sim": "forkline",
            "proven": proven,
            "forkline": raw_payload,
        }
        emit_format(getattr(args, "format", "human"), lines, out_payload)
        return 0 if proven else 1
    try:
        result = run_whatif(
            tb,
            sim,
            workdir,
            summary=summary,
            signals=signals,
            kinds=kinds,
            window_ns=window_ns,
            src=src,
            generics=generics,
            accel=accel,
            script=script,
            mutate_dut=mutate_dut,
        )
    except ValueError as exc:
        print(f"tbf: whatif: {exc}", file=sys.stderr)
        return 2
    section = counterfactual_section(result.summary or {"counterfactual": result.as_dict()})
    lines = [result.line, *section]
    if result.shrink_script:
        lines.append(f"shrink: {result.shrink_script}")
    payload = dict(result.as_dict())
    payload["status"] = "PASS" if result.proven else "FAIL"
    emit_format(getattr(args, "format", "human"), lines, payload)
    if result.mode == "none":
        return 2
    if result.proven:
        return 0
    return 1
