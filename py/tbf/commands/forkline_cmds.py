"""CLI command handlers powered natively by Forkline's Rust/JIT engine."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from tbf._common import emit_format, move_aside, repo_root

__all__ = [
    "cmd_cdc",
    "cmd_chaos",
    "cmd_forkline_fault",
    "cmd_forkline_fuzz",
]


def _resolve_workdir(args, kind: str, target: str) -> Path:
    explicit = getattr(args, "workdir", None) or getattr(args, "out", None)
    if explicit:
        return Path(explicit).resolve()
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


def cmd_cdc(args) -> int:
    """CLI entry for ``tbf verify cdc``."""
    from tbf.forkline_native import run_forkline_cdc

    bad = _check_forkline_only(args, "cdc")
    if bad is not None:
        return bad

    top = str(getattr(args, "tb", None) or "").strip()
    if not top:
        print("tbf: cdc: missing top entity", file=sys.stderr)
        return 2

    workdir = _resolve_workdir(args, "cdc", top)
    src, generics = _src_and_generics(args)
    related_raw = list(getattr(args, "related_clocks", None) or [])
    related_clocks = [str(part).strip() for part in related_raw if str(part).strip()]
    waive = [str(w).strip() for w in (getattr(args, "waive", None) or []) if str(w).strip()]

    try:
        res = run_forkline_cdc(
            top,
            workdir,
            src=src,
            start_cwd=getattr(args, "_start_cwd", None),
            related_clocks=related_clocks or None,
            sdc=getattr(args, "sdc", None),
            waive=waive or None,
            async_inputs=bool(getattr(args, "async_inputs", False)),
            generics=generics,
            accel=getattr(args, "accel", None) or "auto",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
        print(f"tbf: cdc: {exc}", file=sys.stderr)
        return 2

    if not isinstance(res.payload, dict):
        return _emit_err("cdc", res, args, workdir, top=top, src=src)

    payload = dict(res.payload)
    findings = payload.get("findings") if isinstance(payload.get("findings"), list) else []
    findings_total = int(payload.get("findings_total") if payload.get("findings_total") is not None else len(findings))
    crossings_total = int(payload.get("crossings_total") or 0)
    waived = int(payload.get("waived") or 0)
    domains = payload.get("domains") if isinstance(payload.get("domains"), list) else []
    clean = bool(payload.get("ok", findings_total == 0)) and findings_total == 0 and res.returncode == 0
    status = "PASS" if clean else "FAIL"

    _write_json_artifact(workdir, "tbf_cdc.json", payload)

    lines = [
        f"tbf: cdc {status} top={top} domains={len(domains)} crossings={crossings_total} findings={findings_total} waived={waived}"
    ]
    for item in findings[:8]:
        if isinstance(item, dict):
            loc = ""
            if item.get("file") and item.get("line"):
                p_f = Path(str(item["file"]))
                try:
                    disp_f = p_f.resolve().relative_to(Path.cwd().resolve()).as_posix()
                except (OSError, ValueError):
                    disp_f = p_f.name if not p_f.parent.name else f"{p_f.parent.name}/{p_f.name}"
                loc = f"{disp_f}:{item['line']} "
            lines.append(
                f"  [{item.get('severity', '?')}] {loc}{item.get('class', 'cdc')} "
                f"{item.get('src', '?')} -> {item.get('dst', '?')}: {item.get('detail', '')}"
            )

    out_payload = {
        "status": status,
        "top": top,
        "sim": "forkline",
        "workdir": str(workdir),
        "domains": domains,
        "crossings_total": crossings_total,
        "findings_total": findings_total,
        "waived": waived,
        "findings": findings,
        "forkline": payload,
    }
    emit_format(getattr(args, "format", "human"), lines, out_payload)
    return 0 if clean else 1


def cmd_chaos(args) -> int:
    """CLI entry for ``tbf verify chaos``."""
    from tbf.forkline_native import run_forkline_chaos

    bad = _check_forkline_only(args, "chaos")
    if bad is not None:
        return bad

    tb = str(getattr(args, "tb", None) or "").strip()
    if not tb:
        print("tbf: chaos: missing testbench entity", file=sys.stderr)
        return 2

    workdir = _resolve_workdir(args, "chaos", tb)
    src, generics = _src_and_generics(args)
    qual = [str(q).strip() for q in (getattr(args, "qual", None) or []) if str(q).strip()]

    try:
        res = run_forkline_chaos(
            tb,
            workdir,
            src=src,
            start_cwd=getattr(args, "_start_cwd", None),
            scope=getattr(args, "scope", None),
            at=getattr(args, "at", None),
            stop=getattr(args, "stop_time", None),
            xprop=bool(getattr(args, "xprop", True)),
            rdw=bool(getattr(args, "rdw", False)),
            seeds=getattr(args, "seeds", None),
            qual=qual or None,
            observe=getattr(args, "observe", None),
            generics=generics,
            accel=getattr(args, "accel", None) or "auto",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
        print(f"tbf: chaos: {exc}", file=sys.stderr)
        return 2

    if not isinstance(res.payload, dict):
        return _emit_err("chaos", res, args, workdir, top=tb, src=src)

    payload = dict(res.payload)
    divergences = payload.get("divergences") if isinstance(payload.get("divergences"), list) else []
    div_count = int(
        payload.get("divergences_count") if payload.get("divergences_count") is not None else len(divergences)
    )
    rdw_collisions = int(payload.get("rdw_collisions") or 0)
    targets_count = int(payload.get("targets_count") or 0)
    clean = (
        bool(payload.get("ok", div_count == 0 and rdw_collisions == 0))
        and div_count == 0
        and rdw_collisions == 0
        and res.returncode == 0
    )
    status = "PASS" if clean else "FAIL"

    _write_json_artifact(workdir, "tbf_chaos.json", payload)

    lines = [
        f"tbf: chaos {status} tb={tb} targets={targets_count} divergences={div_count} rdw_collisions={rdw_collisions}"
    ]
    for item in divergences[:8]:
        if isinstance(item, dict):
            lines.append(
                f"  divergence {item.get('path', '?')} pair={item.get('pair', '?')} "
                f"@{item.get('first_time_ns', '?')}ns ({item.get('val_a', '?')} vs {item.get('val_b', '?')})"
            )

    out_payload = {
        "status": status,
        "tb": tb,
        "sim": "forkline",
        "workdir": str(workdir),
        "targets_count": targets_count,
        "divergences_count": div_count,
        "rdw_collisions": rdw_collisions,
        "divergences": divergences,
        "forkline": payload,
    }
    emit_format(getattr(args, "format", "human"), lines, out_payload)
    return 0 if clean else 1


def cmd_forkline_fault(args) -> int:
    """CLI entry for ``tbf verify fault --sim forkline`` (both single fault and ``--campaign``)."""
    from tbf.forkline_native import run_forkline_fault, run_forkline_mutate
    from tbf.workspace import entity_in_file

    tb = str(getattr(args, "tb", None) or "").strip()
    if not tb:
        print("tbf: fault: missing testbench entity", file=sys.stderr)
        return 2

    workdir = _resolve_workdir(args, "fault", tb)
    src, generics = _src_and_generics(args)
    accel = getattr(args, "accel", None) or "auto"
    stop = getattr(args, "stop_time", None)

    if getattr(args, "campaign", False):
        budget = getattr(args, "budget", 0)
        max_mutants = int(budget) if budget and int(budget) > 0 else None
        min_score = getattr(args, "min_score", None)
        jobs = getattr(args, "jobs", None)
        elim_equiv_raw = getattr(args, "elim_equiv", None)
        elim_solver: str | None = None
        if elim_equiv_raw is not None and elim_equiv_raw is not False:
            from tbf.forkline_native import find_smt_solver

            pref = None if elim_equiv_raw in ("auto", True, "") else str(elim_equiv_raw)
            sname, _sbin = find_smt_solver(pref)
            if not sname:
                target = pref or "z3/bitwuzla/cvc5"
                print(
                    f"tbf: fault: --elim-equiv requested SMT solver {target!r}, none found (install z3)",
                    file=sys.stderr,
                )
                return 2
            elim_solver = sname
        eq_cycles = getattr(args, "eq_cycles", None)
        eq_bounded = bool(getattr(args, "eq_bounded", False))
        dut_raw = getattr(args, "dut", None)
        dut_entity: str | None = None
        file_filter: str | None = None
        if dut_raw:
            dut_path = Path(str(dut_raw))
            if dut_path.is_file():
                file_filter = dut_path.name
                dut_entity = entity_in_file(dut_path) or dut_path.stem
                resolved_dut = str(dut_path.resolve())
                if src is not None and resolved_dut not in {str(Path(s).resolve()) for s in src}:
                    src = [resolved_dut, *src]
            elif dut_path.suffix.lower() in (".vhd", ".vhdl"):
                file_filter = dut_path.name
                dut_entity = dut_path.stem
            else:
                dut_entity = dut_path.name
        try:
            res = run_forkline_mutate(
                tb,
                workdir,
                src=src,
                start_cwd=getattr(args, "_start_cwd", None),
                dut=dut_entity,
                stop=stop,
                elim_equiv=elim_solver,
                eq_cycles=eq_cycles,
                eq_bounded=eq_bounded,
                max_mutants=max_mutants,
                min_score=min_score,
                jobs=jobs,
                file_filter=file_filter,
                generics=generics,
                accel=accel,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
            print(f"tbf: fault: {exc}", file=sys.stderr)
            return 2

        if not isinstance(res.payload, dict):
            return _emit_err("fault", res, args, workdir, top=tb, src=src)

        payload = dict(res.payload)
        total = int(payload.get("total_mutants") or 0)
        killed = int(payload.get("killed") or 0)
        survived_dist = int(payload.get("survived_distinguishable") or 0)
        survived = int(payload.get("survived") or 0) + survived_dist
        compile_errors = int(payload.get("compile_errors") or 0)
        equivalent_proved = int(payload.get("equivalent_proved") or 0)
        timeouts = int(payload.get("timeouts") or 0)
        valid = max(0, killed + survived)
        score = payload.get("mutation_score_pct")
        passed = bool(payload.get("ok", res.returncode == 0)) and res.returncode == 0
        if min_score is not None and score is not None and float(score) < float(min_score):
            passed = False
        status = "PASS" if passed else "FAIL"

        _write_json_artifact(workdir, "tbf_mutate.json", payload)

        from tbf.campaign import write_report

        raw_survivors = payload.get("survivors")
        if not isinstance(raw_survivors, list) and isinstance(payload.get("mutants"), list):
            raw_survivors = [
                m
                for m in payload["mutants"]
                if isinstance(m, dict) and m.get("status") in ("survived", "survived_distinguishable")
            ]
        survivor_rows = []
        for row in raw_survivors or []:
            if isinstance(row, dict):
                survivor_rows.append(
                    {
                        "line": row.get("line", ""),
                        "op": row.get("op") or row.get("operator") or "",
                        "orig": row.get("orig") or row.get("original") or "",
                        "repl": row.get("repl") or row.get("mutated") or "",
                        "class": str(row.get("class") or "unchecked"),
                    }
                )
        report = {
            "dut": str(dut_raw or dut_entity or tb),
            "tbs": [tb],
            "sims": ["forkline"],
            "scores": {
                tb: {
                    "forkline": {
                        "killed": killed,
                        "valid": valid,
                        "score": score,
                        "survived": survived,
                        "unchecked": survived,
                        "unexercised": 0,
                        "invalid": compile_errors,
                        "timeout": timeouts,
                        "equivalent_proved": equivalent_proved,
                        "survived_distinguishable": survived_dist,
                    }
                }
            },
            "survivors": survivor_rows,
            "signals": {},
            "forkline": payload,
        }
        cjson_path, chtml_path = write_report(report, workdir)

        lines = [
            f"tbf: fault campaign {status} tb={tb} sim=forkline killed={killed}/{total} "
            f"survived={survived} equivalent={equivalent_proved} score={score}%"
        ]
        out_payload = {
            "status": status,
            "mode": "forkline_mutate",
            "tb": tb,
            "sim": "forkline",
            "workdir": str(workdir),
            "total_mutants": total,
            "killed": killed,
            "survived": survived,
            "survived_distinguishable": survived_dist,
            "equivalent_proved": equivalent_proved,
            "mutation_score_pct": score,
            "campaign_json": str(cjson_path),
            "campaign_html": str(chtml_path),
            "forkline": payload,
        }
        emit_format(getattr(args, "format", "human"), lines, out_payload)
        return 0 if passed else 1

    include = getattr(args, "include", None) or getattr(args, "signal", None)
    model = getattr(args, "model", None)
    if not model:
        if getattr(args, "signal", None):
            val = str(getattr(args, "value", "0") or "0").strip()
            model = "sa1" if val == "1" else "sa0"
        else:
            model = "seu"

    try:
        res = run_forkline_fault(
            tb,
            workdir,
            src=src,
            start_cwd=getattr(args, "_start_cwd", None),
            scope=getattr(args, "scope", None),
            include=include,
            at=getattr(args, "at", None),
            stop=stop,
            model=model,
            detect=getattr(args, "detect", None),
            coi_prune=bool(getattr(args, "coi_prune", True)),
            seed=getattr(args, "seed", None),
            jobs=getattr(args, "jobs", None),
            generics=generics,
            accel=accel,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
        print(f"tbf: fault: {exc}", file=sys.stderr)
        return 2

    if not isinstance(res.payload, dict):
        return _emit_err("fault", res, args, workdir, top=tb, src=src)

    payload = dict(res.payload)
    total_faults = int(payload.get("total_faults") or 0)
    detected = int(payload.get("detected") or 0)
    undetected = int(payload.get("undetected") or 0)
    cov_pct = payload.get("coverage_pct")
    passed = bool(payload.get("ok", res.returncode == 0 and undetected == 0)) and res.returncode == 0
    status = "PASS" if passed else "FAIL"

    _write_json_artifact(workdir, "tbf_fault.json", payload)

    lines = [
        f"tbf: fault {status} tb={tb} sim=forkline model={payload.get('model', model)} "
        f"detected={detected}/{total_faults} undetected={undetected} cov={cov_pct}%"
    ]
    out_payload = {
        "status": status,
        "mode": "forkline_fault",
        "tb": tb,
        "sim": "forkline",
        "workdir": str(workdir),
        "model": payload.get("model", model),
        "total_faults": total_faults,
        "detected": detected,
        "undetected": undetected,
        "coverage_pct": cov_pct,
        "forkline": payload,
    }
    emit_format(getattr(args, "format", "human"), lines, out_payload)
    return 0 if passed else 1


def cmd_forkline_fuzz(args) -> int:
    """CLI entry for ``tbf verify fuzz --sim forkline`` with optional ``--oracle`` replay."""
    from tbf.forkline_native import run_forkline_fuzz
    from tbf.workspace import entity_in_file

    top = str(getattr(args, "tb", None) or "").strip()
    if not top:
        print("tbf: fuzz: missing top entity", file=sys.stderr)
        return 2

    workdir = _resolve_workdir(args, "fuzz", top)
    src = list(args.src) if getattr(args, "src", None) else None
    oracle = getattr(args, "oracle", None)
    emit_tb = getattr(args, "emit_tb", None)
    if oracle and not emit_tb:
        emit_tb = str(workdir / "fuzz_repro_tb.vhd")
    emit_wave = getattr(args, "emit_wave", None)
    cov_out = getattr(args, "cov", None)

    for out_path in (emit_tb, emit_wave, cov_out):
        _ensure_parent(out_path)
    if emit_tb and Path(emit_tb).exists():
        move_aside(Path(emit_tb))

    try:
        res = run_forkline_fuzz(
            top,
            workdir,
            src=src,
            start_cwd=getattr(args, "_start_cwd", None),
            budget=getattr(args, "budget", None) or "5s",
            iters=getattr(args, "iterations", None),
            jobs=getattr(args, "jobs", None),
            seed=getattr(args, "seed", None),
            clock=getattr(args, "clock", None),
            reset=getattr(args, "reset", None),
            xguard=bool(getattr(args, "xguard", False)),
            target=getattr(args, "target", None),
            emit_tb=emit_tb,
            emit_wave=emit_wave,
            cov_out=cov_out,
            accel=getattr(args, "accel", None) or "auto",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
        print(f"tbf: fuzz: {exc}", file=sys.stderr)
        return 2

    if not isinstance(res.payload, dict):
        return _emit_err("fuzz", res, args, workdir, top=top, src=src)

    payload = dict(res.payload)
    findings = payload.get("findings") if isinstance(payload.get("findings"), list) else []
    findings_count = int(payload.get("findings_count") if payload.get("findings_count") is not None else len(findings))
    cov = payload.get("final_coverage") if isinstance(payload.get("final_coverage"), dict) else {}

    oracle_info: dict[str, Any] | None = None
    if oracle and findings_count > 0:
        repro_candidate = payload.get("repro_tb") or payload.get("emitted_tb") or emit_tb
        if repro_candidate:
            repro_path = Path(str(repro_candidate)).resolve()
            if repro_path.is_file():
                repro_ent = entity_in_file(repro_path) or repro_path.stem
                replay_srcs = [str(Path(s).resolve()) for s in (src or []) if Path(s).resolve() != repro_path]
                replay_srcs.append(str(repro_path))
                oracle_cmd = [
                    sys.executable,
                    "-m",
                    "tbf",
                    "run",
                    repro_ent,
                    "--sim",
                    str(oracle),
                    "--legacy",
                    "--workdir",
                    str(workdir / f"oracle_{oracle}"),
                ]
                for item in replay_srcs:
                    oracle_cmd.extend(["--src", item])
                proc = subprocess.run(
                    oracle_cmd,
                    cwd=str(repo_root()),
                    capture_output=True,
                    text=True,
                )
                rc_oracle = int(proc.returncode)
                oracle_info = {
                    "sim": str(oracle),
                    "repro_tb": str(repro_path),
                    "entity": repro_ent,
                    "returncode": rc_oracle,
                    "confirmed": rc_oracle == 1,
                    "tool_error": rc_oracle == 2,
                    "stdout": proc.stdout,
                    "stderr": proc.stderr,
                }

    _write_json_artifact(workdir, "tbf_fuzz.json", payload)

    clean = res.returncode == 0 and findings_count == 0
    status = "PASS" if clean else "FAIL"
    stmt_hit = cov.get("stmt_hit", 0)
    stmt_total = cov.get("stmt_total", 0)
    br_hit = cov.get("br_hit", 0)
    br_total = cov.get("br_total", 0)
    fmt = (getattr(args, "format", "human") or "human").lower()
    repro_tb = (oracle_info or {}).get("repro_tb") or payload.get("repro_tb") or payload.get("emitted_tb") or emit_tb
    if fmt == "llm":
        lines = [
            f"FUZZ {status} top={top} sim=forkline iters={payload.get('iterations', 0)} "
            f"stmt={stmt_hit}/{stmt_total} br={br_hit}/{br_total} findings={findings_count}"
        ]
        for item in findings[:3]:
            if isinstance(item, dict):
                kind = item.get("kind") or item.get("severity") or "finding"
                cyc = item.get("cycle")
                cyc_s = f" @{cyc}" if cyc is not None else ""
                loc = f"{item['file']}:{item['line']} " if (item.get("file") and item.get("line")) else ""
                msg = item.get("message") or item.get("detail") or item.get("property") or json.dumps(item)
                lines.append(f"- {kind}{cyc_s}: {loc}{' '.join(str(msg).split())[:150]}")
            elif item is not None:
                lines.append(f"- finding: {' '.join(str(item).split())[:160]}")
        if oracle_info is not None:
            loc_hit = ""
            m_loc = re.search(
                r"([^\s:]+\.vhdl?:\d+(?::\d+)?)",
                f"{oracle_info.get('stdout', '')}\n{oracle_info.get('stderr', '')}",
                re.IGNORECASE,
            )
            if m_loc:
                loc_hit = f" loc={Path(m_loc.group(1).split(':', 1)[0]).name}:{':'.join(m_loc.group(1).split(':')[1:])}"
            lines.append(
                f"oracle: {oracle_info['sim']} confirmed={oracle_info['confirmed']} "
                f"rc={oracle_info['returncode']} entity={oracle_info['entity']}{loc_hit}"
            )
        if repro_tb:
            lines.append(f"repro_tb: {repro_tb}")
        if not clean:
            lines.append(f"next: inspect {workdir / 'tbf_fuzz.json'} or replay {repro_tb or top}")
        lines.append(f"artifact: {workdir / 'tbf_fuzz.json'}")
        lines = lines[:12]
    else:
        lines = [
            f"tbf: fuzz {status} top={top} sim=forkline iters={payload.get('iterations', 0)} "
            f"stmt={stmt_hit}/{stmt_total} br={br_hit}/{br_total} findings={findings_count}"
        ]
        if oracle_info is not None:
            lines.append(
                f"  oracle={oracle_info['sim']} entity={oracle_info['entity']} "
                f"confirmed={oracle_info['confirmed']} rc={oracle_info['returncode']}"
            )

    out_payload = {
        "status": status,
        "mode": "forkline_fuzz",
        "top": top,
        "sim": "forkline",
        "workdir": str(workdir),
        "iterations": payload.get("iterations", 0),
        "final_coverage": cov,
        "findings_count": findings_count,
        "findings": findings,
        "oracle": oracle_info,
        "forkline": payload,
    }
    emit_format(fmt, lines, out_payload)
    return 0 if clean else 1
