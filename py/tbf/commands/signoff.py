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
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from tbf._common import emit_format, repo_root
from tbf.forkline_native import find_smt_solver, parse_json_output
from tbf.rtl_loc import compact_path as _compact_path
from tbf.rtl_loc import locate_psl_assertions, locate_signal, read_source_line

__all__ = [
    "DEFAULT_SIGNOFF_STAGES",
    "SIGNOFF_STAGES",
    "cmd_signoff",
    "run_signoff",
    "run_workspace_signoff",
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


_TB_INST_ENTITY_RE = re.compile(
    r"\bentity\s+[A-Za-z_]\w*\.([A-Za-z_]\w*)\b(?!\s+is\b)",
    re.IGNORECASE,
)
_TB_INST_COMP_RE = re.compile(
    r"\b[A-Za-z_]\w*\s*:\s*(?:component\s+)?([A-Za-z_]\w*)\s+(?:generic|port)\s+map\b",
    re.IGNORECASE | re.DOTALL,
)


def _infer_dut_from_tb(
    tb_file: Path | None,
    all_srcs: list[str],
    tb_ent: str,
) -> tuple[str | None, str | None]:
    """Infer unique instantiated DUT `(file_path, entity_name)` from the testbench source."""
    from tbf.workspace import entity_in_file, scan_unit_file

    target_tb = tb_file if (tb_file and tb_file.is_file()) else None
    if target_tb is None:
        for s in all_srcs:
            p = Path(s)
            if p.is_file():
                ent = entity_in_file(p)
                if ent and ent.lower() == tb_ent.lower():
                    target_tb = p
                    break
    if target_tb is None or not target_tb.is_file():
        return None, None
    try:
        raw_tb = target_tb.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, None
    cleaned_tb = "\n".join(line.split("--", 1)[0] for line in raw_tb.splitlines())

    inst_ents: list[str] = []
    seen_inst: set[str] = set()
    for rx in (_TB_INST_ENTITY_RE, _TB_INST_COMP_RE):
        for m in rx.finditer(cleaned_tb):
            nm = str(m.group(1) or "").strip().lower()
            if (
                not nm
                or nm == tb_ent.lower()
                or nm.startswith(("tbf_", "vunit_", "std_", "osvvm"))
                or nm in seen_inst
            ):
                continue
            seen_inst.add(nm)
            inst_ents.append(nm)
    if not inst_ents:
        return None, None

    ent_providers: dict[str, tuple[str, str]] = {}
    ambiguous_ents: set[str] = set()
    tb_res = str(target_tb.resolve())
    for s in all_srcs:
        p = Path(s)
        if not p.is_file():
            continue
        sp = str(p.resolve())
        if sp == tb_res:
            continue
        try:
            uf = scan_unit_file(p)
        except OSError:
            continue
        for u in uf.entities:
            ul = u.lower()
            if ul in ent_providers and ent_providers[ul][0] != sp:
                ambiguous_ents.add(ul)
            else:
                ent_providers[ul] = (sp, u)

    matched: list[tuple[str, str]] = []
    seen_files: set[str] = set()
    for nm in inst_ents:
        if nm in ambiguous_ents:
            continue
        hit = ent_providers.get(nm)
        if hit and hit[0] not in seen_files:
            seen_files.add(hit[0])
            matched.append(hit)
    if len(matched) == 1:
        return matched[0]
    return None, None


def _changed_abs_paths(ws_root: Path, affected_since: str) -> set[Path] | None:
    """Resolve changed files relative to git top-level (or ``ws_root``). Returns ``None`` if uncertain."""
    from tbf import memo as _memo

    try:
        rels = _memo.git_changed(ws_root, affected_since)
    except Exception:
        return None
    bases: list[Path] = [ws_root.resolve()]
    proc = subprocess.run(
        ["git", "-C", str(ws_root), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        top_p = Path(proc.stdout.strip()).resolve()
        if top_p not in bases:
            bases.insert(0, top_p)
    out: set[Path] = set()
    for rel in rels:
        for base in bases:
            out.add((base / rel).resolve())
    return out


def _resolve_loc_file(
    raw_f: object,
    srcs: list[str],
    cwd: Path,
    fallback: str | None = None,
) -> str | None:
    if raw_f:
        cand = Path(str(raw_f))
        if cand.is_file():
            return str(cand.resolve())
        if (cwd / cand).is_file():
            return str((cwd / cand).resolve())
        for s in srcs:
            sp = Path(s)
            if sp.name == cand.name and sp.is_file():
                return str(sp.resolve())
        return str(cand)
    return fallback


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
            loc = f"{_compact_path(d0.get('file'))}:{d0['line']} " if (d0.get("file") and d0.get("line")) else ""
            culps = d0.get("culprits") or []
            culp = f" culprit={culps[0]}" if culps else ""
            detail = f" (first: {loc}{d0.get('path', '?')} @{d0.get('first_time_ns', '?')}ns{culp})"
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
        survs = adeq_st.get("survivors") or []
        loc = ""
        if survs and isinstance(survs[0], dict) and survs[0].get("file") and survs[0].get("line"):
            loc = f" at {_compact_path(survs[0]['file'])}:{survs[0]['line']}"
        fail_steps.append(
            f"Strengthen testbench assertions/stimulus{loc}: mutation score={score}% survived={surv}; "
            f"inspect {workdir / 'adequacy' / 'campaign.json'}"
        )
    elif adeq_st.get("status") == "error":
        err_steps.append(
            str(adeq_st.get("error") or adeq_st.get("reason") or f"Inspect adequacy error under {workdir / 'adequacy'}")
        )

    frm_st = stages.get("formal") or {}
    if frm_st.get("status") == "fail":
        floc = frm_st.get("location")
        loc = (
            f" at {floc['display_file']}:{floc['line']}"
            if isinstance(floc, dict) and floc.get("display_file") and floc.get("line")
            else ""
        )
        fail_steps.append(
            f"Inspect PSL formal counterexample{loc} in {workdir / 'formal' / 'tbf_formal.json'} "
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
    sims: str | None = None,
    stages: str | None = None,
    repeat: int | None = None,
    min_score: float | None = None,
    budget: int | None = None,
    chaos_seeds: int | None = None,
    rdw: bool | None = None,
    formal_cycles: int | None = None,
    prove: bool | None = None,
    solver: str | None = None,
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
    fail_fast: bool | None = None,
    require_multi_sim: bool | None = None,
    strict_stages: bool | None = None,
    affected_since: str | None = None,
    workdir: str | Path | None = None,
    start_cwd: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run composite verification sign-off sequentially and return ``(exit_code, payload)``."""
    from tbf.workspace import entity_in_file, load_workspace_config, resolve_dag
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

    ws_cfg = load_workspace_config(start_cwd or (p_tb.parent if tb_is_file else None))
    bc = ws_cfg.bench_config(tb_ent)
    ws_so = ws_cfg.signoff
    bc_so = bc.signoff if bc is not None else None

    def _pick(explicit: Any, *fallbacks: Any, default: Any = None) -> Any:
        if explicit is not None:
            return explicit
        for fb in fallbacks:
            if fb is not None:
                return fb
        return default

    sims = str(_pick(sims, bc_so.sims if bc_so else None, ws_so.sims if ws_so else None, default="auto"))
    stages = _pick(stages, bc_so.stages if bc_so else None, ws_so.stages if ws_so else None)
    repeat = int(_pick(repeat, bc_so.repeat if bc_so else None, ws_so.repeat if ws_so else None, default=1))
    min_score = _pick(min_score, bc_so.min_score if bc_so else None, ws_so.min_score if ws_so else None)
    budget = int(_pick(budget, bc_so.budget if bc_so else None, ws_so.budget if ws_so else None, default=20))
    chaos_seeds = int(_pick(chaos_seeds, bc_so.chaos_seeds if bc_so else None, ws_so.chaos_seeds if ws_so else None, default=4))
    rdw = bool(_pick(rdw, bc_so.rdw if bc_so else None, ws_so.rdw if ws_so else None, default=False))
    formal_cycles = int(_pick(formal_cycles, bc_so.formal_cycles if bc_so else None, ws_so.formal_cycles if ws_so else None, default=15))
    prove = bool(_pick(prove, bc_so.prove if bc_so else None, ws_so.prove if ws_so else None, default=False))
    solver = str(_pick(solver, bc_so.solver if bc_so else None, ws_so.solver if ws_so else None, default="auto"))
    related_clocks = (
        list(related_clocks)
        if related_clocks
        else (list(bc_so.related_clocks) if (bc_so and bc_so.related_clocks) else (list(ws_so.related_clocks) if ws_so else []))
    ) or None
    waive = (
        list(waive)
        if waive
        else (list(bc_so.waive) if (bc_so and bc_so.waive) else (list(ws_so.waive) if ws_so else []))
    ) or None
    stop_time = _pick(stop_time, bc_so.stop_time if bc_so else None, bc.stop_time if bc else None, ws_so.stop_time if ws_so else None, ws_cfg.stop_time)
    timeout_s = _pick(timeout_s, bc_so.timeout_s if bc_so else None, bc.timeout_s if bc else None, ws_so.timeout_s if ws_so else None, ws_cfg.timeout_s)
    fail_fast = bool(_pick(fail_fast, bc_so.fail_fast if bc_so else None, ws_so.fail_fast if ws_so else None, default=False))
    require_multi_sim = bool(_pick(require_multi_sim, bc_so.require_multi_sim if bc_so else None, ws_so.require_multi_sim if ws_so else None, default=False))
    strict_stages = bool(_pick(strict_stages, bc_so.strict_stages if bc_so else None, ws_so.strict_stages if ws_so else None, default=False))

    gmap: dict[str, str] = {}
    if bc and bc.generics:
        gmap.update(bc.generics)
    for item in generics or []:
        if "=" in item:
            gk, gv = item.split("=", 1)
            gmap[gk] = gv
    eff_generics: list[str] = [f"{k}={v}" for k, v in gmap.items()]
    for item in generics or []:
        if "=" not in item:
            eff_generics.append(item)
    generics = eff_generics or None

    dut_arg: str | None = None
    if dut and str(dut).strip():
        dut_arg = str(_resolve_in_cwd(dut))
    elif bc and bc.dut:
        p_bd = Path(bc.dut)
        dut_arg = str((p_bd if p_bd.is_absolute() else (ws_cfg.root / p_bd)).resolve())
    dut_resolved = dut_arg if (dut_arg and Path(dut_arg).is_file()) else None

    sdc_resolved: str | None = None
    if sdc and str(sdc).strip():
        sdc_resolved = str(_resolve_in_cwd(sdc))
    else:
        raw_cfg_sdc = _pick(None, bc_so.sdc if bc_so else None, ws_so.sdc if ws_so else None)
        if raw_cfg_sdc:
            p_sdc = Path(raw_cfg_sdc)
            sdc_resolved = str((p_sdc if p_sdc.is_absolute() else (ws_cfg.root / p_sdc)).resolve())

    helper_srcs: list[str] = []
    tb_srcs: list[str] = []
    seen_srcs: set[str] = set()

    def _is_tb_file(path_str: str) -> bool:
        p = Path(path_str)
        if tb_is_file and str(p_tb) == path_str:
            return True
        if p.is_file():
            ent = entity_in_file(p)
            if ent and ent.lower() == tb_ent.lower():
                return True
        return False

    def _add_source(path_str: str) -> None:
        if path_str in seen_srcs:
            return
        seen_srcs.add(path_str)
        if _is_tb_file(path_str):
            tb_srcs.append(path_str)
        else:
            helper_srcs.append(path_str)

    dag_lib_files: set[Path] = set()
    if src:
        for s in src:
            if s:
                _add_source(str(_resolve_in_cwd(s)))
    elif not tb_is_file or ws_cfg.config_path is not None:
        dag = resolve_dag(tb_ent, start_cwd=cwd, cfg=ws_cfg)
        for ds in dag.work_sources:
            _add_source(str(Path(ds).resolve()))
        dag_lib_files.update(Path(lp).resolve() for _lib, lp in dag.lib_sources)

    if dut_resolved:
        _add_source(dut_resolved)
    if tb_is_file:
        _add_source(str(p_tb))

    all_srcs: list[str] = [*helper_srcs, *tb_srcs]

    inferred_dut_ent: str | None = None
    if not dut_arg and not dut_top and not (bc and bc.dut_top) and len(all_srcs) > 1:
        inf_file, inf_ent = _infer_dut_from_tb(p_tb if tb_is_file else None, all_srcs, tb_ent)
        if inf_file:
            dut_arg = inf_file
            dut_resolved = inf_file
            inferred_dut_ent = inf_ent

    if dut_top and str(dut_top).strip():
        resolved_dut_top = str(dut_top).strip()
    elif bc and bc.dut_top:
        resolved_dut_top = bc.dut_top
    elif inferred_dut_ent:
        resolved_dut_top = inferred_dut_ent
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

    if affected_since and all_srcs:
        changed_paths = _changed_abs_paths(ws_cfg.root, affected_since)
        if changed_paths is not None:
            closure = {Path(s).resolve() for s in all_srcs} | dag_lib_files
            if not (closure & changed_paths):
                return 0, {
                    "schema_version": 1,
                    "tb": tb_ent,
                    "dut": dut_resolved or dut_arg,
                    "dut_top": resolved_dut_top,
                    "verdict": "SKIP",
                    "returncode": 0,
                    "reason": f"unaffected since {affected_since}",
                    "sims": [],
                    "wall_ms": int((time.perf_counter() - t_start) * 1000),
                    "counts": {"passed": 0, "failed": 0, "errored": 0, "skipped": 0, "executed": 0},
                    "stages": {},
                    "compile_diagnostics": None,
                    "triage": None,
                    "actionable_next_steps": [],
                    "workdir": str(wd),
                    "artifact": None,
                }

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
            cdc_findings: list[Any] = []
            for item in (payload.get("findings") or [])[:5]:
                if isinstance(item, dict):
                    fc = dict(item)
                    if fc.get("file") and fc.get("line") and not fc.get("snippet"):
                        rf = _resolve_loc_file(fc["file"], all_srcs, cwd)
                        if rf:
                            fc["file"] = rf
                            snip = read_source_line(rf, fc["line"])
                            if snip:
                                fc["snippet"] = snip
                    cdc_findings.append(fc)
                else:
                    cdc_findings.append(item)
            stage_results["cdc"] = {
                "status": "pass" if rc == 0 else ("fail" if rc == 1 else "error"),
                "rc": rc,
                "wall_ms": cwall,
                "top": resolved_dut_top,
                "findings_total": payload.get("findings_total", fl.get("findings_total", 0)),
                "crossings_total": payload.get("crossings_total", fl.get("crossings_total", 0)),
                "waived": payload.get("waived", fl.get("waived", 0)),
                "findings": cdc_findings,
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
            chaos_divs: list[Any] = []
            for item in (payload.get("divergences") or [])[:5]:
                if isinstance(item, dict):
                    dc = dict(item)
                    if not (dc.get("file") and dc.get("line")):
                        cands = [str(c) for c in (dc.get("culprits") or []) if c]
                        if dc.get("path") and str(dc["path"]) != "?":
                            cands.append(str(dc["path"]))
                        for cand in cands:
                            loc = locate_signal(cand, all_srcs, base_cwd=cwd)
                            if loc:
                                dc["file"] = loc["file"]
                                dc["line"] = loc["line"]
                                if loc.get("snippet") and not dc.get("snippet"):
                                    dc["snippet"] = loc["snippet"]
                                break
                    elif not dc.get("snippet"):
                        rf = _resolve_loc_file(dc.get("file"), all_srcs, cwd)
                        if rf:
                            dc["file"] = rf
                            snip = read_source_line(rf, dc.get("line"))
                            if snip:
                                dc["snippet"] = snip
                    chaos_divs.append(dc)
                else:
                    chaos_divs.append(item)
            stage_results["chaos"] = {
                "status": "pass" if rc == 0 else ("fail" if rc == 1 else "error"),
                "rc": rc,
                "wall_ms": chwall,
                "divergences_count": payload.get("divergences_count", 0),
                "rdw_collisions": payload.get("rdw_collisions", 0),
                "divergences": chaos_divs,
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

            raw_survs = payload.get("survivors")
            if not isinstance(raw_survs, list):
                cand_rows = payload.get("results") if isinstance(payload.get("results"), list) else payload.get("mutants")
                if isinstance(cand_rows, list):
                    raw_survs = [
                        m
                        for m in cand_rows
                        if isinstance(m, dict)
                        and str(m.get("status") or "").lower() in ("survived", "survived_distinguishable")
                    ]
            top_survivors: list[dict[str, Any]] = []
            for srow in (raw_survs or [])[:3]:
                if not isinstance(srow, dict):
                    continue
                sc = dict(srow)
                sfile = _resolve_loc_file(sc.get("file"), all_srcs, cwd, fallback=dut_resolved or dut_arg)
                if sfile:
                    sc["file"] = sfile
                sline = sc.get("line")
                if not sc.get("snippet"):
                    snip = read_source_line(sfile, sline) if (sfile and sline) else None
                    orig = str(sc.get("orig") or sc.get("original_line") or sc.get("original") or "").strip()
                    if not snip and sline and orig:
                        snip = f"{sline} | {orig}"[:120]
                    if snip:
                        sc["snippet"] = snip
                top_survivors.append(sc)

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
                "survivors": top_survivors,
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
                    fl_frm = payload.get("forkline") if isinstance(payload.get("forkline"), dict) else {}
                    fprop_raw = payload.get("failing_property") or fl_frm.get("failing_property")
                    frm_loc = dict(payload["location"]) if isinstance(payload.get("location"), dict) else None
                    if rc == 1 and not frm_loc:
                        psl_hits = locate_psl_assertions(psl_targets, top=resolved_dut_top, base_cwd=cwd)
                        if not psl_hits and all_srcs != psl_targets:
                            psl_hits = locate_psl_assertions(all_srcs, top=resolved_dut_top, base_cwd=cwd)
                        if psl_hits:
                            fprop = str(fprop_raw or "").strip().lower()
                            matched = (
                                next(
                                    (
                                        h
                                        for h in psl_hits
                                        if fprop and (fprop in h["property"].lower() or h["property"].lower() in fprop)
                                    ),
                                    None,
                                )
                                if fprop
                                else None
                            )
                            frm_loc = matched or psl_hits[0]
                    if isinstance(frm_loc, dict) and frm_loc.get("file") and frm_loc.get("line"):
                        if not frm_loc.get("display_file"):
                            frm_loc["display_file"] = _compact_path(frm_loc["file"], cwd)
                        if not frm_loc.get("snippet"):
                            snip = read_source_line(frm_loc["file"], frm_loc["line"])
                            if snip:
                                frm_loc["snippet"] = snip
                    stage_results["formal"] = {
                        "status": "pass" if rc == 0 else ("fail" if rc == 1 else "error"),
                        "rc": rc,
                        "wall_ms": fwall,
                        "top": resolved_dut_top,
                        "solver": payload.get("solver") or sname,
                        "solver_status": payload.get("solver_status"),
                        "psl_props": fl_frm.get("psl_props", 0) if fl_frm else payload.get("psl_props", 0),
                        "failing_property": fprop_raw,
                        "location": frm_loc,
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
    if doc.get("verdict") == "SKIP":
        reason = doc.get("reason") or "skipped"
        hdr = f"SIGNOFF SKIP {doc.get('tb', '?')} reason={reason} wall_ms={doc.get('wall_ms', 0)}"[:200]
        return [hdr, f"artifact: {doc['artifact']}"] if doc.get("artifact") else [hdr]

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
                    loc = f"{_compact_path(d0.get('file'))}:{d0['line']} " if (d0.get("file") and d0.get("line")) else ""
                    culps = d0.get("culprits") or []
                    culp = f" culprit={culps[0]}" if culps else ""
                    ddesc = f" ({loc}{d0.get('path', '?')} @{d0.get('first_time_ns', '?')}ns{culp})"
                body.append(
                    f"FAIL chaos: divergences={sdata.get('divergences_count', 0)} rdw={sdata.get('rdw_collisions', 0)}{ddesc}"[:200]
                )
            elif sname == "adequacy":
                survs = sdata.get("survivors") or []
                sdesc = ""
                if survs and isinstance(survs[0], dict):
                    s0 = survs[0]
                    if s0.get("file") and s0.get("line"):
                        op_s = (
                            f" [{s0.get('op') or s0.get('operator')}]"
                            if (s0.get("op") or s0.get("operator"))
                            else ""
                        )
                        sdesc = f" ({_compact_path(s0['file'])}:{s0['line']}{op_s})"
                body.append(
                    f"FAIL adequacy: score={sdata.get('mutation_score_pct')}% "
                    f"killed={sdata.get('killed')}/{sdata.get('total_mutants')} survived={sdata.get('survived')}{sdesc}"[:200]
                )
            elif sname == "formal":
                floc = sdata.get("location")
                fdesc = ""
                if isinstance(floc, dict) and floc.get("line"):
                    disp = floc.get("display_file") or _compact_path(floc.get("file"))
                    if disp:
                        fdesc = f" ({disp}:{floc['line']})"
                body.append(
                    f"FAIL formal: status={sdata.get('solver_status')} props={sdata.get('psl_props', 0)}{fdesc}"[:200]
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

    emitted_src = False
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
                emitted_src = True

    if not emitted_src:
        for prio in ("cdc", "chaos", "formal", "adequacy"):
            st_data = stages.get(prio)
            if not isinstance(st_data, dict) or st_data.get("status") != "fail":
                continue
            snip_txt: str | None = None
            if prio == "formal":
                floc = st_data.get("location")
                if isinstance(floc, dict):
                    snip_txt = str(floc["snippet"]) if floc.get("snippet") else read_source_line(floc.get("file"), floc.get("line"))
            else:
                lkey = {"cdc": "findings", "chaos": "divergences", "adequacy": "survivors"}[prio]
                for item in st_data.get(lkey) or []:
                    if isinstance(item, dict):
                        if item.get("snippet"):
                            snip_txt = str(item["snippet"])
                            break
                        if item.get("file") and item.get("line"):
                            snip_txt = read_source_line(item["file"], item["line"])
                            if snip_txt:
                                break
            if snip_txt:
                body.append(f"src: {' '.join(str(snip_txt).split())[:120]}")
                break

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


def _format_llm_workspace_signoff(doc: dict[str, Any]) -> list[str]:
    counts = doc.get("counts") or {}
    header = (
        f"SIGNOFF-WORKSPACE {doc.get('verdict', '?')} pattern={doc.get('pattern', '*')} "
        f"passed={counts.get('passed', 0)}/{doc.get('total', 0)} failed={counts.get('failed', 0)} "
        f"errored={counts.get('errored', 0)} skipped={counts.get('skipped', 0)} wall_ms={doc.get('wall_ms', 0)}"
    )
    body: list[str] = []
    if doc.get("error"):
        body.append(f"error: {' '.join(str(doc['error']).split())[:180]}")
    rows = doc.get("results") or []
    ok_tbs: list[str] = []
    skip_tbs: list[str] = []
    emitted_src = False
    for row in rows:
        if not isinstance(row, dict):
            continue
        verdict = str(row.get("verdict") or "?")
        tb_name = str(row.get("tb") or "?")
        if verdict == "PASS":
            ok_tbs.append(tb_name)
        elif verdict == "SKIP":
            skip_tbs.append(tb_name)
        else:
            detail = row.get("detail") or row.get("error") or f"rc={row.get('rc', 1)}"
            body.append(f"{verdict} {tb_name}: {' '.join(str(detail).split())[:160]}")
            if not emitted_src and row.get("src"):
                body.append(f"src: {' '.join(str(row['src']).split())[:120]}")
                emitted_src = True
    if ok_tbs:
        body.append(f"ok: {', '.join(ok_tbs)}"[:200])
    if skip_tbs:
        body.append(f"skip: {', '.join(skip_tbs)}"[:200])
    if doc.get("artifact"):
        footer = f"artifact: {doc['artifact']}"
        return [header, *body[:13], footer]
    return [header, *body[:14]]


def run_workspace_signoff(
    pattern: str = "*",
    *,
    dut: str | None = None,
    dut_top: str | None = None,
    src: list[str] | None = None,
    generics: list[str] | None = None,
    sims: str | None = None,
    stages: str | None = None,
    repeat: int | None = None,
    min_score: float | None = None,
    budget: int | None = None,
    chaos_seeds: int | None = None,
    rdw: bool | None = None,
    formal_cycles: int | None = None,
    prove: bool | None = None,
    solver: str | None = None,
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
    fail_fast: bool | None = None,
    require_multi_sim: bool | None = None,
    strict_stages: bool | None = None,
    affected_since: str | None = None,
    tags: list[str] | None = None,
    include_skipped: bool = False,
    workdir: str | Path | None = None,
    start_cwd: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    """Discover and sequentially sign off matching workspace testbenches."""
    from tbf.workspace import discover_benches, load_workspace_config

    t_start = time.perf_counter()
    cwd = Path(start_cwd).resolve() if start_cwd else repo_root()
    ws_cfg = load_workspace_config(start_cwd or cwd)
    pat = (pattern or "*").strip() or "*"
    benches = discover_benches(pat, start_cwd=cwd, cfg=ws_cfg)

    req_tags = {t.strip().lower() for item in (tags or []) for t in str(item).split(",") if t.strip()}
    if req_tags:
        benches = [
            (tb_name, tb_path)
            for tb_name, tb_path in benches
            if (bc := ws_cfg.bench_config(tb_name)) is not None and (req_tags & {t.lower() for t in bc.tags})
        ]

    if workdir is not None:
        p_wd = Path(workdir)
        ws_base = (p_wd if p_wd.is_absolute() else (cwd / p_wd)).resolve()
    else:
        base_root = ws_cfg.root if ws_cfg.config_path is not None else repo_root()
        ws_base = (base_root / "build" / "tbf-signoff" / "workspace").resolve()
    ws_base.mkdir(parents=True, exist_ok=True)
    artifact_path = ws_base / "tbf_signoff_workspace.json"

    if not benches:
        tag_note = f" with tags {sorted(req_tags)}" if req_tags else ""
        err_msg = f"no testbenches matched {pat!r}{tag_note}"
        if "*" not in pat and "?" not in pat:
            from ..ux import suggest_testbenches

            sugg = suggest_testbenches(pat, start_cwd=cwd)
            if sugg:
                err_msg += f" (did you mean: {', '.join(sugg)}?)"
        err_doc: dict[str, Any] = {
            "schema_version": 1,
            "pattern": pat,
            "verdict": "ERROR",
            "returncode": 2,
            "error": err_msg,
            "total": 0,
            "wall_ms": int((time.perf_counter() - t_start) * 1000),
            "counts": {"passed": 0, "failed": 0, "errored": 0, "skipped": 0, "executed": 0},
            "results": [],
            "workdir": str(ws_base),
            "artifact": str(artifact_path),
        }
        artifact_path.write_text(json.dumps(err_doc, indent=2) + "\n", encoding="utf-8")
        return 2, err_doc

    rows: list[dict[str, Any]] = []
    for tb_name, _tb_path in benches:
        bc = ws_cfg.bench_config(tb_name)
        if bc is not None and bc.skip and not include_skipped:
            rows.append(
                {
                    "tb": tb_name,
                    "verdict": "SKIP",
                    "rc": 0,
                    "wall_ms": 0,
                    "reason": "skipped by .tbf.yaml",
                    "workdir": None,
                    "artifact": None,
                }
            )
            continue

        b_rc, b_doc = run_signoff(
            tb_name,
            dut=dut,
            dut_top=dut_top,
            src=src,
            generics=generics,
            sims=sims,
            stages=stages,
            repeat=repeat,
            min_score=min_score,
            budget=budget,
            chaos_seeds=chaos_seeds,
            rdw=rdw,
            formal_cycles=formal_cycles,
            prove=prove,
            solver=solver,
            related_clocks=related_clocks,
            sdc=sdc,
            waive=waive,
            fuzz_budget=fuzz_budget,
            fuzz_iters=fuzz_iters,
            oracle=oracle,
            clock=clock,
            reset=reset,
            stop_time=stop_time,
            timeout_s=timeout_s,
            legacy=legacy,
            fail_fast=fail_fast,
            require_multi_sim=require_multi_sim,
            strict_stages=strict_stages,
            affected_since=affected_since,
            workdir=ws_base / tb_name,
            start_cwd=cwd,
        )
        verdict_b = str(
            b_doc.get("verdict")
            or ("PASS" if b_rc == 0 else ("FAIL" if b_rc == 1 else "ERROR"))
        )
        detail_line: str | None = None
        src_line: str | None = None
        if verdict_b not in ("PASS", "SKIP"):
            llm_lines = _format_llm_signoff(b_doc)
            for ln in llm_lines[1:]:
                if ln.startswith(("FAIL ", "ERR  ", "compile:", "error:")) and detail_line is None:
                    detail_line = ln
                elif ln.startswith("src:") and src_line is None:
                    src_line = ln.split("src:", 1)[1].strip()
        row: dict[str, Any] = {
            "tb": tb_name,
            "verdict": verdict_b,
            "rc": b_rc,
            "wall_ms": b_doc.get("wall_ms", 0),
            "dut_top": b_doc.get("dut_top"),
            "counts": b_doc.get("counts"),
            "reason": b_doc.get("reason"),
            "error": b_doc.get("error"),
            "workdir": b_doc.get("workdir"),
            "artifact": b_doc.get("artifact"),
        }
        if detail_line:
            row["detail"] = detail_line
        if src_line:
            row["src"] = src_line
        rows.append(row)

    passed = sum(1 for r in rows if r["verdict"] == "PASS")
    failed = sum(1 for r in rows if r["verdict"] == "FAIL")
    errored = sum(1 for r in rows if r["verdict"] not in ("PASS", "FAIL", "SKIP"))
    skipped = sum(1 for r in rows if r["verdict"] == "SKIP")
    executed = passed + failed + errored

    if errored > 0:
        agg_verdict = "ERROR"
        exit_rc = 2
    elif failed > 0:
        agg_verdict = "FAIL"
        exit_rc = 1
    else:
        agg_verdict = "PASS"
        exit_rc = 0

    wall_total_ms = int((time.perf_counter() - t_start) * 1000)
    ws_doc: dict[str, Any] = {
        "schema_version": 1,
        "pattern": pat,
        "verdict": agg_verdict,
        "returncode": exit_rc,
        "total": len(rows),
        "wall_ms": wall_total_ms,
        "counts": {
            "passed": passed,
            "failed": failed,
            "errored": errored,
            "skipped": skipped,
            "executed": executed,
        },
        "results": rows,
        "workdir": str(ws_base),
        "artifact": str(artifact_path),
    }
    artifact_path.write_text(json.dumps(ws_doc, indent=2) + "\n", encoding="utf-8")
    return exit_rc, ws_doc


def cmd_signoff(args: argparse.Namespace) -> int:
    """CLI handler for ``tbf verify signoff``."""
    fmt = (getattr(args, "format", None) or "human").lower()
    tb = str(getattr(args, "tb", None) or "").strip()
    discover = bool(getattr(args, "discover", False))
    affected_since = getattr(args, "affected_since", None)
    tags = list(getattr(args, "tags", None) or getattr(args, "tag", None) or [])
    include_skipped = bool(getattr(args, "include_skipped", False))
    is_ws = discover or ("*" in tb) or ("?" in tb) or (not tb and bool(affected_since or tags))

    if not tb and not is_ws:
        err_msg = "missing testbench entity or file (pass <tb> or --discover)"
        if fmt == "json":
            emit_format("json", [], {"verdict": "ERROR", "returncode": 2, "tb": "", "error": err_msg, "stages": {}})
        elif fmt == "llm":
            emit_format(
                "llm",
                ["SIGNOFF ERROR - passed=0/0 failed=0 skipped=0 wall_ms=0", f"error: {err_msg}"],
                {"verdict": "ERROR", "tb": "", "error": err_msg},
            )
        else:
            print(f"tbf: signoff: {err_msg}", file=sys.stderr)
        return 2

    workdir = getattr(args, "workdir", None) or getattr(args, "out", None)
    common_kwargs: dict[str, Any] = {
        "dut": getattr(args, "dut", None),
        "dut_top": getattr(args, "dut_top", None),
        "src": list(getattr(args, "src", None) or []) or None,
        "generics": list(getattr(args, "generic", None) or []) or None,
        "sims": getattr(args, "sims", None),
        "stages": getattr(args, "stages", None),
        "repeat": getattr(args, "repeat", None),
        "min_score": getattr(args, "min_score", None),
        "budget": getattr(args, "budget", None),
        "chaos_seeds": getattr(args, "chaos_seeds", None),
        "rdw": getattr(args, "rdw", None),
        "formal_cycles": getattr(args, "formal_cycles", None),
        "prove": getattr(args, "prove", None),
        "solver": getattr(args, "solver", None),
        "related_clocks": list(getattr(args, "related_clocks", None) or []) or None,
        "sdc": getattr(args, "sdc", None),
        "waive": list(getattr(args, "waive", None) or []) or None,
        "fuzz_budget": getattr(args, "fuzz_budget", None) or "3s",
        "fuzz_iters": getattr(args, "fuzz_iters", None),
        "oracle": getattr(args, "oracle", None),
        "clock": getattr(args, "clock", None),
        "reset": getattr(args, "reset", None),
        "stop_time": getattr(args, "stop_time", None),
        "timeout_s": getattr(args, "timeout_s", None),
        "legacy": bool(getattr(args, "legacy", False)),
        "fail_fast": getattr(args, "fail_fast", None),
        "require_multi_sim": getattr(args, "require_multi_sim", None),
        "strict_stages": getattr(args, "strict_stages", None),
        "affected_since": affected_since,
        "workdir": workdir,
        "start_cwd": getattr(args, "_start_cwd", None),
    }

    if is_ws:
        try:
            rc, doc = run_workspace_signoff(
                tb or "*",
                tags=tags or None,
                include_skipped=include_skipped,
                **common_kwargs,
            )
        except (ValueError, subprocess.TimeoutExpired, OSError) as exc:
            if fmt == "json":
                emit_format(
                    "json",
                    [],
                    {"verdict": "ERROR", "returncode": 2, "pattern": tb or "*", "error": str(exc), "results": []},
                )
            elif fmt == "llm":
                emit_format(
                    "llm",
                    [
                        f"SIGNOFF-WORKSPACE ERROR pattern={tb or '*'} passed=0/0 failed=0 errored=0 skipped=0 wall_ms=0",
                        f"error: {exc}",
                    ],
                    {"verdict": "ERROR", "pattern": tb or "*", "error": str(exc)},
                )
            else:
                print(f"tbf: signoff-workspace: {exc}", file=sys.stderr)
            return 2

        if fmt == "json":
            emit_format("json", [], doc)
            return rc
        if fmt == "llm":
            emit_format("llm", _format_llm_workspace_signoff(doc), doc)
            return rc

        counts = doc.get("counts") or {}
        lines = [
            f"tbf: signoff-workspace {doc['verdict']} pattern={doc.get('pattern', '*')} "
            f"passed={counts.get('passed', 0)}/{doc.get('total', 0)} "
            f"failed={counts.get('failed', 0)} errored={counts.get('errored', 0)} "
            f"skipped={counts.get('skipped', 0)} wall_ms={doc.get('wall_ms', 0)}"
        ]
        if doc.get("error"):
            lines.append(f"  error: {doc['error']}")
        for row in doc.get("results") or []:
            extra = row.get("detail") or row.get("reason") or row.get("error") or ""
            extra_s = f" {extra}" if extra else ""
            lines.append(f"  {row.get('verdict', '?'):<5} {row.get('tb', '?')} wall_ms={row.get('wall_ms', 0)}{extra_s}")
        for cmd_s in _workspace_signoff_try_next(doc):
            lines.append(f"  try next: {cmd_s}")
        if doc.get("artifact"):
            lines.append(f"  artifact: {doc['artifact']}")
        emit_format("human", lines, doc)
        return rc

    try:
        rc, doc = run_signoff(tb, **common_kwargs)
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
    if doc.get("reason"):
        lines.append(f"  reason: {doc['reason']}")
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
    for cmd_s in _signoff_try_next(doc):
        lines.append(f"  try next: {cmd_s}")
    if doc.get("artifact"):
        lines.append(f"  artifact: {doc['artifact']}")
    emit_format("human", lines, doc)
    return rc


def _quote_cmd_arg(arg: str) -> str:
    txt = str(arg or "").strip()
    if any(ch.isspace() for ch in txt) and not (txt.startswith('"') and txt.endswith('"')):
        return f'"{txt}"'
    return txt


def _signoff_try_next(doc: dict[str, Any]) -> list[str]:
    if str(doc.get("verdict") or "") in ("PASS", "SKIP"):
        return []
    tb = str(doc.get("tb") or "").strip()
    if not tb:
        return []
    dut_target = _quote_cmd_arg(str(doc.get("dut") or doc.get("dut_top") or tb).strip())
    has_fl = bool(os.environ.get("FORKLINE", "").strip() or shutil.which("forkline"))
    stages = doc.get("stages") if isinstance(doc.get("stages"), dict) else {}
    cmds: list[str] = []

    if isinstance(doc.get("compile_diagnostics"), dict) or (stages.get("run") or {}).get("status") == "error":
        cmds.append(f"tbf env sources {tb}")
    if (stages.get("run") or {}).get("status") == "fail":
        cmds.append(f"tbf run {tb} {'--sim forkline ' if has_fl else ''}--triage".strip())
        if has_fl:
            cmds.append(f"tbf verify fix {tb}")
    xsim_st = stages.get("xsim") or {}
    if xsim_st.get("status") in ("fail", "error"):
        sdirs = xsim_st.get("summary_dirs") or []
        if isinstance(sdirs, list) and sdirs:
            cmds.append(f"tbf verify xsim {' '.join(_quote_cmd_arg(str(x)) for x in sdirs)}")
        else:
            cmds.append(f"tbf verify diff {tb}")
    if (stages.get("cdc") or {}).get("status") in ("fail", "error"):
        cmds.append(f"tbf verify cdc {tb}")
    if (stages.get("chaos") or {}).get("status") in ("fail", "error"):
        cmds.append(f"tbf verify chaos {tb} --rdw")
    if (stages.get("adequacy") or {}).get("status") in ("fail", "error"):
        cmds.append(f"tbf verify fault {tb} --mutate")
    if (stages.get("formal") or {}).get("status") in ("fail", "error"):
        cmds.append(f"tbf verify formal {dut_target} --psl --prove")
    if (stages.get("fuzz") or {}).get("status") in ("fail", "error"):
        cmds.append(f"tbf verify fuzz {tb} --sim forkline" if has_fl else f"tbf verify fuzz {tb}")

    dedup: list[str] = []
    for c in cmds:
        if c not in dedup:
            dedup.append(c)
    return dedup[:3]


def _workspace_signoff_try_next(doc: dict[str, Any]) -> list[str]:
    if str(doc.get("verdict") or "") in ("PASS", "SKIP"):
        return []
    rows = [
        r
        for r in (doc.get("results") or [])
        if isinstance(r, dict) and str(r.get("verdict") or "") not in ("PASS", "SKIP")
    ]
    if not rows:
        return []
    first_tb = str(rows[0].get("tb") or "").strip()
    has_fl = bool(os.environ.get("FORKLINE", "").strip() or shutil.which("forkline"))
    cmds: list[str] = []
    if first_tb:
        cmds.append(f"tbf signoff {first_tb}")
        cmds.append(f"tbf run {first_tb} {'--sim forkline ' if has_fl else ''}--triage".strip())
    if len(rows) > 1:
        cmds.append("tbf signoff --discover --fail-fast")
    dedup: list[str] = []
    for c in cmds:
        if c not in dedup:
            dedup.append(c)
    return dedup[:3]
