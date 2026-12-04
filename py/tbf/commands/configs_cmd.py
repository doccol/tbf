"""Thin dispatchers for configs, cosim, flow, daemon, and deprecated aliases."""

from __future__ import annotations

import argparse
import sys

from .._common import warn_deprecated


def _require_tb(args: argparse.Namespace) -> None:
    if not getattr(args, "tb", None):
        raise SystemExit("tbf: missing testbench (positional <tb>)")


def _need_tb(func):
    """Wrap a handler that requires a testbench entity."""

    def wrapped(args: argparse.Namespace) -> int:
        _require_tb(args)
        return func(args)

    wrapped.__name__ = getattr(func, "__name__", "need_tb")
    return wrapped


def _alias(func, old: str, new: str):
    """Wrap a command so a deprecated verb prints one stderr note."""

    def wrapped(args: argparse.Namespace) -> int:
        warn_deprecated(old, new)
        return func(args)

    wrapped.__name__ = getattr(func, "__name__", "alias")
    return wrapped


def _cmd_configs_show(args: argparse.Namespace) -> int:
    from ..configs.plan import configs_show

    return configs_show(args.profile_yaml, args.profile)


def _cmd_configs_sweep(args: argparse.Namespace) -> int:
    from ..configs.plan import configs_sweep

    return configs_sweep(
        args.profile_yaml,
        entity=args.entity,
        pairwise_mode=not args.full,
        fmt=args.format,
        seed=args.seed,
    )


def _cmd_configs_run(args: argparse.Namespace) -> int:
    _require_tb(args)
    from ..configs.plan import configs_run

    return configs_run(
        args.tb,
        args.profile_yaml,
        args.sim,
        pairwise_mode=not args.full,
        jobs=args.jobs,
        entity=args.entity,
        seed=args.seed,
    )


def _cmd_cosim_serve(args: argparse.Namespace) -> int:
    from tbf_cosim.__main__ import main as cosim_main

    argv = ["serve"]
    workdir = getattr(args, "workdir", None)
    if workdir:
        argv.extend(["--workdir", str(workdir)])
    mode = getattr(args, "mode", None)
    if mode:
        argv.extend(["--mode", str(mode)])
    for handler in getattr(args, "handlers", None) or []:
        argv.extend(["--handlers", str(handler)])
    if getattr(args, "call_timeout", None) is not None:
        argv.extend(["--call-timeout", str(args.call_timeout)])
    if getattr(args, "idle_timeout", None) is not None:
        argv.extend(["--idle-timeout", str(args.idle_timeout)])
    return cosim_main(argv)


def _cmd_flow(args: argparse.Namespace) -> int:
    from tbf_flow.cli import cmd_flow

    return cmd_flow(args)


def _cmd_daemon(args: argparse.Namespace) -> int:
    from ..daemon import cmd_daemon

    _require_tb(args)
    return cmd_daemon(args)
