"""Run the lib/tbf/run_all.sh case table through `tbf run`."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from tbf_cosim.sims import tbf_lib_dir

from ._common import repo_root

_PASS_RE = re.compile(r"^PASS=\(([^)]*)\)", re.M)
_PASSG_RE = re.compile(r"^PASSG=\(([^)]*)\)", re.M)
_FAILS_RE = re.compile(r"^FAILS=\((.*?)\)", re.M | re.S)
_TRAPS_RE = re.compile(r"^LRM_TRAPS=\(([^)]*)\)", re.M)
_TRAPS_VM_RE = re.compile(r'^LRM_TRAPS\+=\("\$\{LRM_TRAPS\[@\]/%/(\w+)\}"\)', re.M)
_QUOTED_RE = re.compile(r'"([^"]*)"')
_STATUS_RE = re.compile(
    r"^tbf: (PASS|FAIL) (\S+) sim=\S+ wall_ms=(\d+) cache=(\S+)\s*$"
)
_SKIP_RE = re.compile(r"^tbf: SKIP\b")
_FLOW_RE = re.compile(r"^TBF FLOW .* RESULT=PASS")
_ID_SAFE_RE = re.compile(r"[^A-Za-z0-9_.@=-]")
_TASK_TBS = frozenset({"tb_tbf_tasks", "tb_tbf_wb_tasks", "tb_tbf_task_attr"})
_GOLDEN = {
    "tb_tbf_rand": ("data/golden_randsig.txt", "RANDSIG "),
    "tb_tbf_tasks": ("data/golden_tasksig.txt", "TASKSIG "),
}


@dataclass(frozen=True)
class Case:
    id: str
    tb: str
    generics: tuple[str, ...]
    expect: str  # "pass" | "fail" | "trap"
    want: str | None = None
    golden: str | None = None
    golden_prefix: str | None = None
    min_flows: int | None = None


def _case_id(tb: str, generics: tuple[str, ...]) -> str:
    if not generics:
        return tb
    shown: list[str] = []
    for g in generics:
        if g.startswith("g_SCRIPT="):
            shown.append("g_SCRIPT=" + Path(g.split("=", 1)[1]).name)
        else:
            shown.append(g)
    return tb + "@" + ",".join(shown)


def _make(
    tb: str,
    generics: tuple[str, ...] = (),
    *,
    expect: str,
    want: str | None = None,
    golden: str | None = None,
    golden_prefix: str | None = None,
    min_flows: int | None = None,
) -> Case:
    return Case(
        id=_case_id(tb, generics),
        tb=tb,
        generics=generics,
        expect=expect,
        want=want,
        golden=golden,
        golden_prefix=golden_prefix,
        min_flows=min_flows,
    )


def load_cases(lib: Path) -> list[Case]:
    text = (lib / "run_all.sh").read_text(encoding="utf-8")
    pass_m = _PASS_RE.search(text)
    fails_m = _FAILS_RE.search(text)
    if pass_m is None or fails_m is None:
        raise ValueError("PASS or FAILS array not found in run_all.sh")
    cases: list[Case] = []
    for tb in pass_m.group(1).split():
        golden = _GOLDEN.get(tb)
        if golden is None:
            cases.append(_make(tb, expect="pass"))
        else:
            cases.append(
                _make(tb, expect="pass", golden=golden[0], golden_prefix=golden[1])
            )
    passg_m = _PASSG_RE.search(text)
    if passg_m is not None:
        for entry in _QUOTED_RE.findall(passg_m.group(1)):
            tb, gen = entry.split(":", 1)
            cases.append(_make(tb, (gen,), expect="pass"))
    for entry in _QUOTED_RE.findall(fails_m.group(1)):
        tb, gen, want = entry.split(":", 2)
        cases.append(_make(tb, (gen,), expect="fail", want=want))
    # LRM runtime traps: tb_tbf_lrm_trap g_CASE=i+1 must stop at the illegal
    # operation (non-zero exit, "LRM BEFORE <name>" printed, "LRM AFTER" not).
    traps_m = _TRAPS_RE.search(text)
    if traps_m is not None:
        names = traps_m.group(1).split()
        for suffix in _TRAPS_VM_RE.findall(text):
            names = names + [n + suffix for n in names]
        for i, name in enumerate(names):
            cases.append(_make("tb_tbf_lrm_trap", (f"g_CASE={i + 1}",), expect="trap", want=name))
    examples = (lib / "examples").as_posix()
    cases.append(
        _make(
            "tb_tbf_rig",
            (f"g_SCRIPT={examples}/rig_demo.script",),
            expect="pass",
            min_flows=30,
        )
    )
    cases.append(
        _make(
            "tb_tbf_rig",
            (f"g_SCRIPT={examples}/rig_guard_fail.script",),
            expect="fail",
            want="mon guard window",
        )
    )
    cases.append(
        _make(
            "tb_tbf_rig",
            (f"g_SCRIPT={examples}/rig_leak.script", "g_LEAK=1"),
            expect="fail",
            want="TBF FAIL tb_tbf_rig",
        )
    )
    ids = [c.id for c in cases]
    assert len(ids) == len(set(ids)), "duplicate case id"
    return cases


def _golden_lines(lib: Path, rel: str) -> list[str]:
    raw = (lib / rel).read_text(encoding="utf-8", errors="replace")
    return [ln.replace("\r", "") for ln in raw.splitlines()]


def _plain_lines(output: str) -> list[str]:
    """Drop the ``# `` (or ``#``) prefix Questa puts on transcript/stdout lines."""
    out = []
    for ln in output.splitlines():
        if ln.startswith("# "):
            ln = ln[2:]
        elif ln.startswith("#"):
            ln = ln[1:]
        out.append(ln)
    return out


