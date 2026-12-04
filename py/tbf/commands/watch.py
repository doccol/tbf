"""`tbf run --watch` — instant edit-save-test loop backed by DAG filtering, --memo, and --format card."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path


def _snapshot_mtimes(roots: list[Path]) -> dict[str, float]:
    skip = {".git", "build", "vunit_out", "__pycache__", ".pytest_cache"}
    mtimes: dict[str, float] = {}
    for root in roots:
        if root.is_file():
            try:
                mtimes[str(root.resolve())] = root.stat().st_mtime
            except OSError:
                pass
        elif root.is_dir():
            for p in root.rglob("*.vhd"):
                if any(part in skip for part in p.parts):
                    continue
                try:
                    mtimes[str(p.resolve())] = p.stat().st_mtime
                except OSError:
                    pass
    return mtimes


def affected_benches(changed_files: list[Path], start_cwd: Path) -> list[str]:
    """Return testbenches whose transitive VHDL DAG touches any path in ``changed_files``."""
    from ..workspace import discover_benches, load_workspace_config, resolve_dag

    changed_res = {p.resolve() for p in changed_files}
    ws = load_workspace_config(start_cwd)
    benches = discover_benches("*", start_cwd=start_cwd, cfg=ws)
    hit: list[str] = []
    for tb_name, _tb_path in benches:
        dag = resolve_dag(tb_name, start_cwd=start_cwd, cfg=ws)
        closure = {Path(s).resolve() for s in dag.work_sources}
        closure.update(Path(s).resolve() for _lib, s in dag.lib_sources)
        if closure & changed_res:
            hit.append(tb_name)
    return hit


def run_watch_loop(
    tb: str,
    run_argv: list[str],
    watch_paths: list[Path],
    *,
    start_cwd: Path | None = None,
    poll_s: float = 0.4,
    max_runs: int = 0,
) -> int:
    """Run `tbf run` once, then re-run affected bench(es) when any `.vhd` file changes."""
    cwd = (start_cwd or Path.cwd()).resolve()
    last_rc = 0
    runs = 0
    prev = _snapshot_mtimes(watch_paths)
    pending_argv = list(run_argv)
    label = tb

    while True:
        runs += 1
        print(f"\n[tbf watch #{runs}] running {label} ...", flush=True)
        proc = subprocess.run([sys.executable, "-m", "tbf", *pending_argv], cwd=str(cwd))
        last_rc = proc.returncode
        if max_runs > 0 and runs >= max_runs:
            return last_rc
        print("[tbf watch] waiting for .vhd changes (Ctrl-C to stop)...", flush=True)
        try:
            while True:
                time.sleep(poll_s)
                cur = _snapshot_mtimes(watch_paths)
                if cur != prev:
                    changed = [Path(k) for k, v in cur.items() if prev.get(k) != v]
                    prev = cur
                    if changed:
                        print(f"[tbf watch] changed: {changed[0].name}", flush=True)
                    if tb == "workspace" and changed:
                        hits = affected_benches(changed, cwd)
                        if hits:
                            label = ", ".join(hits)
                            # Re-run only affected benches by passing a pattern or running sequentially
                            if len(hits) == 1:
                                pending_argv = ["run", hits[0], *[a for a in run_argv[1:] if a != tb]]
                            else:
                                # Run each affected bench sequentially on next cycle via a small runner or workspace filter
                                pending_argv = list(run_argv)
                        else:
                            label = "workspace"
                            pending_argv = list(run_argv)
                    break
        except KeyboardInterrupt:
            print("\n[tbf watch] stopped.")
            return last_rc
