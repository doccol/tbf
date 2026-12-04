#!/usr/bin/env python3
"""Run the VUnit twin of tb_tbf_rerun_suite (case_01 .. case_64 and token).

This is official VUnit (``pip install vunit_hdl``, ``from vunit import VUnit``).
The script calls ``add_vhdl_builtins`` only. It does not call ``add_osvvm`` or
``add_verification_components``.

Usage:
  python3 adapters/examples/run_rerun_suite.py --list
      VUnit's ``--list``. Prints ``lib.entity.test`` names and does not simulate.

  python3 adapters/examples/run_rerun_suite.py --verify-names
      Exit 0 when the short names are exactly case_01 .. case_64 then token.
      Does not simulate. The flag is not a VUnit option; it is removed before
      ``VUnit.from_argv`` sees the rest of the command line.

  python3 adapters/examples/run_rerun_suite.py [VUnit args] [test patterns]
      Compile the builtins and run the suite. Pass ``--output-path`` to keep
      VUnit's database out of the working tree.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "adapters" / "examples" / "tb_vunit_rerun_suite.vhd"
EXPECTED = [f"case_{i:02d}" for i in range(1, 65)] + ["token"]


def _short_names(lib) -> list[str]:
    names: list[str] = []
    for bench in lib.get_test_benches():
        for test in bench.get_tests():
            short = test.name.split(".")[-1]
            names.append(short)
    return names


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    verify = False
    if "--verify-names" in args:
        verify = True
        args = [item for item in args if item != "--verify-names"]
    try:
        from vunit import VUnit
    except ImportError as exc:
        print(f"vunit_hdl is not importable ({exc})", file=sys.stderr)
        return 2

    vu = VUnit.from_argv(argv=args, compile_builtins=False)
    vu.add_vhdl_builtins()
    lib = vu.add_library("tb")
    lib.add_source_file(str(SRC))

    if verify:
        got = _short_names(lib)
        if got == EXPECTED:
            for name in got:
                print(name)
            return 0
        print("short names are not case_01 .. case_64 plus token", file=sys.stderr)
        print(f"expected {len(EXPECTED)} names, got {len(got)}", file=sys.stderr)
        missing = [name for name in EXPECTED if name not in got]
        extra = [name for name in got if name not in EXPECTED]
        if missing:
            print("missing: " + ", ".join(missing), file=sys.stderr)
        if extra:
            print("extra: " + ", ".join(extra), file=sys.stderr)
        if not missing and not extra:
            print("same names, different order", file=sys.stderr)
            for index, (want, have) in enumerate(zip(EXPECTED, got), start=1):
                if want != have:
                    print(f"  {index}: expected {want}, got {have}", file=sys.stderr)
                    break
        return 1

    vu.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