def judge(case: Case, rc: int, output: str, lib: Path) -> bool:
    lines = _plain_lines(output)
    plain = "\n".join(lines)
    if case.expect == "pass":
        if rc != 0:
            return False
        if case.golden is not None and case.golden_prefix is not None:
            got = [ln for ln in lines if ln.startswith(case.golden_prefix)]
            if got != _golden_lines(lib, case.golden):
                return False
        if case.min_flows is not None:
            n = sum(1 for ln in lines if _FLOW_RE.match(ln))
            if n != case.min_flows:
                return False
        return True
    if case.expect == "fail":
        if rc == 0 or case.want is None or case.want not in plain:
            return False
        if case.tb in _TASK_TBS and "task=" not in plain:
            return False
        return True
    if case.expect == "trap":
        if rc == 0 or case.want is None:
            return False
        name = re.escape(case.want)
        before = re.search(rf"LRM BEFORE {name}( |$)", plain, re.M)
        after = re.search(rf"LRM AFTER {name}( |$)", plain, re.M)
        return before is not None and after is None
    return False


def case_workdir(root: Path, sim: str, case: Case) -> Path:
    safe = _ID_SAFE_RE.sub("_", case.id)
    return root / "build" / "tbf-suite" / sim / safe


def _parse_run_meta(output: str) -> tuple[str | None, bool]:
    cache: str | None = None
    skipped = False
    for line in output.splitlines():
        m = _STATUS_RE.match(line)
        if m:
            cache = m.group(4)
        if _SKIP_RE.match(line):
            skipped = True
    return cache, skipped


def _memo_row(case: Case, verdict: dict, wall_s: float, root: Path) -> dict:
    output = verdict.get("output") or ""
    rc = int(verdict.get("rc", 1))
    return {
        "id": case.id,
        "tb": case.tb,
        "generics": list(case.generics),
        "expect": case.expect,
        "rc": rc,
        "cache": "memo",
        "skipped": False,
        "ok": judge(case, rc, output, tbf_lib_dir()),
        "wall_s": round(wall_s, 3),
        "memo": True,
        "output_tail": output[-2000:],
    }


