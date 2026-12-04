"""Server, both transports, and Session watchdog. No VHDL simulator."""

from __future__ import annotations

import os
import sys
import textwrap
import time

import pytest

from tbf_cosim.codec import parse_response
from tbf_cosim.registry import Registry
from tbf_cosim.server import CosimServer, serve_forever
from tbf_cosim.session import Session
from tbf_cosim.sims import Sim
from tbf_cosim.stdlib_handlers import DFT_MAG, FIR, _dft_mag_python, register_all

FAKE = os.path.join(os.path.dirname(__file__), "fake_vhdl_client.py")


def _posix_mkfifo() -> bool:
    """Fake client fifo mode uses ``os.mkfifo`` / ``os.open``, not Windows pipes."""
    return os.name != "nt" and hasattr(os, "mkfifo")


def _client(mode, workdir, lines, timeout=10, crash_after=0, read_delay=0.0):
    import subprocess

    script = os.path.join(workdir, "client_script.txt")
    with open(script, "w", encoding="latin-1", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    cmd = [
        sys.executable,
        FAKE,
        "--mode",
        mode,
        "--workdir",
        workdir,
        "--timeout",
        str(timeout),
        "--script",
        script,
    ]
    if read_delay:
        cmd.extend(["--read-delay", str(read_delay)])
    if crash_after:
        cmd.extend(["--crash-after", str(crash_after)])
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 20)


@pytest.mark.parametrize("mode", ["fifo", "file"])
def test_server_typed_round_trip(tmp_path, mode):
    if mode == "fifo" and not _posix_mkfifo():
        pytest.skip("no mkfifo")
    reg = Registry()
    register_all(reg)

    @reg.handler()
    def boom():
        raise RuntimeError("nope")

    server = CosimServer(reg, workdir=str(tmp_path), mode=mode, call_timeout=2.0)
    server.start()
    try:
        big = "rv:" + ",".join(f"{i}.0" for i in range(100_000))
        lines = [
            "1 HELLO s:tbf_py/1",
            "2 ECHO_INT i:-7",
            "3 ECHO_STR s:hello%20there",
            "4 ECHO_SLV x:A5/8",
            "5 ADD i:20 i:22",
            "6 BOOM",
            "9 PING s:abc",
            "10 ECHO_REALS " + big,
            "11 BYE",
        ]
        proc = _client(mode, str(tmp_path), lines, timeout=30)
        assert proc.returncode == 0, proc.stderr
        replies = [ln for ln in proc.stdout.splitlines() if ln]
        assert replies[0].startswith("1 OK s:tbf_cosim/1")
        assert parse_response(replies[1])[2] == -7
        assert parse_response(replies[2])[2] == "hello there"
        assert str(parse_response(replies[3])[2]) == "10100101"
        assert parse_response(replies[4])[2] == 42
        kind = parse_response(replies[5])
        assert kind[1] == "ERR" and "RuntimeError" in kind[2]
        assert parse_response(replies[6]) == (9, "OK", "abc")
        values = parse_response(replies[7])[2]
        assert len(values) == 100_000 and values[0] == 0.0 and values[-1] == 99999.0
        assert replies[-1].startswith("11 OK n:")
        assert any("seq gap" in item for item in server.stats.anomalies)
        assert server.stats.calls >= 8
    finally:
        server.stop()


def test_call_timeout_and_stop(tmp_path):
    reg = Registry()

    @reg.handler()
    def sleep(seconds):
        import time as _t

        _t.sleep(float(seconds))
        return 1

    mode = "fifo" if _posix_mkfifo() else "file"
    server = CosimServer(reg, workdir=str(tmp_path), mode=mode, call_timeout=0.25)
    server.start()
    t0 = time.monotonic()
    proc = _client(mode, str(tmp_path), ["1 SLEEP r:2.0"], timeout=5)
    elapsed = time.monotonic() - t0
    assert proc.returncode == 0, proc.stderr
    seq, kind, text = parse_response(proc.stdout.strip())
    assert seq == 1 and kind == "ERR" and "call timeout" in text
    assert elapsed < 2.0
    t1 = time.monotonic()
    server.stop()
    assert time.monotonic() - t1 < 2.0


def test_client_crash_stop_returns(tmp_path):
    mode = "fifo" if _posix_mkfifo() else "file"
    reg = Registry()
    register_all(reg)
    server = CosimServer(reg, workdir=str(tmp_path), mode=mode, call_timeout=2.0)
    server.start()
    proc = _client(mode, str(tmp_path), ["1 HELLO s:tbf_py/1", "2 PING s:x"], timeout=5, crash_after=1)
    assert proc.returncode == 9
    t0 = time.monotonic()
    server.stop()
    assert time.monotonic() - t0 < 2.0


def test_idle_shutdown(tmp_path):
    reason = serve_forever(workdir=str(tmp_path), mode="file", idle_timeout=0.4, call_timeout=1.0)
    assert reason == "idle"


def test_fir_and_dft_match_conventions():
    assert FIR([1, -1], [1, 2, 3], 0) == [1, 1, 1]
    assert FIR([1], [-3], 1) == [-2]
    samples = [1.0, 0.0, -1.0, 0.5]
    pure = _dft_mag_python(samples)
    got = DFT_MAG(samples)
    for a, b in zip(pure, got):
        denom = max(abs(a), 1e-15)
        assert abs(a - b) / denom < 1e-9


