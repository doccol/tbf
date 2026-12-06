"""Composite VHDL verification sign-off workflow (`tbf verify signoff`).

Orchestrates multi-stage sign-off strictly sequentially:
  run (with --triage + --repeat) -> xsim -> cdc -> chaos -> adequacy -> formal -> [fuzz]

Writes `<workdir>/tbf_signoff.json` and emits a compact <=15-line LLM digest,
human summary table, or full JSON verdict.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from tbf._common import emit_format, repo_root
from tbf.forkline_native import find_smt_solver, parse_json_output

__all__ = [
    "DEFAULT_SIGNOFF_STAGES",
    "SIGNOFF_STAGES",
    "cmd_signoff",
    "run_signoff",
]

SIGNOFF_STAGES = ("run", "xsim", "cdc", "chaos", "adequacy", "formal", "fuzz")
DEFAULT_SIGNOFF_STAGES = ("run", "xsim", "cdc", "chaos", "adequacy", "formal")
_KNOWN_SIMS = ("nvc", "ghdl", "forkline", "fork", "questa")
_PSL_RE = re.compile(r"--\s*psl\b", re.IGNORECASE)


def _python_env() -> dict[str, str]:
    env = dict(os.environ)
    py_dir = str(Path(__file__).resolve().parents[2])
    existing = env.get("PYTHONPATH", "")
    parts = [p for p in existing.split(os.pathsep) if p] if existing else []
    if py_dir not in parts:
        parts.insert(0, py_dir)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


def _discover_sims(raw_sims: str | None) -> tuple[list[str], str | None]:
    from tbf_cosim.sims import get_sim

    spec = (raw_sims or "auto").strip()
    if spec.lower() == "auto":
        found = [s for s in _KNOWN_SIMS if get_sim(s).available()]
        if not found:
            return [], "no VHDL simulators available on PATH"
        return found, None
    if spec.lower() == "all":
        found = [s for s in _KNOWN_SIMS if get_sim(s).available()]
        if not found:
            return [], "no VHDL simulators available on PATH"
        return found, None
    picked: list[str] = []
    for item in spec.split(","):
        name = item.strip().lower()
        if not name:
            continue
        if name not in _KNOWN_SIMS:
            return [], f"unknown simulator {name!r} (expected one of {', '.join(_KNOWN_SIMS)})"
        if not get_sim(name).available():
            return [], f"requested simulator {name!r} is not available"
        if name not in picked:
            picked.append(name)
    if not picked:
        return [], "no simulators selected"
    return picked, None


def _parse_stages(raw_stages: str | None) -> tuple[list[str], bool, str | None]:
    if not raw_stages or not raw_stages.strip():
        return list(DEFAULT_SIGNOFF_STAGES), False, None
    key = raw_stages.strip().lower()
    if key == "default":
        return list(DEFAULT_SIGNOFF_STAGES), False, None
    if key == "all":
        return list(SIGNOFF_STAGES), True, None
    raw_items = [s.strip().lower() for s in raw_stages.split(",") if s.strip()]
    if not raw_items:
        return list(DEFAULT_SIGNOFF_STAGES), False, None
    unknown = [s for s in raw_items if s not in SIGNOFF_STAGES]
    if unknown:
        return [], True, f"unknown signoff stage(s): {', '.join(unknown)} (valid: {', '.join(SIGNOFF_STAGES)})"
    ordered = [s for s in SIGNOFF_STAGES if s in raw_items]
    return ordered, True, None


def _has_psl_directives(files: list[str]) -> bool:
    for f in files:
        p = Path(f)
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _PSL_RE.search(text):
            return True
    return False


_NON_WORK_LIB_RE = re.compile(r"\blibrary\s+(?!ieee\b|std\b|work\b)[A-Za-z_]\w*\s*;", re.IGNORECASE)


def _uses_non_work_libs(files: list[str]) -> bool:
    for f in files:
        p = Path(f)
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        stripped = "\n".join(line.split("--", 1)[0] for line in text.splitlines())
        if _NON_WORK_LIB_RE.search(stripped):
            return True
    return False


def _compact_path(raw: str | None) -> str:
    if not raw:
        return ""
    p_f = Path(str(raw))
    try:
        return p_f.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except (OSError, ValueError):
        return p_f.name if not p_f.parent.name else f"{p_f.parent.name}/{p_f.name}"


def _extract_primary_diag(summaries: list[dict[str, Any]]) -> dict[str, Any] | None:
    for doc in summaries:
        cd = doc.get("compile_diagnostics")
        if isinstance(cd, dict) and cd.get("diagnostics"):
            return cd
    return None


def _extract_triage_info(summaries: list[dict[str, Any]]) -> dict[str, Any]:
    for doc in summaries:
        cf = doc.get("counterfactual")
        cc = doc.get("causal_cone")
        if isinstance(cf, dict) or isinstance(cc, dict):
            return {
                "sim": doc.get("sim"),
                "counterfactual": cf if isinstance(cf, dict) else None,
                "causal_cone": cc if isinstance(cc, dict) else None,
            }
    return {}


def _run_subcli(cmd: list[str], cwd: Path, timeout_s: float = 240.0) -> tuple[int, str, str, int]:
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=_python_env(),
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        wall_ms = int((time.perf_counter() - t0) * 1000)
        return int(proc.returncode), proc.stdout or "", proc.stderr or "", wall_ms
    except subprocess.TimeoutExpired as exc:
        wall_ms = int((time.perf_counter() - t0) * 1000)
        raw_out = exc.stdout
        if isinstance(raw_out, bytes):
            partial_out = raw_out.decode("utf-8", errors="replace")
        elif isinstance(raw_out, str):
            partial_out = raw_out
        else:
            partial_out = ""
        return 2, partial_out, f"stage timed out after {timeout_s:g}s", wall_ms


def _build_actionable_steps(
    tb_label: str,
    dut: str | None,
    dut_top: str,
    workdir: Path,
    stages: dict[str, dict[str, Any]],
    top_compile_diag: dict[str, Any] | None,
    triage: dict[str, Any],
) -> list[str]:
    err_steps: list[str] = []
    fail_steps: list[str] = []
    if isinstance(top_compile_diag, dict):
        diags = [d for d in (top_compile_diag.get("diagnostics") or []) if isinstance(d, dict) and not d.get("is_cascade")] or [
            d for d in (top_compile_diag.get("diagnostics") or []) if isinstance(d, dict)
        ]
        if diags:
            d0 = diags[0]
            disp_f = _compact_path(d0.get("file"))
            loc = (
                f"{disp_f}:{d0.get('line')}"
                if (disp_f and d0.get("line"))
                else str(d0.get("stage") or "compile")
            )
            step = f"Fix compile error at {loc}: {d0.get('message')}"
            if d0.get("hints"):
                step += f" [{d0['hints'][0]}]"
            err_steps.append(step)

    run_st = stages.get("run") or {}
    if run_st.get("status") == "fail":
        cf = triage.get("counterfactual") if isinstance(triage, dict) else None
        if isinstance(cf, dict) and cf.get("proven") and cf.get("line"):
            fail_steps.append(f"Root cause trigger: {cf['line']}")
        else:
            fail_steps.append(f"Inspect testbench failures and run: tbf verify whatif {tb_label} --sim forkline")
        if dut:
            fail_steps.append(f"Attempt automated repair: tbf verify fix {tb_label} --workdir {workdir / 'fix'}")
    elif run_st.get("status") == "error" and not err_steps:
        err_steps.append(str(run_st.get("error") or f"Inspect run stage error logs under {workdir}"))

    xsim_st = stages.get("xsim") or {}
    if xsim_st.get("status") == "fail":
        fail_steps.append(
            f"Investigate cross-simulator mismatch: tbf verify xsim {' '.join(xsim_st.get('summary_dirs', []))}"
        )
    elif xsim_st.get("status") == "error":
        err_steps.append(str(xsim_st.get("error") or xsim_st.get("reason") or "Resolve cross-simulator xsim error"))

    cdc_st = stages.get("cdc") or {}
    if cdc_st.get("status") == "fail":
        n_find = cdc_st.get("findings_total", 0)
        findings = cdc_st.get("findings") or []
        detail = ""
        if findings and isinstance(findings[0], dict):
            f0 = findings[0]
            loc = f"{_compact_path(f0.get('file'))}:{f0['line']} " if (f0.get("file") and f0.get("line")) else ""
            src_sig = f0.get("src") or f0.get("src_signal") or f0.get("signal") or f0.get("src_clock") or "?"
            dst_sig = f0.get("dst") or f0.get("dst_signal") or ""
            crossing = f"{src_sig} -> {dst_sig}" if dst_sig else str(src_sig)
            detail = f" (e.g. {loc}{crossing})"
        fail_steps.append(
            f"Resolve {n_find} CDC/async-reset finding(s){detail} in {dut_top}; inspect {workdir / 'cdc' / 'tbf_cdc.json'}"
        )
    elif cdc_st.get("status") == "error":
        err_steps.append(str(cdc_st.get("error") or cdc_st.get("reason") or f"Inspect CDC error under {workdir / 'cdc'}"))

    chaos_st = stages.get("chaos") or {}
    if chaos_st.get("status") == "fail":
        divs = chaos_st.get("divergences") or []
        detail = ""
        if divs and isinstance(divs[0], dict):
            d0 = divs[0]
            culps = d0.get("culprits") or []
            culp = f" culprit={culps[0]}" if culps else ""
            detail = f" (first: {d0.get('path', '?')} @{d0.get('first_time_ns', '?')}ns{culp})"
        fail_steps.append(
            f"Fix uninitialized register / X-propagation divergence{detail}; inspect {workdir / 'chaos' / 'tbf_chaos.json'}"
        )
    elif chaos_st.get("status") == "error":
        err_steps.append(
            str(chaos_st.get("error") or chaos_st.get("reason") or f"Inspect chaos error under {workdir / 'chaos'}")
        )

    adeq_st = stages.get("adequacy") or {}
    if adeq_st.get("status") == "fail":
        score = adeq_st.get("mutation_score_pct")
        surv = adeq_st.get("survived")
        fail_steps.append(
            f"Strengthen testbench assertions/stimulus: mutation score={score}% survived={surv}; "
            f"inspect {workdir / 'adequacy' / 'campaign.json'}"
        )
    elif adeq_st.get("status") == "error":
        err_steps.append(
            str(adeq_st.get("error") or adeq_st.get("reason") or f"Inspect adequacy error under {workdir / 'adequacy'}")
        )

    frm_st = stages.get("formal") or {}
    if frm_st.get("status") == "fail":
        fail_steps.append(
            f"Inspect PSL formal counterexample in {workdir / 'formal' / 'tbf_formal.json'} "
            f"(try: tbf verify fix {dut_top} --psl)"
        )
    elif frm_st.get("status") == "error":
        err_steps.append(str(frm_st.get("error") or frm_st.get("reason") or f"Inspect formal error in {workdir / 'formal'}"))

    fuzz_st = stages.get("fuzz") or {}
    if fuzz_st.get("status") == "fail":
        fail_steps.append(f"Inspect/replay fuzz counterexample in {workdir / 'fuzz' / 'tbf_fuzz.json'}")
    elif fuzz_st.get("status") == "error":
        err_steps.append(str(fuzz_st.get("error") or fuzz_st.get("reason") or f"Inspect fuzz error in {workdir / 'fuzz'}"))

    return [*err_steps, *fail_steps]


def run_signoff(
    tb: str,
    *,
    dut: str | None = None,
    dut_top: str | None = None,
    src: list[str] | None = None,
    generics: list[str] | None = None,
    sims: str = "auto",
    stages: str | None = None,
    repeat: int = 1,
    min_score: float | None = None,
    budget: int = 20,
    chaos_seeds: int = 4,
    rdw: bool = False,
    formal_cycles: int = 15,
    prove: bool = False,
    solver: str = "auto",
    related_clocks: list[str] | None = None,
    sdc: str | None = None,
    waive: list[str] | None = None,
    fuzz_budget: str = "3s",
    fuzz_iters: int | None = None,
    oracle: str | None = None,
    clock: str | None = None,
    reset: str | None = None,
    stop_time: str | None = None,
    timeout_s: float | None = None,
    legacy: bool = False,
    fail_fast: bool = False,
    require_multi_sim: bool = False,
    strict_stages: bool = False,
    workdir: str | Path | None = None,
    start_cwd: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run composite verification sign-off sequentially and return ``(exit_code, payload)``."""
    from tbf.workspace import entity_in_file
    from tbf.xsim_gate import gate as xsim_gate
    from tbf_cosim.sims import get_sim

    t_start = time.perf_counter()
    cwd = Path(start_cwd).resolve() if start_cwd else repo_root()
    tb_clean = str(tb or "").strip()
    if not tb_clean:
        raise ValueError("missing testbench entity or file")

    def _resolve_in_cwd(raw: str) -> Path:
        p = Path(raw)
        return (p if p.is_absolute() else (cwd / p)).resolve()

    cand_tb = Path(tb_clean) if Path(tb_clean).is_absolute() else (cwd / tb_clean)
    tb_is_file = cand_tb.is_file()
    p_tb = cand_tb.resolve() if tb_is_file else Path(tb_clean)
    tb_run_arg = str(p_tb) if tb_is_file else tb_clean
    if tb_is_file:
        tb_ent = entity_in_file(p_tb) or p_tb.stem
    elif tb_clean.lower().endswith((".vhd", ".vhdl")):
        tb_ent = p_tb.stem
    else:
        tb_ent = tb_clean

    helper_srcs: list[str] = []
    tb_srcs: list[str] = []
    seen_srcs: set[str] = set()
    dut_arg = str(_resolve_in_cwd(dut)) if (dut and str(dut).strip()) else None
    dut_resolved = dut_arg if (dut_arg and Path(dut_arg).is_file()) else None
    sdc_resolved = str(_resolve_in_cwd(sdc)) if (sdc and str(sdc).strip()) else None

    def _is_tb_file(path_str: str) -> bool:
        p = Path(path_str)
        if tb_is_file and str(p_tb) == path_str:
            return True
        if p.is_file():
            ent = entity_in_file(p)
            if ent and ent.lower() == tb_ent.lower():
                return True
        return False

    for s in src or []:
        if not s:
            continue
        rp = str(_resolve_in_cwd(s))
        if rp in seen_srcs:
            continue
        seen_srcs.add(rp)
        if _is_tb_file(rp):
            tb_srcs.append(rp)
        else:
            helper_srcs.append(rp)

    if dut_resolved and dut_resolved not in seen_srcs:
        seen_srcs.add(dut_resolved)
        helper_srcs.append(dut_resolved)
    if tb_is_file:
        rp_tb = str(p_tb)
        if rp_tb not in seen_srcs:
            seen_srcs.add(rp_tb)
            tb_srcs.append(rp_tb)

    all_srcs: list[str] = [*helper_srcs, *tb_srcs]

    if dut_top and str(dut_top).strip():
        resolved_dut_top = str(dut_top).strip()
    elif dut_arg:
        p_dut = Path(dut_arg)
        resolved_dut_top = (entity_in_file(p_dut) if p_dut.is_file() else None) or p_dut.stem
    else:
        resolved_dut_top = tb_ent

    if workdir is not None:
        wd = _resolve_in_cwd(str(workdir)) if start_cwd else Path(workdir).resolve()
    else:
        wd = (repo_root() / "build" / "tbf-signoff" / tb_ent).resolve()
    wd.mkdir(parents=True, exist_ok=True)

    wanted_stages, explicit_stages_set, stage_err = _parse_stages(stages)
    if stage_err:
        return 2, {"verdict": "ERROR", "tb": tb_ent, "dut_top": resolved_dut_top, "error": stage_err, "workdir": str(wd), "stages": {}}

    picked_sims, sim_err = _discover_sims(sims)
    if sim_err:
        return 2, {"verdict": "ERROR", "tb": tb_ent, "dut_top": resolved_dut_top, "error": sim_err, "workdir": str(wd), "stages": {}}

    if require_multi_sim and len(picked_sims) < 2:
        return 2, {
            "verdict": "ERROR",
            "tb": tb_ent,
            "dut_top": resolved_dut_top,
            "error": f"--require-multi-sim needs >=2 available sims, found {picked_sims}",
            "workdir": str(wd),
            "stages": {},
        }

    forkline_ready = get_sim("forkline").available()
    stage_timeout = float(timeout_s) if timeout_s and float(timeout_s) > 0 else 240.0
    stage_results: dict[str, dict[str, Any]] = {}
    top_compile_diag: dict[str, Any] | None = None
    triage_info: dict[str, Any] = {}
    aborted_reason: str | None = None
    compile_aborted = False

    run_summaries: list[dict[str, Any]] = []
    run_summary_paths: list[str] = []
    run_summary_dirs: list[str] = []

    # 1. Stage: run (with --triage and optional --repeat across picked_sims sequentially)
    if "run" in wanted_stages:
        per_sim: list[dict[str, Any]] = []
        t0 = time.perf_counter()
        for sname in picked_sims:
            rdir = wd / f"run_{sname}"
            rdir.mkdir(parents=True, exist_ok=True)
            cmd = [
                sys.executable,
                "-m",
                "tbf",
                "run",
                tb_run_arg,
                "--sim",
                sname,
                "--triage",
                "--workdir",
                str(rdir),
                "--format",
                "json",
            ]
            if int(repeat) > 1:
                cmd.extend(["--repeat", str(int(repeat))])
            for sp in all_srcs:
                cmd.extend(["--src", sp])
            for g in generics or []:
                cmd.extend(["-g", g])
            if stop_time:
                cmd.extend(["--stop-time", stop_time])
            if timeout_s is not None:
                cmd.extend(["--timeout", str(int(float(timeout_s)))])
            if legacy:
                cmd.append("--legacy")
            rc, _out, _err, swall = _run_subcli(cmd, cwd, timeout_s=stage_timeout)
            sum_file = rdir / "tbf_summary.json"
            sdoc: dict[str, Any] = {}
            flaky = False
            failures = 0
            cd = None
            if sum_file.is_file():
                try:
                    loaded = json.loads(sum_file.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        sdoc = loaded
                        run_summaries.append(sdoc)
                except (OSError, json.JSONDecodeError):
                    sdoc = {}
            if isinstance(sdoc.get("repeat"), dict):
                flaky = bool(sdoc["repeat"].get("flaky", False))
            if isinstance(sdoc.get("totals"), dict):
                try:
                    failures = int(sdoc["totals"].get("failures") or 0)
                except (TypeError, ValueError):
                    failures = 0
            if isinstance(sdoc.get("compile_diagnostics"), dict):
                cd = sdoc["compile_diagnostics"]
            if rc in (0, 1) and sum_file.is_file() and not cd:
                run_summary_paths.append(str(sum_file))
                run_summary_dirs.append(str(rdir))
            per_sim.append(
                {
                    "sim": sname,
                    "rc": rc,
                    "flaky": flaky,
                    "failures": failures,
                    "wall_ms": swall,
                    "ok": rc == 0 and not flaky,
                    "summary": str(sum_file) if sum_file.is_file() else None,
                    "has_compile_diagnostics": cd is not None,
                    "error": sdoc.get("error"),
                }
            )

        run_wall = int((time.perf_counter() - t0) * 1000)
        top_compile_diag = _extract_primary_diag(run_summaries)
        triage_info = _extract_triage_info(run_summaries)
        all_rc2 = bool(per_sim) and all(row["rc"] == 2 for row in per_sim)
        any_rc2 = any(row["rc"] == 2 for row in per_sim)
        any_fail = any((not row["ok"]) and row["rc"] != 2 for row in per_sim)
        if all_rc2:
            run_status = "error"
            compile_aborted = True
            aborted_reason = "compile/tool error in run stage"
        elif any_rc2:
            run_status = "error"
            if top_compile_diag is not None:
                compile_aborted = True
                aborted_reason = "compile/tool error in run stage"
        elif any_fail:
            run_status = "fail"
            if fail_fast:
                aborted_reason = "stopped by --fail-fast after run failure"
        else:
            run_status = "pass"

        stage_results["run"] = {
            "status": run_status,
            "wall_ms": run_wall,
            "repeat": max(1, int(repeat)),
            "sims": per_sim,
            "triage": triage_info or None,
        }

    # 2. Stage: xsim
    if "xsim" in wanted_stages:
        if aborted_reason:
            stage_results["xsim"] = {"status": "skipped", "reason": aborted_reason, "wall_ms": 0}
        elif len(run_summary_paths) >= 2:
            t0 = time.perf_counter()
            xrc = xsim_gate(run_summary_paths, fmt="json", emit=False)
            xwall = int((time.perf_counter() - t0) * 1000)
            xsim_status = "pass" if xrc == 0 else ("fail" if xrc == 1 else "error")
            xsim_entry: dict[str, Any] = {
                "status": xsim_status,
                "rc": xrc,
                "wall_ms": xwall,
                "sims_compared": len(run_summary_paths),
                "summary_dirs": list(run_summary_dirs),
            }
            if xsim_status == "error":
                xsim_entry["error"] = f"xsim exited {xrc}"
            stage_results["xsim"] = xsim_entry
        elif require_multi_sim or (strict_stages and explicit_stages_set):
            stage_results["xsim"] = {
                "status": "error",
                "reason": f"need >=2 runnable sims for xsim, got {len(run_summary_paths)}",
                "wall_ms": 0,
            }
        else:
            stage_results["xsim"] = {
                "status": "skipped",
                "reason": "single runnable simulator",
                "wall_ms": 0,
            }

    # Helper for remaining subprocess-backed stages
    def _skip_or_strict(stage_name: str, reason: str, *, require_if_explicit: bool = False) -> dict[str, Any]:
        is_err = strict_stages or (require_if_explicit and explicit_stages_set)
        return {
            "status": "error" if is_err else "skipped",
            "reason": reason,
            "wall_ms": 0,
        }

    # 3. Stage: cdc (Forkline static CDC & async-reset glitch analysis)
    if "cdc" in wanted_stages:
        if aborted_reason:
            stage_results["cdc"] = {"status": "skipped", "reason": aborted_reason, "wall_ms": 0}
        elif not forkline_ready:
            stage_results["cdc"] = _skip_or_strict("cdc", "forkline binary not on PATH", require_if_explicit=True)
        else:
            cdir = wd / "cdc"
            cmd = [
                sys.executable,
                "-m",
                "tbf",
                "verify",
                "cdc",
                resolved_dut_top,
                "--workdir",
                str(cdir),
                "--format",
                "json",
            ]
            for sp in all_srcs:
                cmd.extend(["--src", sp])
            for g in generics or []:
                cmd.extend(["-g", g])
            for rc_grp in related_clocks or []:
                cmd.extend(["--related-clocks", rc_grp])
            if sdc_resolved:
                cmd.extend(["--sdc", sdc_resolved])
            for w in waive or []:
                cmd.extend(["--waive", w])
            rc, out, err, cwall = _run_subcli(cmd, cwd, timeout_s=stage_timeout)
            payload = parse_json_output(out) or {}
            if rc == 2 and not payload.get("compile_diagnostics"):
                cd_file = cdir / "tbf_compile_diag.json"
                if cd_file.is_file():
                    try:
                        payload["compile_diagnostics"] = json.loads(cd_file.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        pass
            if top_compile_diag is None and isinstance(payload.get("compile_diagnostics"), dict):
                top_compile_diag = payload["compile_diagnostics"]
            fl = payload.get("forkline") if isinstance(payload.get("forkline"), dict) else {}
            stage_results["cdc"] = {
                "status": "pass" if rc == 0 else ("fail" if rc == 1 else "error"),
                "rc": rc,
                "wall_ms": cwall,
                "top": resolved_dut_top,
                "findings_total": payload.get("findings_total", fl.get("findings_total", 0)),
                "crossings_total": payload.get("crossings_total", fl.get("crossings_total", 0)),
                "waived": payload.get("waived", fl.get("waived", 0)),
                "findings": list((payload.get("findings") or [])[:5]),
                "error": payload.get("error") or (err.strip() if rc == 2 else None),
            }

    # 4. Stage: chaos (Forkline X-propagation / power-up randomization / RDW)
    if "chaos" in wanted_stages:
        if aborted_reason:
            stage_results["chaos"] = {"status": "skipped", "reason": aborted_reason, "wall_ms": 0}
        elif not forkline_ready:
            stage_results["chaos"] = _skip_or_strict("chaos", "forkline binary not on PATH", require_if_explicit=True)
        else:
            chdir = wd / "chaos"
            cmd = [
                sys.executable,
                "-m",
                "tbf",
                "verify",
                "chaos",
                tb_ent,
                "--seeds",
                str(max(1, int(chaos_seeds))),
                "--workdir",
                str(chdir),
                "--format",
                "json",
            ]
            if rdw:
                cmd.append("--rdw")
            if stop_time:
                cmd.extend(["--stop-time", stop_time])
            for sp in all_srcs:
                cmd.extend(["--src", sp])
            for g in generics or []:
                cmd.extend(["-g", g])
            rc, out, err, chwall = _run_subcli(cmd, cwd, timeout_s=stage_timeout)
            payload = parse_json_output(out) or {}
            if top_compile_diag is None and isinstance(payload.get("compile_diagnostics"), dict):
                top_compile_diag = payload["compile_diagnostics"]
            stage_results["chaos"] = {
                "status": "pass" if rc == 0 else ("fail" if rc == 1 else "error"),
                "rc": rc,
                "wall_ms": chwall,
                "divergences_count": payload.get("divergences_count", 0),
                "rdw_collisions": payload.get("rdw_collisions", 0),
                "divergences": list((payload.get("divergences") or [])[:5]),
                "error": payload.get("error") or (err.strip() if rc == 2 else None),
            }

    # 5. Stage: adequacy (mutation / fault campaign with optional --elim-equiv)
    if "adequacy" in wanted_stages:
        if aborted_reason:
            stage_results["adequacy"] = {"status": "skipped", "reason": aborted_reason, "wall_ms": 0}
        elif not dut_arg:
            stage_results["adequacy"] = _skip_or_strict(
                "adequacy",
                "--dut not specified",
                require_if_explicit=True,
            )
        else:
            from tbf_cosim.sims import get_sim

            adir = wd / "adequacy"
            ref_sims = [s for s in picked_sims if s in ("nvc", "ghdl", "fork")]
            if not ref_sims:
                ref_sims = [s for s in ("nvc", "ghdl", "fork") if get_sim(s).available()]
            if _uses_non_work_libs(all_srcs) and ref_sims:
                adeq_sim = ref_sims[0]
            elif forkline_ready:
                adeq_sim = "forkline"
            elif ref_sims:
                adeq_sim = ref_sims[0]
            else:
                adeq_sim = picked_sims[0]

            def _build_adeq_cmd(sim_name: str) -> list[str]:
                c = [
                    sys.executable,
                    "-m",
                    "tbf",
                    "verify",
                    "fault",
                    tb_ent,
                    "--sim",
                    sim_name,
                    "--campaign",
                    "--dut",
                    str(dut_arg),
                    "--workdir",
                    str(adir),
                    "--format",
                    "json",
                ]
                if int(budget or 0) > 0:
                    c.extend(["--budget", str(int(budget))])
                if min_score is not None:
                    c.extend(["--min-score", str(min_score)])
                if sim_name == "forkline":
                    sname, _sbin = find_smt_solver(None if solver in ("auto", "") else solver)
                    if sname:
                        c.extend(["--elim-equiv", sname])
                    if stop_time:
                        c.extend(["--stop-time", stop_time])
                for sp in all_srcs:
                    c.extend(["--src", sp])
                for g in generics or []:
                    c.extend(["-g", g])
                return c

            rc, out, err, awall = _run_subcli(_build_adeq_cmd(adeq_sim), cwd, timeout_s=stage_timeout)
            if (
                adeq_sim == "forkline"
                and rc == 2
                and ref_sims
                and any(tok in f"{out}\n{err}".lower() for tok in ("sema error", "library"))
            ):
                adeq_sim = ref_sims[0]
                rc, out, err, awall2 = _run_subcli(_build_adeq_cmd(adeq_sim), cwd, timeout_s=stage_timeout)
                awall += awall2

            payload = parse_json_output(out) or {}
            if not payload:
                cands = (
                    (adir / "tbf_mutate.json", adir / "campaign.json")
                    if adeq_sim == "forkline"
                    else (adir / "campaign.json", adir / "tbf_mutate.json")
                )
                for cand in cands:
                    if cand.is_file():
                        try:
                            payload = json.loads(cand.read_text(encoding="utf-8"))
                            break
                        except (OSError, json.JSONDecodeError):
                            pass

            raw_scores = payload.get("scores")
            if "total_mutants" in payload:
                total_mutants = int(payload.get("total_mutants") or 0)
                killed = int(payload.get("killed") or 0)
                if payload.get("mode") == "forkline_mutate":
                    survived = int(payload.get("survived") or 0)
                else:
                    survived = int(payload.get("survived") or 0) + int(payload.get("survived_distinguishable") or 0)
                equivalent_proved = int(payload.get("equivalent_proved") or 0)
                raw_score = payload.get("mutation_score_pct")
                mutation_score_pct = round(float(raw_score), 1) if raw_score is not None else None
            elif payload.get("schema") == "tbf.adequacy/1" or isinstance(raw_scores, dict):
                cell: dict[str, Any] = {}
                if isinstance(raw_scores, dict):
                    tb_scores = raw_scores.get(tb_ent)
                    if not isinstance(tb_scores, dict):
                        tb_scores = next((v for v in raw_scores.values() if isinstance(v, dict)), None)
                    if isinstance(tb_scores, dict):
                        c = tb_scores.get(adeq_sim)
                        if not isinstance(c, dict):
                            c = next((v for v in tb_scores.values() if isinstance(v, dict)), None)
                        if isinstance(c, dict):
                            cell = c
                if not cell and isinstance(payload.get("combined"), dict):
                    cell = payload["combined"]
                killed = int(cell.get("killed") or 0)
                survived = int(cell.get("survived") or 0)
                valid = int(cell.get("valid") if cell.get("valid") is not None else (killed + survived))
                total_mutants = int(payload.get("sampled") or valid)
                equivalent_proved = int(cell.get("equivalent_proved") or 0)
                raw_score = cell.get("score")
                mutation_score_pct = round(float(raw_score), 1) if raw_score is not None else None
            else:
                total_mutants = 0
                killed = 0
                survived = 0
                equivalent_proved = 0
                mutation_score_pct = None

            stage_results["adequacy"] = {
                "status": "pass" if rc == 0 else ("fail" if rc == 1 else "error"),
                "rc": rc,
                "sim": adeq_sim,
                "wall_ms": awall,
                "total_mutants": total_mutants,
                "killed": killed,
                "survived": survived,
                "equivalent_proved": equivalent_proved,
                "mutation_score_pct": mutation_score_pct,
                "min_score": min_score,
                "error": payload.get("error") or (err.strip() if rc == 2 else None),
            }

    # 6. Stage: formal (PSL BMC / k-induction via Forkline + SMT solver)
    if "formal" in wanted_stages:
        if aborted_reason:
            stage_results["formal"] = {"status": "skipped", "reason": aborted_reason, "wall_ms": 0}
        else:
            psl_targets = [dut_resolved] if dut_resolved else list(all_srcs)
            psl_present = _has_psl_directives(psl_targets)
            if not psl_present and not explicit_stages_set:
                stage_results["formal"] = {
                    "status": "skipped",
                    "reason": "no PSL directives found",
                    "wall_ms": 0,
                }
            elif not forkline_ready:
                stage_results["formal"] = _skip_or_strict(
                    "formal",
                    "forkline binary not on PATH",
                    require_if_explicit=True,
                )
            else:
                pref = None if solver in (None, "", "auto") else solver
                sname, _sbin = find_smt_solver(pref)
                if not sname:
                    stage_results["formal"] = _skip_or_strict(
                        "formal",
                        f"SMT solver {pref or 'z3/bitwuzla/cvc5'!r} not found",
                        require_if_explicit=True,
                    )
                else:
                    fdir = wd / "formal"
                    cmd = [
                        sys.executable,
                        "-m",
                        "tbf",
                        "verify",
                        "formal",
                        "--top",
                        resolved_dut_top,
                        "--sim",
                        "forkline",
                        "--psl",
                        "--cycles",
                        str(max(1, int(formal_cycles))),
                        "--solver",
                        sname,
                        "--workdir",
                        str(fdir),
                        "--format",
                        "json",
                    ]
                    if prove:
                        cmd.append("--prove")
                    if clock:
                        cmd.extend(["--clock", clock])
                    for sp in all_srcs:
                        cmd.extend(["--src", sp])
                    for g in generics or []:
                        cmd.extend(["-g", g])
                    rc, out, err, fwall = _run_subcli(cmd, cwd, timeout_s=stage_timeout)
                    payload = parse_json_output(out) or {}
                    if top_compile_diag is None and isinstance(payload.get("compile_diagnostics"), dict):
                        top_compile_diag = payload["compile_diagnostics"]
                    stage_results["formal"] = {
                        "status": "pass" if rc == 0 else ("fail" if rc == 1 else "error"),
                        "rc": rc,
                        "wall_ms": fwall,
                        "top": resolved_dut_top,
                        "solver": payload.get("solver") or sname,
                        "solver_status": payload.get("solver_status"),
                        "psl_props": (payload.get("forkline") or {}).get("psl_props", 0)
                        if isinstance(payload.get("forkline"), dict)
                        else payload.get("psl_props", 0),
                        "error": payload.get("error") or (err.strip() if rc == 2 else None),
                    }

    # 7. Stage: fuzz (opt-in via --stages ...,fuzz)
    if "fuzz" in wanted_stages:
        if aborted_reason:
            stage_results["fuzz"] = {"status": "skipped", "reason": aborted_reason, "wall_ms": 0}
        elif not forkline_ready:
            stage_results["fuzz"] = _skip_or_strict("fuzz", "forkline binary not on PATH", require_if_explicit=True)
        else:
            zdir = wd / "fuzz"
            cmd = [
                sys.executable,
                "-m",
                "tbf",
                "verify",
                "fuzz",
                resolved_dut_top,
                "--sim",
                "forkline",
                "--budget",
                fuzz_budget,
                "--workdir",
                str(zdir),
                "--format",
                "json",
            ]
            if fuzz_iters is not None and int(fuzz_iters) > 0:
                cmd.extend(["--iterations", str(int(fuzz_iters))])
            if clock:
                cmd.extend(["--clock", clock])
            if reset:
                cmd.extend(["--reset", reset])
            if oracle:
                cmd.extend(["--oracle", oracle])
            for sp in all_srcs:
                cmd.extend(["--src", sp])
            rc, out, err, zwall = _run_subcli(cmd, cwd, timeout_s=stage_timeout)
            payload = parse_json_output(out) or {}
            stage_results["fuzz"] = {
                "status": "pass" if rc == 0 else ("fail" if rc == 1 else "error"),
                "rc": rc,
                "wall_ms": zwall,
                "top": resolved_dut_top,
                "iterations": payload.get("iterations", 0),
                "findings_count": payload.get("findings_count", 0),
                "oracle": payload.get("oracle"),
                "error": payload.get("error") or (err.strip() if rc == 2 else None),
            }

    # Compute aggregate verdict
    statuses = [st.get("status") for st in stage_results.values()]
    n_pass = sum(1 for s in statuses if s == "pass")
    n_fail = sum(1 for s in statuses if s == "fail")
    n_err = sum(1 for s in statuses if s == "error")
    n_skip = sum(1 for s in statuses if s == "skipped")
    n_exec = n_pass + n_fail + n_err

    if n_err > 0 or compile_aborted:
        verdict = "ERROR"
        exit_rc = 2
    elif n_fail > 0:
        verdict = "FAIL"
        exit_rc = 1
    else:
        verdict = "PASS"
        exit_rc = 0

    wall_total_ms = int((time.perf_counter() - t_start) * 1000)
    actionable = _build_actionable_steps(
        tb_ent,
        dut_arg,
        resolved_dut_top,
        wd,
        stage_results,
        top_compile_diag,
        triage_info,
    )

    artifact_path = wd / "tbf_signoff.json"
    result: dict[str, Any] = {
        "schema_version": 1,
        "tb": tb_ent,
        "dut": dut_resolved or dut_arg,
        "dut_top": resolved_dut_top,
        "verdict": verdict,
        "returncode": exit_rc,
        "sims": picked_sims,
        "wall_ms": wall_total_ms,
        "counts": {
            "passed": n_pass,
            "failed": n_fail,
            "errored": n_err,
            "skipped": n_skip,
            "executed": n_exec,
        },
        "stages": stage_results,
        "compile_diagnostics": top_compile_diag,
        "triage": triage_info or None,
        "actionable_next_steps": actionable,
        "workdir": str(wd),
        "artifact": str(artifact_path),
    }
    artifact_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return exit_rc, result


def _format_llm_signoff(doc: dict[str, Any]) -> list[str]:
    counts = doc.get("counts") or {}
    header = (
        f"SIGNOFF {doc['verdict']} {doc['tb']} passed={counts.get('passed', 0)}/{counts.get('executed', 0)} "
        f"failed={counts.get('failed', 0)} skipped={counts.get('skipped', 0)} wall_ms={doc.get('wall_ms', 0)}"
    )
    body: list[str] = []
    stages = doc.get("stages") or {}
    passed_names: list[str] = []
    skipped_items: list[str] = []

    for sname, sdata in stages.items():
        st = sdata.get("status")
        if st == "fail":
            if sname == "cdc":
                findings = sdata.get("findings") or []
                fdesc = ""
                if findings and isinstance(findings[0], dict):
                    f0 = findings[0]
                    loc = f"{_compact_path(f0.get('file'))}:{f0['line']} " if (f0.get("file") and f0.get("line")) else ""
                    crossing = f"{f0.get('src', '?')}->{f0.get('dst', '?')}"
                    fdesc = f" ({loc}{crossing})"
                body.append(
                    f"FAIL cdc: findings={sdata.get('findings_total', 0)} crossings={sdata.get('crossings_total', 0)}{fdesc}"[:200]
                )
            elif sname == "chaos":
                divs = sdata.get("divergences") or []
                ddesc = ""
                if divs and isinstance(divs[0], dict):
                    d0 = divs[0]
                    culps = d0.get("culprits") or []
                    culp = f" culprit={culps[0]}" if culps else ""
                    ddesc = f" ({d0.get('path', '?')} @{d0.get('first_time_ns', '?')}ns{culp})"
                body.append(
                    f"FAIL chaos: divergences={sdata.get('divergences_count', 0)} rdw={sdata.get('rdw_collisions', 0)}{ddesc}"[:200]
                )
            elif sname == "adequacy":
                body.append(
                    f"FAIL adequacy: score={sdata.get('mutation_score_pct')}% "
                    f"killed={sdata.get('killed')}/{sdata.get('total_mutants')} survived={sdata.get('survived')}"
                )
            elif sname == "formal":
                body.append(
                    f"FAIL formal: status={sdata.get('solver_status')} props={sdata.get('psl_props', 0)}"
                )
            elif sname == "xsim":
                body.append(f"FAIL xsim: mismatch across {sdata.get('sims_compared', 2)} simulators")
            elif sname == "fuzz":
                body.append(f"FAIL fuzz: findings={sdata.get('findings_count', 0)}")
            else:
                body.append(f"FAIL {sname}: rc={sdata.get('rc', 1)}")
        elif st == "error":
            err = str(sdata.get("error") or sdata.get("reason") or "error")
            body.append(f"ERR  {sname}: {' '.join(err.split())[:140]}")
        elif st == "pass":
            extra = ""
            if sname == "adequacy" and sdata.get("mutation_score_pct") is not None:
                extra = f"({sdata['mutation_score_pct']}%)"
            elif sname == "cdc":
                extra = f"({sdata.get('crossings_total', 0)}x)"
            passed_names.append(f"{sname}{extra}")
        else:
            skipped_items.append(f"{sname}({sdata.get('reason', 'skip')})")

    if doc.get("error") and not any(
        isinstance(sdata, dict) and sdata.get("status") == "error" for sdata in stages.values()
    ):
        body.append(f"error: {' '.join(str(doc['error']).split())[:180]}")

    cd = doc.get("compile_diagnostics")
    if isinstance(cd, dict) and cd.get("diagnostics"):
        diags = [d for d in cd["diagnostics"] if isinstance(d, dict) and not d.get("is_cascade")] or cd["diagnostics"]
        if diags and isinstance(diags[0], dict):
            d0 = diags[0]
            disp_f = _compact_path(d0.get("file"))
            loc = (
                f"{disp_f}:{d0.get('line')}:{d0.get('col')}"
                if (disp_f and d0.get("line") and d0.get("col"))
                else (f"{disp_f}:{d0.get('line')}" if (disp_f and d0.get("line")) else str(d0.get("stage") or "compile"))
            )
            code = f"[{d0['code']}] " if d0.get("code") else ""
            hint = f" [hint: {d0['hints'][0]}]" if d0.get("hints") else ""
            body.append(f"compile: {loc}: {code}{d0.get('message', '')}{hint}"[:220])
            snip = d0.get("snippet") or []
            if snip:
                tno = str(d0.get("line") or "")
                picked = next((str(s) for s in snip if tno and str(s).lstrip().startswith(f"{tno} |")), str(snip[0]))
                body.append(f"src: {' '.join(picked.split())[:120]}")

    tri = doc.get("triage")
    if isinstance(tri, dict):
        cf = tri.get("counterfactual")
        if isinstance(cf, dict) and cf.get("line"):
            body.append(f"triage: {str(cf['line'])[:160]}")

    if passed_names:
        body.append(f"ok: {', '.join(passed_names)}"[:200])
    if skipped_items:
        body.append(f"skip: {', '.join(skipped_items)}"[:200])

    actions = doc.get("actionable_next_steps") or []
    if actions:
        body.append(f"next: {str(actions[0])[:180]}")

    if doc.get("artifact"):
        footer = f"artifact: {doc['artifact']}"
        max_body = 13  # header + max 13 body + footer <= 15 lines
        return [header, *body[:max_body], footer]
    return [header, *body[:14]]


def cmd_signoff(args: argparse.Namespace) -> int:
    """CLI handler for ``tbf verify signoff``."""
    fmt = (getattr(args, "format", None) or "human").lower()
    tb = str(getattr(args, "tb", None) or "").strip()
    if not tb:
        err_msg = "missing testbench entity or path"
        if fmt == "json":
            emit_format("json", [], {"verdict": "ERROR", "returncode": 2, "tb": "", "error": err_msg, "stages": {}})
        elif fmt == "llm":
            emit_format("llm", ["SIGNOFF ERROR - passed=0/0 failed=0 skipped=0 wall_ms=0", f"error: {err_msg}"], {"verdict": "ERROR", "tb": "", "error": err_msg})
        else:
            print(f"tbf: signoff: {err_msg}", file=sys.stderr)
        return 2
    workdir = getattr(args, "workdir", None) or getattr(args, "out", None)
    try:
        rc, doc = run_signoff(
            tb,
            dut=getattr(args, "dut", None),
            dut_top=getattr(args, "dut_top", None),
            src=list(getattr(args, "src", None) or []) or None,
            generics=list(getattr(args, "generic", None) or []) or None,
            sims=getattr(args, "sims", None) or "auto",
            stages=getattr(args, "stages", None),
            repeat=getattr(args, "repeat", 1),
            min_score=getattr(args, "min_score", None),
            budget=getattr(args, "budget", 20),
            chaos_seeds=getattr(args, "chaos_seeds", 4),
            rdw=bool(getattr(args, "rdw", False)),
            formal_cycles=getattr(args, "formal_cycles", 15),
            prove=bool(getattr(args, "prove", False)),
            solver=getattr(args, "solver", None) or "auto",
            related_clocks=list(getattr(args, "related_clocks", None) or []) or None,
            sdc=getattr(args, "sdc", None),
            waive=list(getattr(args, "waive", None) or []) or None,
            fuzz_budget=getattr(args, "fuzz_budget", None) or "3s",
            fuzz_iters=getattr(args, "fuzz_iters", None),
            oracle=getattr(args, "oracle", None),
            clock=getattr(args, "clock", None),
            reset=getattr(args, "reset", None),
            stop_time=getattr(args, "stop_time", None),
            timeout_s=getattr(args, "timeout_s", None),
            legacy=bool(getattr(args, "legacy", False)),
            fail_fast=bool(getattr(args, "fail_fast", False)),
            require_multi_sim=bool(getattr(args, "require_multi_sim", False)),
            strict_stages=bool(getattr(args, "strict_stages", False)),
            workdir=workdir,
            start_cwd=getattr(args, "_start_cwd", None),
        )
    except (ValueError, subprocess.TimeoutExpired, OSError) as exc:
        if fmt == "json":
            emit_format("json", [], {"verdict": "ERROR", "returncode": 2, "tb": tb, "error": str(exc), "stages": {}})
        elif fmt == "llm":
            emit_format(
                "llm",
                [f"SIGNOFF ERROR {tb} passed=0/0 failed=0 skipped=0 wall_ms=0", f"error: {exc}"],
                {"verdict": "ERROR", "tb": tb, "error": str(exc)},
            )
        else:
            print(f"tbf: signoff: {exc}", file=sys.stderr)
        return 2

    if fmt == "json":
        emit_format("json", [], doc)
        return rc
    if fmt == "llm":
        emit_format("llm", _format_llm_signoff(doc), doc)
        return rc

    counts = doc.get("counts") or {}
    lines = [
        f"tbf: signoff {doc['verdict']} tb={doc['tb']} dut_top={doc.get('dut_top', '-')} "
        f"passed={counts.get('passed', 0)}/{counts.get('executed', 0)} "
        f"failed={counts.get('failed', 0)} skipped={counts.get('skipped', 0)} wall_ms={doc.get('wall_ms', 0)}"
    ]
    if doc.get("error"):
        lines.append(f"  error: {doc['error']}")
    for sname, sdata in (doc.get("stages") or {}).items():
        st = sdata.get("status", "?")
        extra_bits: list[str] = [f"wall_ms={sdata.get('wall_ms', 0)}"]
        if sname == "cdc" and st in ("pass", "fail"):
            extra_bits.append(f"findings={sdata.get('findings_total', 0)}")
        elif sname == "chaos" and st in ("pass", "fail"):
            extra_bits.append(f"divergences={sdata.get('divergences_count', 0)}")
        elif sname == "adequacy" and st in ("pass", "fail"):
            extra_bits.append(f"score={sdata.get('mutation_score_pct')}%")
        elif sname == "formal" and st in ("pass", "fail"):
            extra_bits.append(f"status={sdata.get('solver_status')}")
        elif sdata.get("reason"):
            extra_bits.append(str(sdata["reason"]))
        elif sdata.get("error"):
            extra_bits.append(str(sdata["error"]))
        lines.append(f"  {sname:<9} {st:<7} {' '.join(extra_bits)}")
    for step in doc.get("actionable_next_steps") or []:
        lines.append(f"  next: {step}")
    if doc.get("artifact"):
        lines.append(f"  artifact: {doc['artifact']}")
    emit_format("human", lines, doc)
    return rc
