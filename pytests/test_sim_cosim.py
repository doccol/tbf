"""Simulator tests. Skipped until Job A's ``tb_tbf_py_*.vhd`` files land.

Selected by name (``test_sim_...``) so ``pytest -k 'not sim'`` stays pure Python.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from tbf_cosim.server import current_server
from tbf_cosim.stdlib_handlers import register_all

LIB = Path(__file__).resolve().parents[1]
EX = LIB / "examples"


def _tb(name: str) -> list[str]:
    path = EX / f"{name}.vhd"
    if not path.is_file():
        pytest.skip(f"{path.name} is not in the tree yet")
    dut = EX / "dut" / "fir_sync.vhd"
    if name == "tb_tbf_py_fir":
        return [str(dut), str(path)]
    return [str(path)]


def _fifo_sim_ok() -> bool:
    """POSIX mkfifo, or Windows named pipes (``WinPipeTransport``)."""
    if os.name == "nt":
        return True
    return hasattr(os, "mkfifo")


def _modes():
    modes = ["file"]
    if _fifo_sim_ok():
        modes.append("fifo")
    return modes


@pytest.mark.parametrize("mode", ["file", "fifo"])
def test_sim_basic_typed(tbf, mode):
    if mode == "fifo" and not _fifo_sim_ok():
        pytest.skip("fifo transport is not available")
    sources = _tb("tb_tbf_py_basic")
    register_all(tbf.registry)
    result = tbf.run("tb_tbf_py_basic", sources, expect="pass", mode=mode, timeout=120)
    assert result.passed


@pytest.mark.parametrize("mode", ["file", "fifo"])
def test_sim_fir_matches_numpy(tbf, mode):
    if mode == "fifo" and not _fifo_sim_ok():
        pytest.skip("fifo transport is not available")
    sources = _tb("tb_tbf_py_fir")
    register_all(tbf.registry)
    tbf.run("tb_tbf_py_fir", sources, expect="pass", mode=mode, timeout=120)


def test_sim_fir_deliberate_fail(tbf):
    sources = _tb("tb_tbf_py_fir")
    register_all(tbf.registry)
    result = tbf.run(
        "tb_tbf_py_fir",
        sources,
        generics={"g_FAIL": 1},
        expect="fail",
        mode="file",
        timeout=120,
    )
    blob = result.report()
    assert "sample" in blob.lower() or any(ch.isdigit() for ch in blob)


def test_sim_handler_raise(tbf):
    sources = _tb("tb_tbf_py_err")
    register_all(tbf.registry)
    result = tbf.run("tb_tbf_py_err", sources, generics={"g_CASE": 1}, expect="fail", mode="file")
    assert "FAIL_ME" in result.report() or "deliberate" in result.report()


def test_sim_call_timeout(tbf):
    sources = _tb("tb_tbf_py_err")
    register_all(tbf.registry)
    result = tbf.run(
        "tb_tbf_py_err",
        sources,
        generics={"g_CASE": 2},
        expect="fail",
        call_timeout=0.3,
        mode="file",
        timeout=30,
    )
    assert "call timeout" in result.report() or "SLEEP" in result.report()


def test_sim_watchdog_when_python_hangs(tbf):
    """A handler that never answers and no call timeout: the simulator blocks in
    its pipe read, and only the harness watchdog ends the run (bounded wall time,
    no leftover simulator process)."""
    # fifo: the simulator blocks in its pipe read. file (Windows): a huge poll
    # limit keeps it polling, so only the watchdog can end the run.
    posix = os.name != "nt" and hasattr(os, "mkfifo")
    mode = "fifo" if posix else "file"
    poll_limit = None if posix else 2_000_000_000
    sources = _tb("tb_tbf_py_err")
    register_all(tbf.registry)
    t0 = time.monotonic()
    result = tbf.run(
        "tb_tbf_py_err",
        sources,
        generics={"g_CASE": 2},
        expect="timeout",
        timeout=5,
        call_timeout=0,
        mode=mode,
        poll_limit=poll_limit,
    )
    assert result.timed_out
    assert "co-sim watchdog" in result.report()
    # timeout=5 s plus the compile of the whole tbf library (about 15 s total on Questa,
    # whose vcom runs once per package); only a hang (poll_limit is 2e9) can exceed this.
    assert time.monotonic() - t0 < 40.0
    import subprocess
    if os.name == "nt":
        cmd = ["powershell", "-NoProfile", "-Command",
               "(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*%s*' -and "
               "$_.Name -like 'nvc*' }).Count" % str(tbf.workdir).replace("'", "''")]
        out = subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
        assert out in ("", "0"), f"leftover simulator processes: {out}"
    else:
        left = subprocess.run(["pgrep", "-f", str(tbf.workdir)], capture_output=True, text=True).stdout.split()
        assert not left, f"leftover processes: {left}"


@pytest.mark.parametrize("mode", ["file", "fifo"])
def test_sim_bench_add(tbf, mode):
    if mode == "fifo" and not _fifo_sim_ok():
        pytest.skip("fifo transport is not available")
    sources = _tb("tb_tbf_py_bench")
    register_all(tbf.registry)
    result = tbf.run(
        "tb_tbf_py_bench",
        sources,
        generics={"g_N": 5000 if os.name != "nt" else 300},
        expect="pass",
        mode=mode,
        timeout=180,
    )
    print(f"{tbf.sim.name} {mode} {result.us_per_call:.1f} us/call (includes simulator work)")


def test_sim_file_mode_poll_limit_fails_cleanly(tbf):
    """File mode: with the server gone the VHDL poll limit ends the call with a
    tbf failure (no watchdog needed)."""
    sources = _tb("tb_tbf_py_basic")
    register_all(tbf.registry)

    def _wrap(fn):
        def inner(*args, _fn=fn):
            srv = current_server()
            if srv is not None:
                srv.request_stop()
            return _fn(*args)

        return inner

    for op, fn in dict(tbf.registry._handlers).items():
        tbf.registry._handlers[op] = _wrap(fn)
    result = tbf.run("tb_tbf_py_basic", sources, expect="fail", timeout=60, call_timeout=0,
                     mode="file", poll_limit=20000)
    assert not result.timed_out
    assert "no response after" in result.report()
