"""`tbf verify xsim` command handler."""

from __future__ import annotations

import argparse


def cmd_xsim(args: argparse.Namespace) -> int:
    from ..xsim_gate import gate

    return gate(
        list(getattr(args, "results", None) or []),
        fmt=getattr(args, "format", "human"),
    )