class _ScriptSim(Sim):
    name = "script"

    def __init__(self, argv):
        self.argv = argv

    def available(self):
        return True

    def compile(self, workdir, tbf_sources, extra_sources, top, generics=None):
        return []

    def run_cmd(self, workdir, top, generics=None):
        return list(self.argv)


class _MissingToolSim(Sim):
    name = "missing"

    def available(self):
        return True

    def compile(self, workdir, tbf_sources, extra_sources, top, generics=None):
        return [["definitely-not-a-real-tool-xyz"]]

    def run_cmd(self, workdir, top, generics=None):
        return ["definitely-not-a-real-tool-xyz"]


def test_compile_missing_executable_is_compile_failure(tmp_path):
    result = Session(
        _MissingToolSim(),
        workdir=str(tmp_path / "run"),
        top="tb",
        sources=[],
        registry=Registry(),
        mode="file",
        timeout=10,
        tbf_sources=[],
    ).run()
    assert result.compile_ok is False
    assert result.returncode != 0
    assert "compile failed" in result.watchdog_reason
    assert "compile command not found: definitely-not-a-real-tool-xyz" in result.stderr
    assert "QUESTA_DIR" in result.stderr


def test_session_watchdog_bounds_wall_time(tmp_path):
    script = tmp_path / "hang.py"
    script.write_text("import time\ntime.sleep(60)\n")
    reg = Registry()
    session = Session(
        _ScriptSim([sys.executable, str(script)]),
        workdir=str(tmp_path / "run"),
        top="tb",
        sources=[],
        registry=reg,
        mode="file",
        timeout=2.0,
        call_timeout=1.0,
        tbf_sources=[],
    )
    t0 = time.monotonic()
    result = session.run()
    wall = time.monotonic() - t0
    assert result.timed_out
    assert "co-sim watchdog" in result.watchdog_reason
    assert wall < 15.0
    assert not result.passed


def test_session_summary_and_nonzero(tmp_path):
    work = tmp_path / "run"
    script = tmp_path / "fail.py"
    script.write_text(
        textwrap.dedent(
            """
            import json, os, sys
            print("TBF FAIL demo.test @ 0 ns  check: expected 1, got 0  -- sample 3")
            print("TBF SUMMARY suite=demo tests=1 checks=1 failures=1 RESULT=FAIL")
            print("TBF RESULT FAIL")
            json.dump({"suite": "demo", "failures": [{"test": "demo", "what": "check",
                       "expected": "1", "actual": "0", "msg": "sample 3"}],
                       "totals": {"tests": 1, "checks": 1, "failures": 1}},
                      open("tbf_summary.json", "w"))
            sys.exit(1)
            """
        )
    )
    session = Session(
        _ScriptSim([sys.executable, str(script)]),
        workdir=str(work),
        top="tb",
        sources=[],
        registry=Registry(),
        mode="file",
        timeout=10,
        tbf_sources=[],
    )
    result = session.run()
    assert result.returncode == 1
    assert result.failures and result.failures[0]["msg"] == "sample 3"
    result.assert_failed(match="sample 3")
    with pytest.raises(AssertionError):
        result.assert_passed()


def test_session_questa_style_rc0_still_fails(tmp_path):
    script = tmp_path / "q.py"
    script.write_text(
        textwrap.dedent(
            """
            import json
            print("TBF RESULT FAIL")
            json.dump({"suite": "q", "failures": [{"msg": "nope", "test": "t", "what": "c",
                       "expected": "1", "actual": "0"}], "totals": {"failures": 1, "checks": 1}},
                      open("tbf_summary.json", "w"))
            """
        )
    )
    result = Session(
        _ScriptSim([sys.executable, str(script)]),
        workdir=str(tmp_path / "run"),
        top="tb",
        sources=[],
        registry=Registry(),
        mode="file",
        timeout=10,
        tbf_sources=[],
    ).run()
    assert result.returncode == 0
    assert not result.passed


def test_session_clean_exit_without_summary(tmp_path):
    script = tmp_path / "clean.py"
    script.write_text("import sys\nsys.exit(0)\n")
    result = Session(
        _ScriptSim([sys.executable, str(script)]),
        workdir=str(tmp_path / "run"),
        top="tb",
        sources=[],
        registry=Registry(),
        mode="file",
        timeout=10,
        tbf_sources=[],
    ).run()
    assert result.returncode == 0
    assert result.summary is None
    assert not result.passed
    with pytest.raises(AssertionError):
        result.assert_passed()


@pytest.mark.parametrize("mode", ["fifo", "file"])
def test_bye_reply_survives_slow_reader(tmp_path, mode):
    """Regression: after BYE the server used to close its response pipe at once,
    which discarded the reply; a simulator that opened the pipe late blocked
    forever (seen once under load as a 120 s watchdog hit on NVC)."""
    if mode == "fifo" and not _posix_mkfifo():
        pytest.skip("no mkfifo")
    reg = Registry()
    register_all(reg)
    server = CosimServer(reg, workdir=str(tmp_path), mode=mode, call_timeout=2.0)
    server.start()
    try:
        proc = _client(mode, str(tmp_path), ["1 HELLO s:tbf_py/1", "2 BYE"], timeout=8, read_delay=0.5)
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip().splitlines()[-1] == "2 OK n:"
    finally:
        server.stop()
