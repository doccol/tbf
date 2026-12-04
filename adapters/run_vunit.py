#!/usr/bin/env python3
"""Run tb_tbf_vunit on NVC. Expect one pass and one fail."""

from pathlib import Path

from vunit import VUnit

ROOT = Path(__file__).resolve().parents[1]

TBF_SRC = [
    ROOT / "src" / "tbf_ctrl_pkg.vhd",
    ROOT / "src" / "tbf_pkg.vhd",
]

vu = VUnit.from_argv(compile_builtins=False)
vu.add_vhdl_builtins()

tbf = vu.add_library("tbf")
for src in TBF_SRC:
    tbf.add_source_file(str(src))
tbf.add_source_file(str(ROOT / "adapters" / "tbf_vunit_pkg.vhd"))

bench = vu.add_library("tb")
bench.add_source_file(str(ROOT / "adapters" / "examples" / "tb_tbf_vunit.vhd"))
# tbf reports a failing check at severity error. Keep the simulator alive so
# tbf_vunit_finish can call VUnit's check. VUnit still fails the test on that
# check during test_runner_cleanup.
vu.set_sim_option("vhdl_assert_stop_level", "failure")

vu.main()
