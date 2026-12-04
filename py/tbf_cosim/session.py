"""Build a testbench, run it beside ``CosimServer``, and stop it if it hangs.

``RunResult.us_per_call`` is ``sim_wall_seconds / calls * 1e6``. The wall clock
starts when the simulator process is spawned and stops when it exits (or is
killed). It includes VHDL work, process startup, and every co-sim call, so it
is not a pure Python round trip. ``calls_per_s`` is the inverse. ``rtt_us`` is
the mean Python service time (request accepted through response written), which
is the interval the server can actually measure. The protocol has no
timestamps, so the gap between response N and request N+1 is simulator time,
not wire latency.

The simulator is started with ``start_new_session=True``. On Linux the child
also sets ``PR_SET_PDEATHSIG`` to ``SIGKILL`` so an orphaned simulator dies
with pytest. The watchdog kills the process group with ``SIGTERM``, waits two
seconds, then ``SIGKILL``. On Windows it uses ``taskkill /T /F``.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .registry import Registry
from .server import CosimServer
from .sims import Sim, default_tbf_sources

__all__ = ["RunResult", "Session"]

_FAIL_LINE = re.compile(r"^TBF FAIL\b")
_SUMMARY_LINE = re.compile(r"^TBF SUMMARY\b")
_RESULT_LINE = re.compile(r"^TBF RESULT\b")


@dataclass
class RunResult:
    returncode: int | None
    timed_out: bool
    watchdog_reason: str
    summary: dict[str, Any] | None
    failures: list[dict[str, Any]]
    stdout: str
    stderr: str
    server_stats: Any
    sim_wall_s: float
    calls_per_s: float | None
    us_per_call: float | None
    rtt_us: float | None
    tbf_fail_lines: list[str] = field(default_factory=list)
    tbf_summary_line: str = ""
    tbf_result_line: str = ""
    compile_ok: bool = True

    @property
    def passed(self) -> bool:
        if self.timed_out or not self.compile_ok:
            return False
        if self.returncode not in (0, None) and self.returncode != 0:
            return False
        if self.failures:
            return False
        if self.tbf_result_line.startswith("TBF RESULT FAIL"):
            return False
        if self.returncode is None:
            return False
        if self.summary is None:
            return False
        if (self.summary.get("totals") or {}).get("failures", 0):
            return False
        if "RESULT=FAIL" in self.tbf_summary_line:
            return False
        return True

    def assert_passed(self) -> "RunResult":
        if self.passed:
            return self
        raise AssertionError(self.report())

    def assert_failed(self, match: str | None = None) -> "RunResult":
        if self.passed:
            raise AssertionError("co-sim run passed; expected a failure\n" + self.report())
        if match is not None:
            blob = self.report()
            if match not in blob:
                raise AssertionError(f"failure text does not contain {match!r}\n" + blob)
        return self

    def report(self) -> str:
        lines = [
            f"returncode={self.returncode} timed_out={self.timed_out} compile_ok={self.compile_ok}",
        ]
        if self.watchdog_reason:
            lines.append(self.watchdog_reason)
        for fail in self.failures:
            lines.append(
                "FAIL {test} {what}: expected {expected!r} got {actual!r} {msg}".format(
                    test=fail.get("test", ""),
                    what=fail.get("what", ""),
                    expected=fail.get("expected", ""),
                    actual=fail.get("actual", ""),
                    msg=fail.get("msg", ""),
                )
            )
        lines.extend(self.tbf_fail_lines)
        errors = getattr(self.server_stats, "errors", None) or []
        for err in errors:
            lines.append(f"server: {err}")
        tail = "\n".join(self.stdout.splitlines()[-40:])
        if tail:
            lines.append("--- stdout tail ---")
            lines.append(tail)
        err_tail = "\n".join(self.stderr.splitlines()[-20:])
        if err_tail:
            lines.append("--- stderr tail ---")
            lines.append(err_tail)
        return "\n".join(lines)


class Session:
    def __init__(
        self,
        sim: Sim,
        workdir: str,
        top: str,
        sources: list[str],
        registry: Registry,
        generics: dict[str, object] | None = None,
        mode: str = "auto",
        timeout: float = 120.0,
        call_timeout: float | None = 10.0,
        tbf_sources: list[str] | None = None,
        poll_limit: int = 2_000_000,
    ) -> None:
        self.poll_limit = poll_limit
        self.sim = sim
        self.workdir = workdir
        self.top = top
        self.sources = list(sources)
        self.registry = registry
        self.generics = dict(generics or {})
        if (
            mode == "auto"
            and getattr(sim, "name", None) == "forkline"
            and not os.environ.get("TBF_COSIM_MODE", "").strip()
        ):
            # Forkline's VHDL textio uses buffered regular files rather than
            # streaming POSIX FIFOs or Windows named pipes, so auto-select
            # file transport unless TBF_COSIM_MODE or the caller overrides it.
            mode = "file"
        self.mode = mode
        self.timeout = timeout
        self.call_timeout = call_timeout
        self.tbf_sources = list(tbf_sources) if tbf_sources is not None else default_tbf_sources()
        self.server: CosimServer | None = None

    def run(self) -> RunResult:
        os.makedirs(self.workdir, exist_ok=True)
        out_path = os.path.join(self.workdir, "sim.stdout")
        err_path = os.path.join(self.workdir, "sim.stderr")
        proc_holder: dict[str, subprocess.Popen[Any] | None] = {"p": None}
        server = CosimServer(
            self.registry,
            workdir=self.workdir,
            mode=self.mode,
            call_timeout=self.call_timeout,
            poll_limit=self.poll_limit,
            alive=lambda: proc_holder["p"] is None or proc_holder["p"].poll() is None,
        )
        self.server = server
        try:
            compile_rc, compile_out, compile_err = self._compile()
            if compile_rc != 0:
                return self._result(
                    server,
                    returncode=compile_rc,
                    timed_out=False,
                    reason=f"compile failed with exit {compile_rc}",
                    stdout=compile_out,
                    stderr=compile_err,
                    wall=0.0,
                    compile_ok=False,
                )
            server.start()
            with open(out_path, "w", encoding="utf-8", errors="replace") as out_fh, open(
                err_path, "w", encoding="utf-8", errors="replace"
            ) as err_fh:
                cmd = self.sim.run_cmd(self.workdir, self.top, self.generics)
                env = self.sim.env(self.workdir)
                popen_kw: dict[str, Any] = dict(
                    args=cmd,
                    cwd=self.workdir,
                    env=env,
                    stdout=out_fh,
                    stderr=err_fh,
                    start_new_session=True,
                )
                preexec = _preexec()
                if preexec is not None:
                    popen_kw["preexec_fn"] = preexec
                if getattr(self.sim, "name", None) == "fork":
                    from .shm import reset_default_hal_shm
                    reset_default_hal_shm()
                started = time.perf_counter()
                proc = subprocess.Popen(**popen_kw)
                proc_holder["p"] = proc
                timed_out, reason = self._watch(proc, server, started)
                wall = time.perf_counter() - started
                if proc.poll() is None:
                    _kill_tree(proc)
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
            # Files are closed; the simulator is dead. Stop the server without
            # waiting for BYE (a failing test often never sends it).
            server.stop()
            server.join(timeout=5)
            stdout = _read(out_path)
            stderr = _read(err_path)
            if compile_out:
                stdout = compile_out + stdout
            if compile_err:
                stderr = compile_err + stderr
            return self._result(
                server,
                returncode=proc.returncode,
                timed_out=timed_out,
                reason=reason,
                stdout=stdout,
                stderr=stderr,
                wall=wall,
                compile_ok=True,
            )
        finally:
            server.stop()
            server.join(timeout=2)

    def _compile(self) -> tuple[int, str, str]:
        chunks_out: list[str] = []
        chunks_err: list[str] = []
        env = self.sim.env(self.workdir)
        for cmd in self.sim.compile(self.workdir, self.tbf_sources, self.sources, self.top, self.generics):
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=self.workdir,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout,
                )
            except subprocess.TimeoutExpired as exc:
                chunks_out.append(exc.stdout or "")
                chunks_err.append(exc.stderr or "")
                chunks_err.append(f"compile timeout: {cmd}")
                return 124, "".join(chunks_out), "".join(chunks_err)
            except OSError as exc:
                if not isinstance(exc, FileNotFoundError) and getattr(exc, "errno", None) != 2:
                    raise
                argv0 = cmd[0] if cmd else ""
                chunks_err.append(
                    f"compile command not found: {argv0} (is the simulator on PATH / QUESTA_DIR set?)"
                )
                return 127, "".join(chunks_out), "".join(chunks_err)
            chunks_out.append(proc.stdout or "")
            chunks_err.append(proc.stderr or "")
            if proc.returncode != 0:
                return proc.returncode, "".join(chunks_out), "".join(chunks_err)
        return 0, "".join(chunks_out), "".join(chunks_err)

    def _watch(self, proc: subprocess.Popen[Any], server: CosimServer, started: float) -> tuple[bool, str]:
        deadline = started + self.timeout
        while proc.poll() is None:
            now = time.perf_counter()
            if now >= deadline:
                last = server.stats.last_request or ""
                alive = bool(server._thread and server._thread.is_alive())
                reason = (
                    f"co-sim watchdog: simulator still running after {self.timeout:g}s; "
                    f"last request: {last}; server alive: {alive}"
                )
                _kill_tree(proc)
                return True, reason
            thread = server._thread
            if thread is not None and not thread.is_alive() and not server.stopped_cleanly:
                detail = server._crashed
                reason = f"co-sim server thread died unexpectedly: {detail!r}; last request: {server.stats.last_request}"
                _kill_tree(proc)
                return False, reason
            time.sleep(0.05)
        return False, ""

    def _result(
        self,
        server: CosimServer,
        *,
        returncode: int | None,
        timed_out: bool,
        reason: str,
        stdout: str,
        stderr: str,
        wall: float,
        compile_ok: bool,
    ) -> RunResult:
        summary = _load_summary(self.workdir)
        failures = list(summary.get("failures") or []) if summary else []
        fail_lines = [ln for ln in stdout.splitlines() if _FAIL_LINE.match(ln.strip())]
        summary_lines = [ln.strip() for ln in stdout.splitlines() if _SUMMARY_LINE.match(ln.strip())]
        result_lines = [ln.strip() for ln in stdout.splitlines() if _RESULT_LINE.match(ln.strip())]
        calls = server.stats.calls
        us = (wall / calls * 1e6) if calls and wall else (0.0 if calls == 0 else None)
        per_s = (calls / wall) if calls and wall else None
        mean = server.stats.mean_server_time
        rtt = (mean * 1e6) if mean is not None else None
        if timed_out and not reason:
            reason = (
                f"co-sim watchdog: simulator still running after {self.timeout:g}s; "
                f"last request: {server.stats.last_request}; server alive: True"
            )
        return RunResult(
            returncode=returncode,
            timed_out=timed_out,
            watchdog_reason=reason,
            summary=summary,
            failures=failures,
            stdout=stdout,
            stderr=stderr,
            server_stats=server.stats,
            sim_wall_s=wall,
            calls_per_s=per_s,
            us_per_call=us,
            rtt_us=rtt,
            tbf_fail_lines=fail_lines,
            tbf_summary_line=summary_lines[-1] if summary_lines else "",
            tbf_result_line=result_lines[-1] if result_lines else "",
            compile_ok=compile_ok,
        )


def _load_summary(workdir: str) -> dict[str, Any] | None:
    path = os.path.join(workdir, "tbf_summary.json")
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _read(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _preexec() -> Callable[[], None] | None:
    if os.name == "nt":
        return None
    if not os.path.exists("/proc/self"):
        return None

    def _set() -> None:
        import ctypes
        import signal

        try:
            libc = ctypes.CDLL("libc.so.6", use_errno=True)
        except OSError:
            return
        PR_SET_PDEATHSIG = 1
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGKILL)

    return _set


def _kill_tree(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            capture_output=True,
            timeout=10,
        )
        return
    import signal

    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        proc.terminate()
        return
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.05)
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            proc.kill()
        except OSError:
            pass
