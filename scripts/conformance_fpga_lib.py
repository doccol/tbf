#!/usr/bin/env python3
"""Run VUnit conformance sweep against `doccol/fpga-library` and emit docs/VUNIT_CONFORMANCE.md."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "py"))

from tbf.workspace import WorkspaceConfig, resolve_dag  # noqa: E402


def _classify_tb(path: Path) -> str:
    txt = path.read_text(encoding="utf-8", errors="ignore")
    cleaned = re.sub(r"--[^\n]*", "", txt)
    if not re.search(r"\blibrary\s+vunit_lib\b", cleaned, re.IGNORECASE):
        return "NON_VUNIT"
    if re.search(r"\blibrary\s+osvvm\b", cleaned, re.IGNORECASE):
        return "NEEDS_OSVVM"
    return "VUNIT"


def main() -> int:
    ap = argparse.ArgumentParser(description="Run fpga-library VUnit conformance tracker")
    ap.add_argument("--fpga-lib", default="/home/antigravity/doccol/fpga-library", help="path to fpga-library")
    ap.add_argument("--sim", default="nvc", help="simulator (default: nvc)")
    ap.add_argument("--out", default=str(ROOT / "docs" / "VUNIT_CONFORMANCE.md"), help="markdown output path")
    ap.add_argument("--limit", type=int, default=0, help="optional max non-OSVVM benches to run")
    args = ap.parse_args()

    fl = Path(args.fpga_lib).resolve()
    if not (fl / "lib").is_dir():
        print(f"fpga-library not found at {fl}", file=sys.stderr)
        return 2

    ws = WorkspaceConfig(
        root=fl,
        has_custom_sources=True,
        libraries={"work": ["lib/**/*.vhd"]},
    )

    tbs = sorted((fl / "lib").rglob("tb_*.vhd"))
    vunit_tbs: list[Path] = []
    osvvm_tbs: list[Path] = []
    for p in tbs:
        kind = _classify_tb(p)
        if kind == "VUNIT":
            vunit_tbs.append(p)
        elif kind == "NEEDS_OSVVM":
            osvvm_tbs.append(p)

    if args.limit > 0:
        vunit_tbs = vunit_tbs[: args.limit]

    env = {**os.environ, "PYTHONPATH": str(ROOT / "py")}
    results: list[tuple[str, str, str, str]] = []  # (tb, rel, status, note)

    for p in vunit_tbs:
        rel = str(p.relative_to(fl))
        dag = resolve_dag(str(p), start_cwd=fl, cfg=ws)
        tb_ent = dag.top
        if not dag.found or not dag.work_sources:
            results.append((tb_ent, rel, "DAG_FAIL", "no DAG sources"))
            continue
        if any(_classify_tb(Path(s)) == "NEEDS_OSVVM" for s in dag.work_sources):
            osvvm_tbs.append(p)
            continue
        cmd = [
            sys.executable,
            "-m",
            "tbf",
            "run",
            tb_ent,
            "--sim",
            args.sim,
            "--workdir",
            f"/tmp/fl_conf/{tb_ent}",
            "--format",
            "card",
        ]
        for s in dag.work_sources:
            cmd.extend(["--src", s])
        try:
            proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=20)
            blob = (proc.stdout + "\n" + proc.stderr).strip()
            if proc.returncode == 0:
                results.append((tb_ent, rel, "PASS", blob.splitlines()[-1] if blob else ""))
            else:
                first_err = next(
                    (ln.strip() for ln in blob.splitlines() if "cause:" in ln or "FAIL" in ln or "Error:" in ln),
                    blob.splitlines()[0] if blob else "failed",
                )
                results.append((tb_ent, rel, "FAIL", first_err[:120]))
        except subprocess.TimeoutExpired:
            results.append((tb_ent, rel, "TIMEOUT", "exceeded 20s wall time"))

    n_pass = sum(1 for r in results if r[2] == "PASS")
    n_fail = sum(1 for r in results if r[2] != "PASS")
    lines = [
        "# `fpga-library` VUnit Conformance Report",
        "",
        f"- **Simulator**: `{args.sim}`",
        f"- **Pure-VUnit benches tested**: **{len(results)}**",
        f"- **Passed unchanged**: **{n_pass} / {len(results)}**",
        f"- **Failed / partial**: **{n_fail}**",
        f"- **OSVVM-dependent benches (out of scope for pure-VUnit shim)**: **{len(osvvm_tbs)}**",
        "",
        "| Testbench | Path | Status | Note |",
        "|---|---|---|---|",
    ]
    for tb_ent, rel, st, note in results:
        safe_note = note.replace("|", "\\|")
        lines.append(f"| `{tb_ent}` | `{rel}` | **{st}** | {safe_note} |")

    out_path = Path(args.out)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"PASS={n_pass}/{len(results)} FAIL={n_fail} OSVVM={len(osvvm_tbs)} -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
