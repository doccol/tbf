"""`tbf verify probe` command handler: probe-tool delegation with portable fallback."""

from __future__ import annotations

import argparse
from pathlib import Path


def cmd_probe(args: argparse.Namespace) -> int:
    """Delegate zero-touch full-design logging/triage to `probe` or Forkline native debug."""
    from ..cli import emit_format, repo_root
    from ..probe_bridge import run_probe_action

    workdir = (
        Path(args.workdir)
        if getattr(args, "workdir", None)
        else Path("build") / "tbf-probe" / args.tb
    )
    sim_name = getattr(args, "sim", "nvc")
    action = getattr(args, "action", "triage")
    srcs = list(getattr(args, "src", None) or [])
    if sim_name == "forkline":
        from ..forkline_native import run_forkline_slice, run_forkline_tree, run_forkline_why

        try:
            sig = getattr(args, "sig", None)
            start_cwd = getattr(args, "_start_cwd", None)
            if action == "tree":
                fres = run_forkline_tree(args.tb, workdir, src=srcs or None, start_cwd=start_cwd)
            elif action == "why" and sig:
                fres = run_forkline_slice(
                    args.tb,
                    workdir,
                    sig=sig,
                    at=getattr(args, "time", None),
                    src=srcs or None,
                    start_cwd=start_cwd,
                )
            else:
                fres = run_forkline_why(
                    args.tb,
                    workdir,
                    sig=sig,
                    src=srcs or None,
                    start_cwd=start_cwd,
                )
            ok = fres.returncode == 0 and isinstance(fres.payload, dict)
            res = {
                "backend": "forkline",
                "ok": ok,
                "tb": args.tb,
                "action": action,
                "payload": fres.payload,
                "error": None if ok else (fres.stderr or fres.stdout or f"exit {fres.returncode}").strip(),
            }
        except FileNotFoundError as exc:
            res = {
                "backend": "forkline",
                "ok": False,
                "tb": args.tb,
                "action": action,
                "error": str(exc),
            }
            lines = [f"tbf probe: backend=forkline ok=False tb={args.tb} action={action}", f"  error: {res['error']}"]
            emit_format(getattr(args, "format", "human"), lines, res)
            return 2
        except Exception as exc:  # noqa: BLE001
            res = {
                "backend": "forkline",
                "ok": False,
                "tb": args.tb,
                "action": action,
                "error": str(exc),
            }
        lines = [f"tbf probe: backend=forkline ok={res.get('ok')} tb={args.tb} action={action}"]
        if res.get("error"):
            lines.append(f"  error: {res['error']}")
        emit_format(getattr(args, "format", "human"), lines, res)
        return 0 if res.get("ok") else 1

    res = run_probe_action(
        tb=args.tb,
        action=action,
        workdir=workdir,
        srcs=srcs,
        sim=sim_name,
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
