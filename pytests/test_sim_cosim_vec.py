"""Large integer/real vector co-sim round trip. Times the wall clock."""

from __future__ import annotations

import os
import time

from tbf_cosim.stdlib_handlers import register_all

from test_sim_cosim import _tb


def test_sim_cosim_vec(tbf):
    n = 40000 if os.name != "nt" else 2000
    sources = _tb("tb_tbf_py_vec")
    register_all(tbf.registry)
    t0 = time.monotonic()
    result = tbf.run(
        "tb_tbf_py_vec",
        sources,
        generics={"g_N": n},
        expect="pass",
        mode="file",
        timeout=600,
    )
    dt = time.monotonic() - t0
    print(f"{tbf.sim.name} file {dt:.3f} s n={n}")
    assert result.passed
