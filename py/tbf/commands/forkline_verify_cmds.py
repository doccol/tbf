"""Phase 4B CLI handlers backed natively by Forkline (slice, diff, fix, mine, hw-replay, formal, eq, close)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from tbf._common import emit_format, repo_root

__all__ = [
    "cmd_close",
    "cmd_diff",
    "cmd_eq",
    "cmd_fix",
    "cmd_forkline_formal",
    "cmd_hw_replay",
    "cmd_mine",
    "cmd_slice",
]


def _resolve_workdir(args, kind: str, target: str) -> Path:
    explicit = getattr(args, "workdir", None)
    if explicit:
        return Path(explicit).resolve()
    out_arg = getattr(args, "out", None)
    if out_arg:
        p_out = Path(str(out_arg)).resolve()
        if p_out.suffix.lower() in (".smt2", ".btor2", ".json", ".vhd", ".vhdl"):
            return p_out.parent
        return p_out
    stem = Path(str(target)).stem or "design"
    return (repo_root() / "build" / f"tbf-{kind}" / stem).resolve()


def _ensure_parent(path: str | Path | None) -> None:
    if path:
        Path(path).resolve().parent.mkdir(parents=True, exist_ok=True)


def _src_and_generics(args) -> tuple[list[str] | None, list[str] | None]:
    src = list(args.src) if getattr(args, "src", None) else None
    generics = list(args.generic) if getattr(args, "generic", None) else None
    return src, generics


def _write_json_artifact(workdir: Path, filename: str, payload: dict[str, Any]) -> Path:
    workdir.mkdir(parents=True, exist_ok=True)
    dest = workdir / filename
    dest.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return dest


def _emit_err(
    cmd_name: str,
    res,
    args,
    workdir: Path,
    *,
    top: str | None = None,
    src: list[str] | None = None,
) -> int:
    from tbf.forkline_native import emit_forkline_compile_error

    return emit_forkline_compile_error(
        cmd_name,
        res,
        format_name=getattr(args, "format", "human"),
        workdir=workdir,
        top=top,
        src=src,
        start_cwd=getattr(args, "_start_cwd", None),
        accel=getattr(args, "accel", None) or "auto",
    )


def _check_forkline_only(args, cmd_name: str) -> int | None:
    explicit = getattr(args, "_sim_explicit", None)
    if explicit is not None and explicit != "forkline":
        print(
            f"tbf: {cmd_name}: --sim {explicit} is not supported; use forkline",
            file=sys.stderr,
        )
        return 2
    return None


def _resolve_solver_or_error(args, cmd_name: str, *, allow_no_solve: bool = True) -> tuple[bool, str | None, int | None]:
    """Return ``(want_solve, solver_name, err_rc)``."""
    if allow_no_solve and getattr(args, "no_solve", False):
        return False, None, None
    from tbf.forkline_native import find_smt_solver

    raw_pref = getattr(args, "solver", None)
    pref = None if raw_pref in (None, "", "auto") else str(raw_pref)
    sname, _sbin = find_smt_solver(pref)
    if not sname:
        target = pref or "z3/bitwuzla/cvc5"
        print(
            f"tbf: {cmd_name}: SMT solver {target!r} not found (install z3: sudo apt-get install z3)",
            file=sys.stderr,
        )
        return True, None, 2
    return True, sname, None


def cmd_slice(args) -> int:
    """CLI entry for ``tbf verify slice``."""
    from tbf.forkline_native import run_forkline_slice

    bad = _check_forkline_only(args, "slice")
    if bad is not None:
        return bad

    tb = str(getattr(args, "tb", None) or "").strip()
    sig = str(getattr(args, "sig", None) or "").strip()
    if not tb or not sig:
        print("tbf: slice: missing testbench entity or --sig", file=sys.stderr)
        return 2

    workdir = _resolve_workdir(args, "slice", tb)
    src, generics = _src_and_generics(args)

    try:
        res = run_forkline_slice(
            tb,
            workdir,
            sig=sig,
            src=src,
            start_cwd=getattr(args, "_start_cwd", None),
            at=getattr(args, "at", None),
            stop=getattr(args, "stop_time", None),
            depth=getattr(args, "depth", None),
            inject=getattr(args, "inject", None),
            bit=getattr(args, "bit", None),
            at_inject=getattr(args, "at_inject", None),
            generics=generics,
            accel=getattr(args, "accel", None) or "auto",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
        print(f"tbf: slice: {exc}", file=sys.stderr)
        return 2

    if not isinstance(res.payload, dict):
        return _emit_err("slice", res, args, workdir, top=tb, src=src)

    from tbf.rtl_loc import compact_path, read_source_line

    base_cwd = getattr(args, "_start_cwd", None)
    payload = dict(res.payload)
    hops = payload.get("hops") if isinstance(payload.get("hops"), list) else []
    ok = res.returncode == 0 and bool(payload.get("ok", True))
    status = "PASS" if ok else "FAIL"
    _write_json_artifact(workdir, "tbf_slice.json", payload)

    fmt = (getattr(args, "format", "human") or "human").lower()
    if fmt == "llm":
        lines = [f"SLICE {status} tb={tb} sig={payload.get('sig', sig)} hops={len(hops)}"]
        prim_snip: str | None = None
        for h in hops[:6]:
            if isinstance(h, dict):
                disp_f = compact_path(h.get("file"), base_cwd)
                loc = f" {disp_f}:{h['line']}" if (disp_f and h.get("line")) else ""
                lines.append(f"- @{h.get('time_ns', '?')}ns {h.get('path', '?')} [{h.get('kind', '?')}]{loc}")
                if prim_snip is None:
                    snip = h.get("snippet")
                    if snip and h.get("line"):
                        prim_snip = f"{h['line']} | {str(snip).strip()}"[:120]
                    elif h.get("file") and h.get("line"):
                        prim_snip = read_source_line(h["file"], h["line"])
        if prim_snip:
            lines.append(f"src: {prim_snip}")
        lines.append(f"artifact: {workdir / 'tbf_slice.json'}")
        lines = lines[:12]
    else:
        lines = [f"tbf: slice {status} tb={tb} sig={payload.get('sig', sig)} hops={len(hops)}"]
        for h in hops[:8]:
            if isinstance(h, dict):
                lines.append(
                    f"  @{h.get('time_ns', '?')}ns {h.get('path', '?')} [{h.get('kind', '?')}] "
                    f"{h.get('file') or ''}:{h.get('line') or ''}"
                )

    out_payload = {
        "status": status,
        "tb": tb,
        "sim": "forkline",
        "workdir": str(workdir),
        "sig": payload.get("sig", sig),
        "hops": hops,
        "forkline": payload,
    }
    emit_format(fmt, lines, out_payload)
    return 0 if ok else 1


def cmd_diff(args) -> int:
    """CLI entry for ``tbf verify diff``."""
    from tbf.forkline_native import run_forkline_diff
    from tbf.rtl_loc import compact_path, read_source_line

    bad = _check_forkline_only(args, "diff")
    if bad is not None:
        return bad

    tb = str(getattr(args, "tb", None) or "").strip()
    inject = str(getattr(args, "inject", None) or "").strip()
    at = str(getattr(args, "at", None) or "").strip()
    if not tb or not inject or not at:
        print("tbf: diff: missing testbench entity, --inject, or --at", file=sys.stderr)
        return 2

    workdir = _resolve_workdir(args, "diff", tb)
    src, generics = _src_and_generics(args)
    base_cwd = getattr(args, "_start_cwd", None)

    try:
        res = run_forkline_diff(
            tb,
            workdir,
            inject=inject,
            at=at,
            src=src,
            start_cwd=base_cwd,
            stop=getattr(args, "stop_time", None),
            bit=getattr(args, "bit", None),
            sig=getattr(args, "sig", None),
            generics=generics,
            accel=getattr(args, "accel", None) or "auto",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
        print(f"tbf: diff: {exc}", file=sys.stderr)
        return 2

    if not isinstance(res.payload, dict):
        return _emit_err("diff", res, args, workdir, top=tb, src=src)

    payload = dict(res.payload)
    ok = res.returncode == 0 and bool(payload.get("ok", True))
    status = "PASS" if ok else "FAIL"
    _write_json_artifact(workdir, "tbf_diff.json", payload)

    t_div_ns = payload.get("t_div_ns")
    root = payload.get("root") if isinstance(payload.get("root"), dict) else None
    chain = payload.get("chain") if isinstance(payload.get("chain"), list) else []
    divergent = payload.get("divergent_at_t") if isinstance(payload.get("divergent_at_t"), list) else []

    fmt = (getattr(args, "format", "human") or "human").lower()
    if fmt == "llm":
        lines = [
            f"DIFF {status} tb={tb} inject={inject}@{at} t_div_ns={t_div_ns} "
            f"chain={len(chain)} class={payload.get('class', 'none')}"
        ]
        if root:
            disp_f = compact_path(root.get("file"), base_cwd)
            loc = f"{disp_f}:{root['line']} " if (disp_f and root.get("line")) else ""
            lines.append(f"root: {loc}{root.get('path', '?')} @{root.get('t_ns', '?')}ns")
            snip = root.get("snippet")
            src_ln = f"{root['line']} | {str(snip).strip()}"[:120] if (snip and root.get("line")) else read_source_line(root.get("file"), root.get("line"))
            if src_ln:
                lines.append(f"src: {src_ln}")
        for h in chain[:4]:
            if isinstance(h, dict):
                df = compact_path(h.get("file"), base_cwd)
                hloc = f" {df}:{h['line']}" if (df and h.get("line")) else ""
                lines.append(f"- @{h.get('time_ns', '?')}ns {h.get('path', '?')}{hloc}")
        lines.append(f"artifact: {workdir / 'tbf_diff.json'}")
        lines = lines[:12]
    else:
        lines = [
            f"tbf: diff {status} tb={tb} inject={inject}@{at} t_div_ns={t_div_ns} "
            f"chain={len(chain)} class={payload.get('class', 'none')}"
        ]
        if root:
            lines.append(
                f"  root: {root.get('path', '?')} @{root.get('t_ns', '?')}ns "
                f"{root.get('file') or ''}:{root.get('line') or ''}"
            )

    out_payload = {
        "status": status,
        "tb": tb,
        "sim": "forkline",
        "workdir": str(workdir),
        "t_div_ns": t_div_ns,
        "root": root,
        "chain": chain,
        "divergent_at_t": divergent,
        "forkline": payload,
    }
    emit_format(fmt, lines, out_payload)
    return 0 if ok else 1


def cmd_fix(args) -> int:
    """CLI entry for ``tbf verify fix``."""
    from tbf.forkline_native import run_forkline_fix
    from tbf.rtl_loc import compact_path

    bad = _check_forkline_only(args, "fix")
    if bad is not None:
        return bad

    top = str(getattr(args, "tb", None) or "").strip()
    if not top:
        print("tbf: fix: missing testbench or DUT entity", file=sys.stderr)
        return 2

    psl = bool(getattr(args, "psl", False))
    prove = bool(getattr(args, "prove", False))
    solver: str | None = None
    if psl or prove:
        _want, solver, err_rc = _resolve_solver_or_error(args, "fix", allow_no_solve=False)
        if err_rc is not None:
            return err_rc

    workdir = _resolve_workdir(args, "fix", top)
    src, generics = _src_and_generics(args)
    base_cwd = getattr(args, "_start_cwd", None)

    try:
        res = run_forkline_fix(
            top,
            workdir,
            src=src,
            start_cwd=base_cwd,
            stop=getattr(args, "stop_time", None),
            scope=getattr(args, "scope", None),
            file_filter=getattr(args, "file_filter", None),
            psl=psl,
            prove=prove,
            solver=solver,
            cycles=getattr(args, "cycles", None),
            max_candidates=getattr(args, "max_candidates", None),
            find_all=bool(getattr(args, "find_all", False)),
            apply=bool(getattr(args, "apply", False)),
            generics=generics,
            accel=getattr(args, "accel", None) or "auto",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
        print(f"tbf: fix: {exc}", file=sys.stderr)
        return 2

    if not isinstance(res.payload, dict):
        return _emit_err("fix", res, args, workdir, top=top, src=src)

    payload = dict(res.payload)
    patches = payload.get("patches") if isinstance(payload.get("patches"), list) else []
    already_passing = bool(payload.get("already_passing", False))
    ok = already_passing or bool(patches)
    status = "PASS" if ok else "FAIL"
    _write_json_artifact(workdir, "tbf_fix.json", payload)

    fmt = (getattr(args, "format", "human") or "human").lower()
    if fmt == "llm":
        lines = [
            f"FIX {status} top={top} already_passing={already_passing} "
            f"patches={len(patches)} tested={payload.get('candidates_tested', 0)}"
        ]
        for p in patches[:3]:
            if isinstance(p, dict):
                disp_f = compact_path(p.get("file"), base_cwd) or str(p.get("file") or "?")
                lines.append(f"patch: {disp_f}:{p.get('line', '?')} rule={p.get('rule', '?')}")
                if p.get("original_line"):
                    lines.append(f"  - {str(p['original_line']).strip()[:120]}")
                if p.get("patched_line"):
                    lines.append(f"  + {str(p['patched_line']).strip()[:120]}")
        if not ok:
            lines.append(f"next: inspect {workdir / 'tbf_fix.json'} or try --cycles / --scope")
        lines.append(f"artifact: {workdir / 'tbf_fix.json'}")
        lines = lines[:12]
    else:
        lines = [
            f"tbf: fix {status} top={top} already_passing={already_passing} "
            f"patches={len(patches)} tested={payload.get('candidates_tested', 0)}"
        ]
        for p in patches[:3]:
            if isinstance(p, dict):
                lines.append(f"  patch {p.get('file', '?')}:{p.get('line', '?')} rule={p.get('rule', '?')}")

    out_payload = {
        "status": status,
        "top": top,
        "sim": "forkline",
        "workdir": str(workdir),
        "already_passing": already_passing,
        "fixed": bool(patches),
        "patches": patches,
        "candidates_tested": payload.get("candidates_tested", 0),
        "forkline": payload,
    }
    emit_format(fmt, lines, out_payload)
    return 0 if ok else 1


def cmd_mine(args) -> int:
    """CLI entry for ``tbf verify mine``."""
    from tbf.forkline_native import run_forkline_mine

    bad = _check_forkline_only(args, "mine")
    if bad is not None:
        return bad

    tb = str(getattr(args, "tb", None) or "").strip()
    if not tb:
        print("tbf: mine: missing testbench entity", file=sys.stderr)
        return 2

    workdir = _resolve_workdir(args, "mine", tb)
    src, generics = _src_and_generics(args)
    emit_hw_monitor = getattr(args, "emit_hw_monitor", None)
    _ensure_parent(emit_hw_monitor)

    try:
        res = run_forkline_mine(
            tb,
            workdir,
            src=src,
            start_cwd=getattr(args, "_start_cwd", None),
            scope=getattr(args, "scope", None),
            clock=getattr(args, "clock", None),
            reset=getattr(args, "reset", None),
            start=getattr(args, "start", None),
            stop=getattr(args, "stop_time", None),
            rank_mutants=bool(getattr(args, "rank_mutants", False)),
            max_mutants=getattr(args, "max_mutants", None),
            emit_hw_monitor=emit_hw_monitor,
            monitor_entity=getattr(args, "monitor_entity", None),
            top_n=getattr(args, "top_n", None),
            generics=generics,
            accel=getattr(args, "accel", None) or "auto",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
        print(f"tbf: mine: {exc}", file=sys.stderr)
        return 2

    if not isinstance(res.payload, dict):
        return _emit_err("mine", res, args, workdir, top=tb, src=src)

    payload = dict(res.payload)
    invs = payload.get("invariants") if isinstance(payload.get("invariants"), list) else []
    inv_count = int(payload.get("invariants_count") if payload.get("invariants_count") is not None else len(invs))
    ok = res.returncode == 0
    status = "PASS" if ok else "FAIL"
    _write_json_artifact(workdir, "tbf_mine.json", payload)

    fmt = (getattr(args, "format", "human") or "human").lower()
    if fmt == "llm":
        lines = [
            f"MINE {status} tb={tb} samples={payload.get('samples', 0)} "
            f"signals={payload.get('signals_observed', 0)} invariants={inv_count}"
        ]
        for inv in invs[:6]:
            if isinstance(inv, dict):
                lines.append(f"- {inv.get('text') or inv.get('expr') or inv}"[:160])
        if emit_hw_monitor:
            lines.append(f"hw_monitor: {emit_hw_monitor}")
        lines.append(f"artifact: {workdir / 'tbf_mine.json'}")
        lines = lines[:12]
    else:
        lines = [
            f"tbf: mine {status} tb={tb} samples={payload.get('samples', 0)} "
            f"signals={payload.get('signals_observed', 0)} invariants={inv_count}"
        ]
        for inv in invs[:8]:
            if isinstance(inv, dict):
                lines.append(f"  {inv.get('text') or inv.get('expr') or inv}")

    out_payload = {
        "status": status,
        "tb": tb,
        "sim": "forkline",
        "workdir": str(workdir),
        "samples": payload.get("samples", 0),
        "signals_observed": payload.get("signals_observed", 0),
        "invariants_count": inv_count,
        "invariants": invs,
        "emit_hw_monitor": getattr(args, "emit_hw_monitor", None),
        "forkline": payload,
    }
    emit_format(fmt, lines, out_payload)
    return 0 if ok else 1


def cmd_hw_replay(args) -> int:
    """CLI entry for ``tbf verify hw-replay``."""
    from tbf.forkline_native import run_forkline_hw_replay

    bad = _check_forkline_only(args, "hw-replay")
    if bad is not None:
        return bad

    capture = getattr(args, "capture", None)
    if not capture:
        print("tbf: hw-replay: missing --capture FILE", file=sys.stderr)
        return 2

    top_raw = getattr(args, "tb", None) or getattr(args, "tb_flag", None)
    top = str(top_raw).strip() if top_raw else None
    target_label = top or Path(str(capture)).stem
    workdir = _resolve_workdir(args, "hw-replay", target_label)
    src, generics = _src_and_generics(args)
    emit_tb = getattr(args, "emit_tb", None)
    _ensure_parent(emit_tb)

    try:
        res = run_forkline_hw_replay(
            capture,
            workdir,
            top=top,
            src=src,
            start_cwd=getattr(args, "_start_cwd", None),
            scope=getattr(args, "scope", None),
            tick_ns=getattr(args, "tick_ns", None),
            start=getattr(args, "start", None),
            skip=getattr(args, "skip", None),
            maps=list(getattr(args, "maps", None) or []) or None,
            emit_tb=emit_tb,
            generics=generics,
            accel=getattr(args, "accel", None) or "auto",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
        print(f"tbf: hw-replay: {exc}", file=sys.stderr)
        return 2

    if res.payload is None:
        if top is None and res.returncode == 0:
            payload: dict[str, Any] = {"ok": True, "capture": str(capture), "summary": (res.stdout or "").strip()}
        else:
            return _emit_err("hw-replay", res, args, workdir, top=top, src=src)
    else:
        payload = dict(res.payload)

    ok = res.returncode == 0 and bool(payload.get("ok", True))
    status = "PASS" if ok else "FAIL"
    _write_json_artifact(workdir, "tbf_hw_replay.json", payload)

    tb_out = payload.get("tb_out") or (str(emit_tb) if emit_tb else None)
    fmt = (getattr(args, "format", "human") or "human").lower()
    if fmt == "llm":
        lines = [
            f"HW-REPLAY {status} capture={Path(str(capture)).name} top={top or '-'} tb_out={tb_out or '-'}"
        ]
        if tb_out:
            lines.append(f"tb_out: {tb_out}")
        lines.append(f"artifact: {workdir / 'tbf_hw_replay.json'}")
    else:
        lines = [
            f"tbf: hw-replay {status} capture={Path(str(capture)).name} "
            f"top={top or '-'} tb_out={tb_out or '-'}"
        ]
    out_payload = {
        "status": status,
        "capture": str(capture),
        "top": top,
        "sim": "forkline",
        "workdir": str(workdir),
        "tb_out": tb_out,
        "forkline": payload,
    }
    emit_format(fmt, lines, out_payload)
    return 0 if ok else 1


def cmd_forkline_formal(args) -> int:
    """CLI entry for ``tbf verify formal --sim forkline`` (BMC, k-induction, PSL, reachability)."""
    from tbf.forkline_native import run_forkline_formal
    from tbf.workspace import entity_in_file

    top = str(getattr(args, "top", None) or "").strip()
    path_raw = getattr(args, "path", None)
    src, generics = _src_and_generics(args)

    if path_raw:
        p = Path(str(path_raw))
        if p.is_file() and p.suffix.lower() in (".vhd", ".vhdl"):
            if not top:
                top = entity_in_file(p) or p.stem
            resolved_p = str(p.resolve())
            if src is None:
                src = [resolved_p]
            elif resolved_p not in {str(Path(s).resolve()) for s in src}:
                src = [resolved_p, *src]
        elif not top:
            top = p.name

    if not top:
        print("tbf: formal: specify top entity via --top <ENTITY> or VHDL path", file=sys.stderr)
        return 2

    prove = bool(getattr(args, "prove", False))
    if prove and bool(getattr(args, "no_solve", False)):
        print("tbf: formal: --prove requires an SMT solver (cannot combine with --no-solve)", file=sys.stderr)
        return 2

    want_solve, solver, err_rc = _resolve_solver_or_error(args, "formal", allow_no_solve=True)
    if err_rc is not None:
        return err_rc

    workdir = _resolve_workdir(args, "formal", top)
    workdir.mkdir(parents=True, exist_ok=True)
    psl = bool(getattr(args, "psl", False))
    target = getattr(args, "target", None)
    smt2_out = None
    out_arg = getattr(args, "workdir", None) or getattr(args, "out", None)
    if not want_solve and out_arg:
        p_out = Path(str(out_arg)).resolve()
        smt2_out = str(p_out) if p_out.suffix.lower() == ".smt2" else str(p_out / f"{top}.smt2")
    btor2_out = getattr(args, "btor2", None)
    _ensure_parent(smt2_out)
    _ensure_parent(btor2_out)

    try:
        res = run_forkline_formal(
            top,
            workdir,
            src=src,
            start_cwd=getattr(args, "_start_cwd", None),
            cycles=getattr(args, "cycles", None),
            psl=psl,
            prove=prove,
            from_sim_cycles=getattr(args, "from_sim_cycles", None),
            target=target,
            clock=getattr(args, "clock", None),
            solver=solver,
            verify_witness=bool(getattr(args, "verify_witness", False)),
            allow_partial=bool(getattr(args, "allow_partial", False)),
            smt2_out=smt2_out,
            btor2_out=btor2_out,
            generics=generics,
            accel=getattr(args, "accel", None) or "auto",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
        print(f"tbf: formal: {exc}", file=sys.stderr)
        return 2

    if not isinstance(res.payload, dict):
        return _emit_err("formal", res, args, workdir, top=top, src=src)

    payload = dict(res.payload)
    solver_status = str(payload.get("solver_status") or payload.get("status") or "").strip().lower()
    psl_props = int(payload.get("psl_props") or 0)
    no_psl_parsed = bool(psl and want_solve and not target and res.returncode == 0 and psl_props == 0)

    _write_json_artifact(workdir, "tbf_formal.json", payload)

    mode = "k-induction" if prove else ("bmc-emit" if not want_solve else "bmc")
    fmt = (getattr(args, "format", "human") or "human").lower()

    if no_psl_parsed:
        err_msg = (
            f"no PSL properties parsed by forkline for {top} (psl_props=0); "
            "check '-- psl' syntax (e.g. 'always (<expr>)')"
        )
        if fmt == "llm":
            lines = [
                f"FORMAL ERROR top={top} mode={mode} psl_props=0",
                f"error: {err_msg}",
                f"artifact: {workdir / 'tbf_formal.json'}",
            ]
        else:
            lines = [f"tbf: formal ERROR top={top}: {err_msg}"]
        out_payload = {
            "status": "ERROR",
            "top": top,
            "sim": "forkline",
            "mode": mode,
            "solver": payload.get("solver") or solver,
            "solver_status": solver_status,
            "psl_props": 0,
            "error": err_msg,
            "workdir": str(workdir),
            "forkline": payload,
        }
        emit_format(fmt, lines, out_payload)
        return 2

    if prove:
        ok = res.returncode == 0 and solver_status == "proved"
    elif not want_solve:
        ok = res.returncode == 0
    elif target:
        ok = res.returncode == 0 and solver_status == "sat"
    elif psl:
        ok = res.returncode == 0 and solver_status == "unsat"
    else:
        ok = res.returncode == 0 and solver_status in ("unsat", "proved")

    status = "PASS" if ok else "FAIL"

    from tbf.rtl_loc import locate_psl_assertions, locate_signal

    base_cwd = getattr(args, "_start_cwd", None)
    loc_srcs = list(src or []) or [
        tok for tok in res.argv[1:] if not tok.startswith("-") and tok.lower().endswith((".vhd", ".vhdl")) and "forkline-tbf" not in tok
    ]
    loc_info: dict[str, Any] | None = None
    if not ok and loc_srcs:
        if psl:
            psl_hits = locate_psl_assertions(loc_srcs, top=top, base_cwd=base_cwd)
            if psl_hits:
                fprop = str(payload.get("failing_property") or "").strip().lower()
                if fprop:
                    matched = next(
                        (h for h in psl_hits if fprop in h["property"].lower() or h["property"].lower() in fprop),
                        None,
                    )
                    loc_info = matched or psl_hits[0]
                else:
                    loc_info = psl_hits[0]
        elif target:
            tsig = str(target).split("=", 1)[0].strip()
            loc_info = locate_signal(tsig, loc_srcs, base_cwd=base_cwd)

    if fmt == "llm":
        lines = [
            f"FORMAL {status} top={top} mode={mode} status={solver_status or '-'} "
            f"solver={payload.get('solver') or solver or 'none'} psl_props={psl_props}"
        ]
        if loc_info:
            prop_s = f": {loc_info['property'][:120]}" if loc_info.get("property") else ""
            lines.append(f"- {loc_info['display_file']}:{loc_info['line']}{prop_s}")
            if loc_info.get("snippet"):
                lines.append(f"src: {loc_info['snippet']}")
        if payload.get("failing_property"):
            lines.append(f"failing_property: {payload['failing_property']}")
        if payload.get("witness_cycle") is not None:
            lines.append(f"witness_cycle: {payload['witness_cycle']}")
        if not ok:
            lines.append(f"next: inspect {workdir / 'tbf_formal.json'} or try: tbf verify fix {top} --psl")
        lines.append(f"artifact: {workdir / 'tbf_formal.json'}")
        lines = lines[:12]
    else:
        lines = [
            f"tbf: formal {status} top={top} mode={mode} status={solver_status or '-'} "
            f"solver={payload.get('solver') or solver or 'none'} psl_props={psl_props}"
        ]
    out_payload = {
        "status": status,
        "top": top,
        "sim": "forkline",
        "mode": mode,
        "solver": payload.get("solver") or solver,
        "solver_status": solver_status,
        "location": loc_info,
        "workdir": str(workdir),
        "forkline": payload,
    }
    emit_format(fmt, lines, out_payload)
    return 0 if ok else 1


def cmd_eq(args) -> int:
    """CLI entry for ``tbf verify eq``."""
    from tbf.forkline_native import run_forkline_eq
    from tbf.rtl_loc import locate_entity_output_assignment

    bad = _check_forkline_only(args, "eq")
    if bad is not None:
        return bad

    ref = str(getattr(args, "ref", None) or "").strip()
    impl = str(getattr(args, "impl", None) or "").strip()
    if not ref or not impl:
        print("tbf: eq: missing --ref or --impl entity", file=sys.stderr)
        return 2

    want_solve, solver, err_rc = _resolve_solver_or_error(args, "eq", allow_no_solve=True)
    if err_rc is not None:
        return err_rc

    workdir = _resolve_workdir(args, "eq", f"{ref}_vs_{impl}")
    workdir.mkdir(parents=True, exist_ok=True)
    src, generics = _src_and_generics(args)
    base_cwd = getattr(args, "_start_cwd", None)
    smt2_out: str | None = None
    if not want_solve:
        out_raw = getattr(args, "out", None)
        if out_raw and str(out_raw).lower().endswith(".smt2"):
            smt2_out = str(Path(str(out_raw)).resolve())
        else:
            smt2_out = str(workdir / f"{ref}_vs_{impl}.smt2")
        _ensure_parent(smt2_out)

    try:
        res = run_forkline_eq(
            ref,
            impl,
            workdir,
            src=src,
            start_cwd=base_cwd,
            ref_arch=getattr(args, "ref_arch", None),
            impl_arch=getattr(args, "impl_arch", None),
            cycles=getattr(args, "cycles", None),
            prove=bool(getattr(args, "prove", False)),
            outputs=list(getattr(args, "output", None) or []) or None,
            clock=getattr(args, "clock", None),
            solver=solver,
            no_solve=not want_solve,
            smt2_out=smt2_out,
            generics=generics,
            accel=getattr(args, "accel", None) or "auto",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
        print(f"tbf: eq: {exc}", file=sys.stderr)
        return 2

    if not isinstance(res.payload, dict):
        if not want_solve and res.returncode == 0:
            payload = {"ref": ref, "impl": impl, "status": "emitted", "smt2": res.stdout}
        else:
            return _emit_err("eq", res, args, workdir, top=ref, src=src)
    else:
        payload = dict(res.payload)

    ok = res.returncode == 0
    status = "PASS" if ok else "FAIL"
    _write_json_artifact(workdir, "tbf_eq.json", payload)

    eq_status = str(payload.get("status") or ("emitted" if not want_solve else "unknown"))
    matched_in = payload.get("matched_inputs") or []
    matched_out = payload.get("matched_outputs") or []
    loc_srcs = list(src or []) or [
        tok for tok in res.argv[1:] if not tok.startswith("-") and tok.lower().endswith((".vhd", ".vhdl")) and "forkline-tbf" not in tok
    ]
    impl_loc: dict[str, Any] | None = None
    ref_loc: dict[str, Any] | None = None
    if not ok and loc_srcs:
        out_ports = [str(x) for x in matched_out] if matched_out else None
        impl_loc = locate_entity_output_assignment(impl, out_ports, loc_srcs, base_cwd=base_cwd)
        ref_loc = locate_entity_output_assignment(ref, out_ports, loc_srcs, base_cwd=base_cwd)

    fmt = (getattr(args, "format", "human") or "human").lower()
    if fmt == "llm":
        lines = [
            f"EQ {status} ref={ref} impl={impl} result={eq_status} "
            f"solver={payload.get('solver') or solver or 'none'} cycles={payload.get('cycles', '-')} wall_ms={payload.get('wall_ms', 0)}"
        ]
        if matched_in or matched_out:
            lines.append(f"ports: in=[{','.join(str(x) for x in matched_in)}] out=[{','.join(str(x) for x in matched_out)}]")
        if impl_loc:
            lines.append(f"impl: {impl_loc['display_file']}:{impl_loc['line']} (port {impl_loc['port']})")
            if impl_loc.get("snippet"):
                lines.append(f"src: {impl_loc['snippet']}")
        if ref_loc:
            lines.append(f"ref: {ref_loc['display_file']}:{ref_loc['line']} (port {ref_loc['port']})")
        if not ok:
            lines.append(
                f"hint: equivalence failed for {ref} vs {impl} on out=[{','.join(str(x) for x in matched_out)}] within {payload.get('cycles', '?')} cycle(s)"
            )
            lines.append(f"next: narrow comparison with --output <PORT> or inspect {workdir / 'tbf_eq.json'}")
        lines.append(f"artifact: {workdir / 'tbf_eq.json'}")
        lines = lines[:12]
    else:
        lines = [
            f"tbf: eq {status} ref={ref} impl={impl} result={eq_status} solver={payload.get('solver') or solver or 'none'}"
        ]
    out_payload = {
        "status": status,
        "ref": ref,
        "impl": impl,
        "sim": "forkline",
        "eq_status": eq_status,
        "solver": payload.get("solver") or solver,
        "impl_location": impl_loc,
        "ref_location": ref_loc,
        "workdir": str(workdir),
        "forkline": payload,
    }
    emit_format(fmt, lines, out_payload)
    return 0 if ok else 1


def cmd_close(args) -> int:
    """CLI entry for ``tbf verify close``."""
    from tbf.forkline_native import run_forkline_close

    bad = _check_forkline_only(args, "close")
    if bad is not None:
        return bad

    top = str(getattr(args, "tb", None) or "").strip()
    cov = getattr(args, "cov", None)
    if not top or not cov:
        print("tbf: close: missing top entity or --cov <.fcov.json>", file=sys.stderr)
        return 2

    want_solve, solver, err_rc = _resolve_solver_or_error(args, "close", allow_no_solve=True)
    if err_rc is not None:
        return err_rc

    workdir = _resolve_workdir(args, "close", top)
    src, generics = _src_and_generics(args)
    out_dir = getattr(args, "out_dir", None) or getattr(args, "out", None) or str(workdir / "closure")
    Path(out_dir).mkdir(parents=True, exist_ok=True)

    try:
        res = run_forkline_close(
            top,
            workdir,
            cov=cov,
            src=src,
            start_cwd=getattr(args, "_start_cwd", None),
            cycles=getattr(args, "cycles", None),
            solver=solver if want_solve else None,
            out_dir=out_dir,
            generics=generics,
            accel=getattr(args, "accel", None) or "auto",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
        print(f"tbf: close: {exc}", file=sys.stderr)
        return 2

    if not isinstance(res.payload, dict):
        return _emit_err("close", res, args, workdir, top=top, src=src)

    payload = dict(res.payload)
    ok = res.returncode == 0
    status = "PASS" if ok else "FAIL"
    _write_json_artifact(workdir, "tbf_close.json", payload)

    holes_found = int(payload.get("holes_found") or 0)
    sat_witnesses = int(payload.get("sat_witnesses") or 0)
    replay_verified = int(payload.get("replay_verified") or 0)
    unsat = int(payload.get("unsat_unreachable") or 0)
    holes = payload.get("holes") if isinstance(payload.get("holes"), list) else []

    fmt = (getattr(args, "format", "human") or "human").lower()
    if fmt == "llm":
        lines = [
            f"CLOSE {status} top={top} holes={holes_found} sat={sat_witnesses} "
            f"replay_verified={replay_verified} unsat={unsat}"
        ]
        for h in holes[:4]:
            if isinstance(h, dict):
                lines.append(f"- {h.get('signal', '?')}={h.get('target_state', '?')} [{h.get('status', '?')}]")
        lines.append(f"out_dir: {out_dir}")
        lines.append(f"artifact: {workdir / 'tbf_close.json'}")
        lines = lines[:12]
    else:
        lines = [
            f"tbf: close {status} top={top} holes={holes_found} sat={sat_witnesses} "
            f"replay_verified={replay_verified} unsat={unsat}"
        ]
    out_payload = {
        "status": status,
        "top": top,
        "sim": "forkline",
        "workdir": str(workdir),
        "out_dir": str(out_dir),
        "holes_found": holes_found,
        "sat_witnesses": sat_witnesses,
        "replay_verified": replay_verified,
        "unsat_unreachable": unsat,
        "forkline": payload,
    }
    emit_format(fmt, lines, out_payload)
    return 0 if ok else 2
