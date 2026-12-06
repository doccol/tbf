"""`tbf verify gate` command handler: --repeat flake check + cross-sim verdict match."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


def cmd_gate(args: argparse.Namespace) -> int:
    """Default pass/fail gate: --repeat flake check + cross-sim verdict match."""
    from tbf_cosim.sims import available_sims

    from ..cli import emit_format
    from ..xsim_gate import gate as xsim_gate

    tb = args.tb
    repeat = max(1, int(getattr(args, "repeat", 2)))
    raw_sims = getattr(args, "sims", "auto") or "auto"
    if raw_sims == "auto":
        sims = list(available_sims().keys())
    else:
        sims = [s.strip() for s in raw_sims.split(",") if s.strip()]

    if not sims:
        print("tbf verify gate: no simulators available", file=sys.stderr)
        return 2
    if getattr(args, "require_multi_sim", False) and len(sims) < 2:
        print(
            f"tbf verify gate: --require-multi-sim needs >=2 sims, found {sims}",
            file=sys.stderr,
        )
        return 2

    base_work = (
        Path(args.workdir)
        if getattr(args, "workdir", None)
        else Path("build") / "tbf-gate" / tb
    )
    base_work.mkdir(parents=True, exist_ok=True)

    sim_results: list[dict[str, Any]] = []
    summary_paths: list[str] = []
    all_ok = True

    for sim in sims:
        wdir = base_work / sim
        cmd = [
            sys.executable,
            "-m",
            "tbf",
            "run",
            tb,
            "--sim",
            sim,
            "--repeat",
            str(repeat),
            "--workdir",
            str(wdir),
        ]
        for s in getattr(args, "src", None) or []:
            cmd.extend(["--src", str(s)])
        for g in getattr(args, "generic", None) or []:
            cmd.extend(["-g", str(g)])
        proc = subprocess.run(cmd, capture_output=True, text=True)
        summary_file = wdir / "tbf_summary.json"
        flaky = False
        if summary_file.is_file():
            summary_paths.append(str(summary_file))
            try:
                sdata = json.loads(summary_file.read_text(encoding="utf-8"))
                flaky = bool(sdata.get("repeat", {}).get("flaky", False))
            except Exception:
                pass
        ok = proc.returncode == 0 and not flaky
        if not ok:
            all_ok = False
        sim_results.append(
            {
                "sim": sim,
                "returncode": proc.returncode,
                "flaky": flaky,
                "ok": ok,
                "summary": str(summary_file) if summary_file.is_file() else None,
            }
        )

    xsim_status = "single_sim"
    if len(summary_paths) >= 2:
        xrc = xsim_gate(summary_paths, fmt="json", emit=False)
        xsim_ok = xrc == 0
        xsim_status = "match" if xsim_ok else "mismatch"
        if not xsim_ok:
            all_ok = False

    verdict = "PASS" if all_ok else "FAIL"
    payload = {
        "tb": tb,
        "repeat": repeat,
        "sims": sim_results,
        "xsim": xsim_status,
        "verdict": verdict,
    }
    lines = [
        f"tbf gate: {verdict} tb={tb} repeat={repeat} sims={','.join(sims)} xsim={xsim_status}"
    ]
    for r in sim_results:
        lines.append(
            f"  {r['sim']}: rc={r['returncode']} flaky={r['flaky']} ok={r['ok']}"
        )
    emit_format(getattr(args, "format", "human"), lines, payload)
    return 0 if all_ok else 1
