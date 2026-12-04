"""Warm ``tbf daemon``: stream script lines into a running rig.

On POSIX the daemon creates a FIFO, starts the elaborated rig once, and
writes commands as they arrive. Where FIFOs are not available it falls
back to writing a temporary script and running the rig once (the elab
cache keeps that path cheap).
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from tbf._common import parse_generics, repo_root

__all__ = ["cmd_daemon", "run_stream"]


def _mk_cmd_path(workdir: Path) -> Path:
    return workdir / "rig.cmd"


def run_stream(
    tb: str,
    sim: str,
    commands: list[str],
    workdir: Path | str,
    *,
    generics: dict[str, str] | None = None,
    extra_args: list[str] | None = None,
) -> tuple[int, str]:
    """Run ``commands`` on a warm rig. Returns ``(rc, combined output)``."""
    from .cli import main as tbf_main

    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    gens = dict(generics or {})
    use_fifo = hasattr(os, "mkfifo") and os.name != "nt"
    cmd_path = _mk_cmd_path(workdir)
    if cmd_path.exists() and use_fifo:
        # leave an existing fifo; replace a stale regular file
        if not cmd_path.is_fifo():
            aside = cmd_path.with_name(cmd_path.name + ".aside")
            n = 0
            while aside.exists():
                n += 1
                aside = cmd_path.with_name(f"{cmd_path.name}.aside-{n}")
            cmd_path.rename(aside)
            os.mkfifo(cmd_path)
    elif use_fifo:
        os.mkfifo(cmd_path)
    else:
        body = "".join(line if line.endswith("\n") else line + "\n" for line in commands)
        if not any(line.strip() == "quit" for line in commands):
            body += "quit\n"
        cmd_path.write_text(body, encoding="utf-8")

    gens["g_SCRIPT"] = str(cmd_path.resolve())
    argv = ["run", tb, "--sim", sim, "--workdir", str(workdir)]
    for name, value in gens.items():
        if name == "g_SCRIPT":
            continue
        argv.extend(["-g", f"{name}={value}"])
    argv.extend(["-g", f"g_SCRIPT={gens['g_SCRIPT']}"])
    if extra_args:
        argv.extend(extra_args)

    output: list[str] = []

    def _feed() -> None:
        # Opening a FIFO for write blocks until the sim opens it for read.
        with cmd_path.open("w", encoding="utf-8", buffering=1) as fh:
            for line in commands:
                text = line if line.endswith("\n") else line + "\n"
                fh.write(text)
                fh.flush()
            if not any(line.strip() == "quit" for line in commands):
                fh.write("quit\n")
                fh.flush()

    feeder = None
    if use_fifo:
        feeder = threading.Thread(target=_feed, name="tbf-daemon-feed", daemon=True)
        feeder.start()

    rc = tbf_main(argv)
    if feeder is not None:
        feeder.join(timeout=5)
    # tbf_main printed the human verdict to stdout already.
    return int(rc), "".join(output)


def cmd_daemon(args) -> int:
    """CLI entry: read script lines from stdin (or ``--script``) and stream them."""
    workdir = Path(args.workdir) if args.workdir else repo_root() / "build" / "tbf-run" / args.sim / (args.tb + "-daemon")
    if args.script:
        commands = Path(args.script).read_text(encoding="utf-8").splitlines()
    else:
        commands = [line.rstrip("\n") for line in sys.stdin]
    gens = parse_generics(list(getattr(args, "generic", None) or []))
    extra = ["--format", getattr(args, "format", "human")]
    for src in getattr(args, "src", None) or []:
        extra.extend(["--src", str(src)])
    rc, _ = run_stream(
        args.tb,
        args.sim,
        commands,
        workdir,
        generics=gens,
        extra_args=extra,
    )
    return rc
