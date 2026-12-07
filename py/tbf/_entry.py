"""Ultra-fast CLI entrypoint avoiding heavy imports for shell tab completion."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    raw = list(argv) if argv is not None else list(sys.argv[1:])
    if raw[:1] == ["_complete"]:
        from .ux import cmd_internal_complete

        return cmd_internal_complete(raw[1:])

    from .cli import main as _cli_main

    return _cli_main(argv)
