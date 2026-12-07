"""Workspace discovery and CI orchestration (JUnit XML, Cobertura, tags, skip)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from tbf_cosim.defsim import cap_jobs
from tbf_cosim.sims import get_sim

from .._common import emit_format, repo_root
from ..cache import ensure_lib
from ..workspace import discover_benches, load_workspace_config
from .junit_out import _deliver_junit, _junit_exit, _junit_wanted


def _default_jobs() -> int:
    return min(8, os.cpu_count() or 1)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _load_bench_summary_for_junit(row: dict[str, Any], sim_name: str) -> dict[str, Any]:
    tb_name = str(row["tb"])
    if row["verdict"] == "SKIP":
        return {
            "suite": tb_name,
            "sim": sim_name,
            "tests": [{"name": tb_name, "status": "SKIP"}],
            "totals": {"tests": 1, "checks": 0, "failures": 0, "passed_tests": 0},
        }
    wd_raw = row.get("workdir")
    if wd_raw:
        wd = Path(str(wd_raw))
        main_sum = wd / "tbf_summary.json"
        if main_sum.is_file():
            try:
                loaded = json.loads(main_sum.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    out = dict(loaded)
                    if not out.get("suite") or out.get("suite") == "vunit_compat":
                        out["suite"] = tb_name
                    return out
            except (OSError, json.JSONDecodeError):
                pass
        iso_sums = sorted(wd.glob("test_*/tbf_summary.json"))
        if iso_sums:
            tests: list[dict[str, Any]] = []
            failures: list[dict[str, Any]] = []
            tot_checks = 0
            tot_failures = 0
            tot_passed = 0
            for iso_file in iso_sums:
                try:
                    sub = json.loads(iso_file.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(sub, dict):
                    continue
                sub_tests = sub.get("tests") if isinstance(sub.get("tests"), list) else []
                tests.extend(item for item in sub_tests if isinstance(item, dict))
                sub_fails = sub.get("failures") if isinstance(sub.get("failures"), list) else []
                failures.extend(item for item in sub_fails if isinstance(item, dict))
                sub_tot = sub.get("totals") if isinstance(sub.get("totals"), dict) else {}
                tot_checks += int(sub_tot.get("checks") or 0)
                tot_failures += int(sub_tot.get("failures") or 0)
                tot_passed += int(sub_tot.get("passed_tests") or 0)
            return {
                "suite": tb_name,
                "sim": sim_name,
                "wall_ms": row.get("wall_ms", 0),
                "tests": tests or [{"name": tb_name, "status": row["verdict"]}],
                "failures": failures,
                "totals": {
                    "tests": len(tests) or 1,
                    "checks": tot_checks,
                    "failures": tot_failures,
                    "passed_tests": tot_passed,
                },
            }
    sdoc = row.get("summary")
    if isinstance(sdoc, dict):
        out = dict(sdoc)
        if not out.get("suite") or out.get("suite") == "vunit_compat":
            out["suite"] = tb_name
        return out
    return {
        "suite": tb_name,
        "sim": sim_name,
        "wall_ms": row.get("wall_ms", 0),
        "totals": None,
        "error": row.get("stderr") or "missing tbf_summary.json",
    }


def run_workspace_discover(args: argparse.Namespace) -> int:
    """Discover, filter, execute, and aggregate workspace testbenches."""
    start_cwd = getattr(args, "_start_cwd", None)
    pattern = getattr(args, "tb", None) or "*"
    ws_cfg = load_workspace_config(start_cwd)
    benches = discover_benches(pattern, start_cwd=start_cwd, cfg=ws_cfg)

    raw_tags = getattr(args, "tag", None) or []
    req_tags = {t.strip().lower() for item in raw_tags for t in str(item).split(",") if t.strip()}
    if req_tags:
        filtered: list[tuple[str, Path]] = []
        for tb_name, tb_path in benches:
            bc = ws_cfg.bench_config(tb_name)
            if bc is not None and (req_tags & {t.lower() for t in bc.tags}):
                filtered.append((tb_name, tb_path))
        benches = filtered

    fmt = getattr(args, "format", "human")
    if getattr(args, "suite_list", False):
        lines = [name for name, _p in benches]
        data = {
            "pattern": pattern,
            "count": len(benches),
            "benches": [{"tb": name, "path": str(path)} for name, path in benches],
        }
        emit_format(fmt, lines, data)
        return 0

    if not benches:
        tag_note = f" with tags {sorted(req_tags)}" if req_tags else ""
        msg = f"tbf: no testbenches matched {pattern!r}{tag_note}"
        if "*" not in pattern and "?" not in pattern:
            from ..ux import suggest_testbenches

            sugg = suggest_testbenches(pattern, start_cwd=start_cwd)
            if sugg:
                msg += f" (did you mean: {', '.join(sugg)}?)"
        print(msg, file=sys.stderr)
        return 2

    include_skipped = bool(getattr(args, "include_skipped", False))
    runnable: list[tuple[str, Path]] = []
    skipped_set: set[str] = set()
    for tb_name, tb_path in benches:
        bc = ws_cfg.bench_config(tb_name)
        if bc is not None and bc.skip and not include_skipped:
            skipped_set.add(tb_name)
        else:
            runnable.append((tb_name, tb_path))

    ws_base = (
        Path(args.workdir).resolve()
        if getattr(args, "workdir", None)
        else (repo_root() / "build" / "tbf-workspace" / str(args.sim))
    )
    ws_base.mkdir(parents=True, exist_ok=True)

    want_cobertura = getattr(args, "cobertura", None)
    want_cover_spec = getattr(args, "cover_spec", None)
    want_cover = bool(getattr(args, "cover", False) or want_cobertura or want_cover_spec)
    if want_cover and args.sim not in ("nvc", "fork", "forkline"):
        print("tbf: --cover is only supported on nvc, fork, and forkline", file=sys.stderr)
        return 2
    if want_cover_spec and args.sim not in ("nvc", "fork"):
        print("tbf: --cover-spec is only supported on nvc and fork", file=sys.stderr)
        return 2

    if runnable and args.sim != "forkline" and not getattr(args, "no_cache", False):
        try:
            sim_obj = get_sim(args.sim)
            if sim_obj.available():
                ensure_lib(sim_obj, repo_root())
        except (KeyError, OSError, RuntimeError):
            pass

    def _run_bench(entry: tuple[str, Path]) -> dict[str, Any]:
        tb_name, _tb_path = entry
        bench_wd = ws_base / tb_name
        sub_argv = [
            sys.executable,
            "-m",
            "tbf",
            "run",
            tb_name,
            "--sim",
            args.sim,
            "--workdir",
            str(bench_wd),
            "--format",
            "json",
        ]
        if getattr(args, "accel", None):
            sub_argv.extend(["--accel", str(args.accel)])
        if getattr(args, "filter", None):
            sub_argv.extend(["-k", args.filter])
        if getattr(args, "keep_going", False):
            sub_argv.append("--keep-going")
        if getattr(args, "legacy", False):
            sub_argv.append("--legacy")
        if getattr(args, "isolate_tests", False):
            sub_argv.append("--isolate-tests")
        if getattr(args, "stop_time", None):
            sub_argv.extend(["--stop-time", args.stop_time])
        if getattr(args, "timeout", None) is not None:
            sub_argv.extend(["--timeout", str(args.timeout)])
        if getattr(args, "allow_assert", False):
            sub_argv.append("--allow-assert")
        if want_cover:
            sub_argv.append("--cover")
        if want_cover_spec and args.sim in ("nvc", "fork"):
            sub_argv.extend(["--cover-spec", str(want_cover_spec)])
        if getattr(args, "memo", False):
            sub_argv.append("--memo")
        if getattr(args, "no_memo", False):
            sub_argv.append("--no-memo")
        if getattr(args, "affected_since", None):
            sub_argv.extend(["--affected-since", args.affected_since])
        if getattr(args, "no_cache", False):
            sub_argv.append("--no-cache")
        for g in getattr(args, "generic", None) or []:
            sub_argv.extend(["-g", g])
        t0 = time.perf_counter()
        proc = subprocess.run(
            sub_argv,
            cwd=str(start_cwd) if start_cwd else None,
            capture_output=True,
            text=True,
            check=False,
        )
        wall_ms = int((time.perf_counter() - t0) * 1000)
        skipped_aff = proc.stdout.strip().startswith("tbf: SKIP")
        ok = proc.returncode == 0
        summary_doc = None
        if proc.stdout.strip().startswith("{"):
            try:
                summary_doc = json.loads(proc.stdout)
            except ValueError:
                summary_doc = None
        return {
            "tb": tb_name,
            "verdict": "SKIP" if skipped_aff else ("PASS" if ok else "FAIL"),
            "rc": proc.returncode,
            "wall_ms": wall_ms,
            "workdir": str(bench_wd),
            "summary": summary_doc,
            "stderr": proc.stderr or "",
        }

    run_results: dict[str, dict[str, Any]] = {}
    if runnable:
        jobs = args.jobs if getattr(args, "jobs", None) is not None else _default_jobs()
        jobs = cap_jobs(args.sim, max(1, jobs))
        workers = min(jobs, len(runnable))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for res in pool.map(_run_bench, runnable):
                run_results[res["tb"]] = res

    rows: list[dict[str, Any]] = []
    for tb_name, _tb_path in benches:
        if tb_name in skipped_set:
            rows.append(
                {
                    "tb": tb_name,
                    "verdict": "SKIP",
                    "rc": 0,
                    "wall_ms": 0,
                    "workdir": None,
                    "summary": None,
                    "stderr": "",
                    "reason": "skipped by .tbf.yaml",
                }
            )
        else:
            rows.append(run_results[tb_name])

    passed = sum(1 for r in rows if r["verdict"] == "PASS")
    skipped_n = sum(1 for r in rows if r["verdict"] == "SKIP")
    failed = sum(1 for r in rows if r["verdict"] not in ("PASS", "SKIP"))
    failed_benches = [r["tb"] for r in rows if r["verdict"] not in ("PASS", "SKIP")]
    status = "PASS" if failed == 0 else "FAIL"

    artifacts: dict[str, Any] = {"workdir": str(ws_base)}
    cov_summary: dict[str, Any] | None = None
    if want_cobertura and runnable and args.sim in ("nvc", "fork", "forkline"):
        from ..cover_code import discover_cov_dbs, export_cobertura, merge_ncdb, parse_cobertura_summary

        try:
            bench_dirs = [ws_base / tb_name for tb_name, _ in runnable if (ws_base / tb_name).is_dir()]
            dbs = discover_cov_dbs(bench_dirs, sim=args.sim) if bench_dirs else []
            if dbs:
                ext = "fcov.json" if args.sim == "forkline" else "ncdb"
                merged_db = ws_base / f"merged.{ext}"
                merge_ncdb(dbs, merged_db, sim=args.sim, merge_mode="union")
                xml_path = export_cobertura(
                    merged_db,
                    Path(want_cobertura),
                    sim=args.sim,
                    relative=ws_cfg.root,
                )
                cov_summary = parse_cobertura_summary(xml_path)
                artifacts["merged_db"] = str(merged_db)
                artifacts["cobertura"] = str(xml_path)
        except Exception as exc:  # noqa: BLE001
            print(f"tbf: workspace cobertura warning: {exc}", file=sys.stderr)

    if _junit_wanted(args):
        from ..junit import summaries_to_junit

        junit_items = [_load_bench_summary_for_junit(r, str(args.sim)) for r in rows]
        xml = summaries_to_junit(junit_items)
        _deliver_junit(args, xml)
        if getattr(args, "junit_xml", None) and not getattr(args, "_junit_write_failed", False):
            artifacts["junit_xml"] = str(Path(args.junit_xml).resolve())

    payload: dict[str, Any] = {
        "pattern": pattern,
        "sim": args.sim,
        "status": status,
        "passed": passed,
        "failed": failed,
        "skipped": skipped_n,
        "total": len(rows),
        "failed_benches": failed_benches,
        "artifacts": artifacts,
        "results": [{k: v for k, v in r.items() if k not in ("summary", "stderr")} for r in rows],
    }
    if cov_summary is not None:
        payload["code_coverage"] = cov_summary
    _atomic_write_json(ws_base / "workspace_summary.json", payload)

    verbose = bool(getattr(args, "verbose", False))
    if fmt == "json":
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    elif fmt == "card":
        from ..human_fmt import format_card, should_use_color

        use_color = should_use_color()
        for r in rows:
            if r["verdict"] == "SKIP":
                reason = f", {r['reason']}" if r.get("reason") else ""
                print(f"SKIP  {r['tb']}  ({args.sim}{reason})")
                continue
            sdoc = r["summary"]
            card_doc = sdoc
            if isinstance(sdoc, dict) and sdoc.get("totals") is None and isinstance(sdoc.get("tests"), list):
                card_doc = _load_bench_summary_for_junit(r, str(args.sim))
                card_doc["result"] = r["verdict"]
            raw_log = ""
            if isinstance(sdoc, dict):
                clog = (sdoc.get("artifacts") or {}).get("compile_log")
                if clog and Path(str(clog)).is_file():
                    raw_log = Path(str(clog)).read_text(encoding="utf-8", errors="replace")
            if verbose and raw_log:
                sys.stdout.write(raw_log if raw_log.endswith("\n") else raw_log + "\n")
            if card_doc is not None:
                print(
                    format_card(
                        card_doc,
                        raw_log=raw_log,
                        tb=r["tb"],
                        sim=args.sim,
                        wall_ms=r["wall_ms"],
                        color=use_color,
                    )
                )
            else:
                if verbose and r.get("stderr"):
                    sys.stdout.write(r["stderr"])
                print(f"{r['verdict']:<4}  {r['tb']}  ({args.sim}, {r['wall_ms']} ms)")
        if cov_summary is not None:
            print(
                f"coverage: lines={cov_summary['lines_covered']}/{cov_summary['lines_valid']} "
                f"({cov_summary['line_pct']}%) branches={cov_summary['branches_covered']}/{cov_summary['branches_valid']} "
                f"({cov_summary['branch_pct']}%)"
            )
        print(f"tbf: workspace {passed}/{len(rows)} {status} sim={args.sim}")
    elif fmt != "junit":
        for r in rows:
            if fmt == "llm" and r["verdict"] in ("PASS", "SKIP"):
                continue
            print(f"{r['verdict']:<4}  {r['tb']}  wall_ms={r['wall_ms']}")
            if r["rc"] != 0 and isinstance(r["summary"], dict):
                sdoc = r["summary"]
                cd = sdoc.get("compile_diagnostics")
                if verbose:
                    clog = (sdoc.get("artifacts") or {}).get("compile_log")
                    if clog and Path(str(clog)).is_file():
                        txt = Path(str(clog)).read_text(encoding="utf-8", errors="replace")
                        sys.stdout.write(txt if txt.endswith("\n") else txt + "\n")
                if fmt == "llm":
                    if isinstance(cd, dict) and cd.get("diagnostics"):
                        from .formatters import format_llm

                        sys.stdout.write(format_llm(sdoc, r["tb"]))
                    elif sdoc.get("error"):
                        print(f"  error: {sdoc['error']}")
                else:
                    if isinstance(cd, dict) and cd.get("diagnostics"):
                        from ..human_fmt import format_compile_block

                        for ln in format_compile_block(cd, color=False, max_errors=3):
                            print(ln)
                    elif sdoc.get("error"):
                        print(f"  error: {sdoc['error']}")
        if cov_summary is not None:
            print(
                f"coverage: lines={cov_summary['lines_covered']}/{cov_summary['lines_valid']} "
                f"({cov_summary['line_pct']}%) branches={cov_summary['branches_covered']}/{cov_summary['branches_valid']} "
                f"({cov_summary['branch_pct']}%)"
            )
        print(f"tbf: workspace {passed}/{len(rows)} {status} sim={args.sim}")

    return _junit_exit(args, 0 if failed == 0 else 1)
