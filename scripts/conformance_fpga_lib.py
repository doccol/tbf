#!/usr/bin/env python3
"""Run a VUnit conformance sweep against `fpga-library`.

The committed report is the marked section of ``docs/reference/CONFORMANCE.md``. The
default ``--out`` refreshes that section. A path with no markers is written
as a standalone document.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "py"))

from tbf.workspace import WorkspaceConfig, load_workspace_file, resolve_dag  # noqa: E402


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
    ap.add_argument("--fpga-lib", default=os.environ.get("TBF_FPGA_LIBRARY", ""), help="path to fpga-library (or set TBF_FPGA_LIBRARY)")
    ap.add_argument("--sim", default="nvc", help="simulator (default: nvc)")
    ap.add_argument(
        "--out",
        default=str(ROOT / "docs" / "reference" / "CONFORMANCE.md"),
        help="markdown output (refreshes the vunit-conformance markers when present)",
    )
    ap.add_argument("--limit", type=int, default=0, help="optional max non-OSVVM benches to run")
    ap.add_argument("--timeout", type=int, default=20, help="wall-clock timeout per bench in seconds (default: 20)")
    ap.add_argument("--config", default=None, help="optional .tbf.yaml config file applied over fpga-library")
    args = ap.parse_args()

    fl = Path(args.fpga_lib).resolve()
    if not (fl / "lib").is_dir():
        print(f"fpga-library not found at {fl}", file=sys.stderr)
        return 2

    if args.config:
        cfg_path = Path(args.config).resolve()
        ws = load_workspace_file(cfg_path, root=fl)
        if not ws.has_custom_sources:
            ws.has_custom_sources = True
            ws.libraries = {"work": ["lib/**/*.vhd"]}
    else:
        cfg_path = None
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
    if cfg_path is not None:
        env["TBF_CONFIG_FILE"] = str(cfg_path)
        env["TBF_WORKSPACE_ROOT"] = str(fl)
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
        b_cfg = ws.bench_config(tb_ent)
        wall_cap = float(b_cfg.timeout_s) if (b_cfg and b_cfg.timeout_s is not None) else float(args.timeout)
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
            proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=wall_cap)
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
            results.append((tb_ent, rel, "TIMEOUT", f"exceeded {wall_cap:g}s wall time"))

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
    body = "\n".join(lines) + "\n"
    begin = "<!-- vunit-conformance:begin -->"
    end = "<!-- vunit-conformance:end -->"
    existing = out_path.read_text(encoding="utf-8") if out_path.is_file() else ""
    if begin in existing and end in existing:
        section = body
        if section.startswith("# "):
            section = "#" + section
        pre, rest = existing.split(begin, 1)
        _, post = rest.split(end, 1)
        if not pre.endswith("\n"):
            pre += "\n"
        if not post.startswith("\n"):
            post = "\n" + post
        out_path.write_text(f"{pre}{begin}\n{section}{end}{post}", encoding="utf-8")
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(body, encoding="utf-8")
    print(f"PASS={n_pass}/{len(results)} FAIL={n_fail} OSVVM={len(osvvm_tbs)} -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
