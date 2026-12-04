"""`tbf verify probe` command handler: doccol/probe delegation with portable fallback."""

from __future__ import annotations

import argparse
from pathlib import Path


def cmd_probe(args: argparse.Namespace) -> int:
    """Delegate zero-touch full-design logging/triage to `probe` with portable fallback."""
    from ..cli import emit_format, repo_root
    from ..probe_bridge import run_probe_action

    workdir = (
        Path(args.workdir)
        if getattr(args, "workdir", None)
        else Path("build") / "tbf-probe" / args.tb
    )
    res = run_probe_action(
        tb=args.tb,
        action=getattr(args, "action", "triage"),
        workdir=workdir,
        srcs=list(getattr(args, "src", None) or []),
        sim=getattr(args, "sim", "nvc"),
        sig=getattr(args, "sig", None),
        time_spec=getattr(args, "time", None),
        project_root=repo_root(),
    )
    lines = [
        f"tbf probe: backend={res.get('backend')} ok={res.get('ok')} tb={args.tb}"
    ]
    if res.get("note"):
        lines.append(f"  {res['note']}")
    if res.get("error"):
        lines.append(f"  error: {res['error']}")
    emit_format(getattr(args, "format", "human"), lines, res)
    return 0 if res.get("ok") else 1