def run_case(
    case: Case,
    sim: str,
    root: Path,
    *,
    memo: bool | None,
    affected_since: str | None,
    accel: str | None,
    timeout: float = 900,
    probe_future: Future | None = None,
    saver=None,
) -> dict:
    work = case_workdir(root, sim, case)
    handoff = None
    memo_on = memo is not False and not affected_since and (memo is True or os.environ.get("TBF_MEMO") == "1")
    if probe_future is not None:
        try:
            verdict, handoff, probe_wall = probe_future.result()
        except Exception:
            verdict, handoff, probe_wall = None, None, None
        if verdict is not None:
            return _memo_row(case, verdict, probe_wall or 0.0, root)
    elif memo_on:
        t0 = time.perf_counter()
        from .cli import memo_probe

        verdict = memo_probe(case.tb, sim, list(case.generics), work, accel)
        if verdict is not None:
            return _memo_row(case, verdict, time.perf_counter() - t0, root)
    cmd = [
        sys.executable,
        "-m",
        "tbf",
        "run",
        case.tb,
        "--sim",
        sim,
        "--workdir",
        str(work),
    ]
    for g in case.generics:
        cmd.extend(["-g", g])
    if memo is True:
        cmd.append("--memo")
    elif memo is False:
        cmd.append("--no-memo")
    if affected_since:
        cmd.extend(["--affected-since", affected_since])
    if accel:
        cmd.extend(["--accel", accel])
    env = os.environ.copy()
    py = str(tbf_lib_dir() / "py")
    prev = env.get("PYTHONPATH")
    env["PYTHONPATH"] = py + (os.pathsep + prev if prev else "")
    if handoff:
        # The probe already keyed this run: the child only runs, traces and
        # prints its verdict on one marked line; the record is stored here.
        env["TBF_MEMO_EMIT"] = "1"
    else:
        env.pop("TBF_MEMO_EMIT", None)
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        rc = proc.returncode
        output = proc.stdout or ""
    except subprocess.TimeoutExpired as exc:
        rc = 124
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", errors="replace")
        output = out + "TIMEOUT"
    wall = time.perf_counter() - t0
    if handoff:
        from .cli import split_emit

        output, payload = split_emit(output)
        if saver is not None:
            saver(case, handoff, work, payload)
    cache, skipped = _parse_run_meta(output)
    ok = True if skipped else judge(case, rc, output, tbf_lib_dir())
    return {
        "id": case.id,
        "tb": case.tb,
        "generics": list(case.generics),
        "expect": case.expect,
        "rc": rc,
        "cache": cache,
        "skipped": skipped,
        "ok": ok,
        "wall_s": round(wall, 3),
        "memo": cache == "memo",
        "output_tail": output[-2000:],
    }


def _print_case(sim: str, row: dict, ref: str | None) -> None:
    if row["skipped"]:
        print(f"skip  {sim} {row['id']} (unaffected since {ref})", flush=True)
        return
    if row["ok"]:
        extra = " (memo)" if row["memo"] else ""
        print(f"ok    {sim} {row['id']}{extra}", flush=True)
        return
    print(f"FAIL  {sim} {row['id']}", flush=True)
    tail = row["output_tail"].splitlines()[-20:]
    for line in tail:
        print("    " + line, flush=True)


