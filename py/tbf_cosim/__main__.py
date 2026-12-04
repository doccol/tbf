"""``python -m tbf_cosim`` command line.

``run`` prints one verdict line and exits 0 (pass), 1 (fail), or 2 (timeout).
``serve`` answers until BYE or ``--idle-timeout``. ``sims`` lists adapters.
"""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .registry import Registry, load_handlers
from .server import serve_forever
from .session import Session
from .sims import available_sims, get_sim
from tbf._common import parse_generics as _generics

from .stdlib_handlers import register_all


def _cmd_sims(_args: argparse.Namespace) -> int:
    found = available_sims()
    for name in ("ghdl", "nvc", "fork", "questa"):
        sim = get_sim(name)
        flag = "yes" if name in found else "no"
        print(f"{name}\t{flag}\t{getattr(sim, 'binary', '')}")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    reason = serve_forever(
        workdir=args.workdir,
        mode=args.mode,
        handlers=args.handlers,
        call_timeout=args.call_timeout,
        idle_timeout=args.idle_timeout,
    )
    print(f"tbf_cosim serve {reason}")
    return 0 if reason == "bye" else 2


def _cmd_run(args: argparse.Namespace) -> int:
    reg = Registry()
    if args.stdlib:
        register_all(reg)
    for path in args.handlers:
        load_handlers(path, reg)
    from .defsim import resolve_sim

    args.sim = resolve_sim(args.sim)
    sim = get_sim(args.sim)
    session = Session(
        sim,
        workdir=args.workdir,
        top=args.top,
        sources=args.src,
        registry=reg,
        generics=_generics(args.generic),
        mode=args.mode,
        timeout=args.timeout,
        call_timeout=args.call_timeout,
    )
    result = session.run()
    if result.timed_out:
        print(f"TIMEOUT {result.watchdog_reason}")
        return 2
    if result.passed:
        calls = result.server_stats.calls
        us = result.us_per_call
        print(f"PASS {args.sim} {args.top} calls={calls} us_per_call={us}")
        return 0
    print("FAIL " + result.report().splitlines()[0])
    sys.stderr.write(result.report() + "\n")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tbf_cosim")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="compile and run a testbench")
    run.add_argument("--sim", default=None, choices=("ghdl", "nvc", "fork", "questa"), help="default: TBF_SIM, .tbf.yaml, questa")
    run.add_argument("--top", required=True)
    run.add_argument("--src", action="append", default=[])
    run.add_argument("--handlers", action="append", default=[])
    run.add_argument("-g", "--generic", action="append", default=[])
    run.add_argument("--mode", default="auto")
    run.add_argument("--timeout", type=float, default=120.0)
    run.add_argument("--call-timeout", type=float, default=10.0)
    run.add_argument("--workdir", default=".")
    run.add_argument("--stdlib", action="store_true", help="register stdlib handlers")
    run.set_defaults(func=_cmd_run)

    serve = sub.add_parser("serve", help="answer co-sim calls until BYE or idle")
    serve.add_argument("--workdir", default=".")
    serve.add_argument("--mode", default="auto")
    serve.add_argument("--handlers", action="append", default=[])
    serve.add_argument("--call-timeout", type=float, default=10.0)
    serve.add_argument("--idle-timeout", type=float, default=30.0)
    serve.set_defaults(func=_cmd_serve)

    sims = sub.add_parser("sims", help="list simulators")
    sims.set_defaults(func=_cmd_sims)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