def run_suite(args) -> int:
    root = repo_root()
    lib = tbf_lib_dir()
    cases = load_cases(lib)
    if getattr(args, "suite_list", False):
        for case in cases:
            print(case.id)
        print(f"{len(cases)} cases")
        return 0
    sim = args.sim
    if getattr(args, "no_memo", False):
        memo: bool | None = False
    elif getattr(args, "memo", False):
        memo = True
    else:
        memo = None
    jobs = max(1, args.jobs or 1)
    from tbf_cosim.defsim import cap_jobs

    jobs = cap_jobs(sim, jobs)
    affected = getattr(args, "affected_since", None)
    accel = getattr(args, "accel", None)
    t0 = time.perf_counter()
    results: list[dict] = []
    memo_on = memo is not False and not affected and (memo is True or os.environ.get("TBF_MEMO") == "1")
    probe_futs: list[Future] | None = None
    probe_thread = None
    if memo_on:
        from .cli import memo_probe

        probe_futs = [Future() for _ in cases]

        def _probe_all():
            for case, fut in zip(cases, probe_futs):
                lst: list = []
                verdict = None
                wall_probe = 0.0
                started = time.perf_counter()
                try:
                    verdict = memo_probe(
                        case.tb,
                        sim,
                        list(case.generics),
                        case_workdir(root, sim, case),
                        accel,
                        miss_out=lst,
                    )
                    wall_probe = time.perf_counter() - started
                except Exception:
                    verdict = None
                    lst = []
                    wall_probe = time.perf_counter() - started
                if not fut.done():
                    fut.set_result((verdict, lst[0] if lst else None, wall_probe))

        probe_thread = threading.Thread(target=_probe_all, name="tbf-memo-probe", daemon=True)
        probe_thread.start()
    # Records from probe misses are stored on one background thread, off the
    # workers' critical path (file writes are slow on Windows).
    save_pool = ThreadPoolExecutor(max_workers=1) if memo_on else None
    save_futs: list = []
    save_lock = threading.Lock()

    def _saver(case, miss, work, payload):
        from .cli import memo_save_emitted

        fut = save_pool.submit(memo_save_emitted, sim, case.tb, miss, work, payload)
        with save_lock:
            save_futs.append((case.id, fut))
    try:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            futs = [
                pool.submit(
                    run_case,
                    case,
                    sim,
                    root,
                    memo=memo,
                    affected_since=affected,
                    accel=accel,
                    probe_future=probe_futs[i] if probe_futs is not None else None,
                    saver=_saver if save_pool is not None else None,
                )
                for i, case in enumerate(cases)
            ]
            as_json = getattr(args, "format", None) == "json"
            for fut in futs:
                row = fut.result()
                results.append(row)
                if not as_json:
                    _print_case(sim, row, affected)
    finally:
        if probe_thread is not None:
            probe_thread.join()
        if save_pool is not None:
            save_pool.shutdown(wait=True)
        from . import memo as _memo

        _memo.flush_stat_index()
    wall = time.perf_counter() - t0
    save_status = []
    for cid, fut in save_futs:
        try:
            save_status.append((cid, fut.result()))
        except Exception as exc:  # noqa: BLE001 - report, never fail the suite on a cache write
            save_status.append((cid, f"error: {exc}"))
    n = len(results)
    skipped = sum(1 for r in results if r["skipped"])
    fail = sum(1 for r in results if not r["ok"])
    ok = sum(1 for r in results if r["ok"] and not r["skipped"])
    memo_n = sum(1 for r in results if r["memo"])
    summary = {
        "suite": "run_all",
        "sim": sim,
        "cases": n,
        "ok": ok,
        "fail": fail,
        "memo": memo_n,
        "skipped": skipped,
        "wall_s": round(wall, 3),
        "case_wall_s": round(sum(r["wall_s"] for r in results), 3),
        "memo_saved": sum(1 for _cid, why in save_status if why == "stored"),
        "memo_not_saved": [{"id": cid, "reason": why} for cid, why in save_status if why != "stored"],
        "results": results,
    }
    out_dir = root / "build" / "tbf-suite" / sim
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / "suite_summary.json"
    tmp = dest.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, dest)
    if as_json:
        print(json.dumps(summary), flush=True)
    else:
        print(
            f"tbf suite run_all sim={sim} cases={n} ok={ok} fail={fail} "
            f"memo={memo_n} skipped={skipped} wall_s={wall:.1f}",
            flush=True,
        )
    return 0 if fail == 0 else 1
