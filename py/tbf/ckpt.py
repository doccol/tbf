"""Python fork-worker for the tbf_abi_v1 checkpoint protocol.

Speaks the F2 pipe protocol to a running fork NVC process after
``tbf_checkpoint`` / ``tbf_ckpt_enter`` has turned it into a forkserver.
There is no C in this module. Linux + CAP_CKPT only; callers fall back
to a sequential run when the capability is absent.

The library CLI must leave ``TBF_CKPT_IN`` / ``TBF_CKPT_OUT`` open when
it spawns the simulator; use :func:`pass_fds_from_env` with
``subprocess.Popen(..., pass_fds=...)``.
"""

from __future__ import annotations

import os
import re
import select
import struct
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

CKPT_MAGIC = 0x54504B43
CMD_SPAWN = 1
CMD_EXIT = 2
ST_SPAWN = 1
ST_REAP = 3
ST_ERROR = 0xFFFFFFFF

_FLOW = re.compile(
    r"^TBF FLOW\s+(\S+)\s+RESULT=(PASS|FAIL)\s+fails=(\d+)\s+"
    r"t_start_ns=(\d+)\s+t_end_ns=(\d+)\s*$"
)


def pass_fds_from_env(env: dict[str, str] | None) -> tuple[int, ...]:
    """File descriptors the simulator child must inherit (TBF_CKPT_IN/OUT)."""
    if not env:
        return ()
    fds: list[int] = []
    for key in ("TBF_CKPT_IN", "TBF_CKPT_OUT"):
        raw = str(env.get(key, "")).strip()
        if raw.isdigit():
            fds.append(int(raw))
    return tuple(fds)


def _write_full(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        if n == 0:
            raise OSError("short write to forkserver")
        view = view[n:]


def _read_full(fd: int, n: int, timeout: float = 60.0) -> bytes:
    buf = bytearray()
    deadline = time.monotonic() + timeout
    while len(buf) < n:
        remain = deadline - time.monotonic()
        if remain <= 0:
            raise TimeoutError(f"forkserver read timed out after {timeout:.1f}s")
        ready, _, _ = select.select([fd], [], [], remain)
        if not ready:
            raise TimeoutError(f"forkserver read timed out after {timeout:.1f}s")
        chunk = os.read(fd, n - len(buf))
        if not chunk:
            raise EOFError("forkserver pipe closed")
        buf.extend(chunk)
    return bytes(buf)


@dataclass
class CkptRun:
    """Result of a forkserver campaign."""

    verdicts: dict[str, str] = field(default_factory=dict)
    leaks: list[str] = field(default_factory=list)
    spawn_ns: list[int] = field(default_factory=list)
    reaps: list[tuple[int, int, int]] = field(default_factory=list)  # pid, status, slot
    wall_s: float = 0.0
    parent_rc: int = 0
    parent_log: Path | None = None
    child_logs: list[Path] = field(default_factory=list)


def _scan_leaks(path: Path, leaks: list[str]) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "LEAK" in line:
            leaks.append(f"{path.name}: {line.strip()}")


def parse_flow_verdicts(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for raw in text.splitlines():
        m = _FLOW.match(raw.strip())
        if m:
            found[m.group(1)] = m.group(2)
    return found


def run_forkserver(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    slots: list[int],
    outdir: Path,
    jobs: int = 4,
    header_timeout: float = 180.0,
    child_timeout: float = 180.0,
) -> CkptRun:
    """Start ``cmd`` (typically ``python -m tbf run ...``) as a forkserver parent.

    ``slots[i]`` is the shm slot / flow index for child ``i`` (0..7).
    Per-child logs land in ``outdir/child-<seq>.log``.
    """
    if os.name == "nt":
        raise RuntimeError("tbf checkpoints require Linux CAP_CKPT")
    if not slots:
        raise ValueError("slots must not be empty")
    if any(s < 0 or s > 7 for s in slots):
        raise ValueError("slots must be in 0..7")
    if jobs < 1:
        raise ValueError("jobs must be >= 1")
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    to_child = os.pipe()
    from_child = os.pipe()
    os.set_inheritable(to_child[0], True)
    os.set_inheritable(from_child[1], True)

    child_env = dict(env)
    child_env["TBF_CKPT_IN"] = str(to_child[0])
    child_env["TBF_CKPT_OUT"] = str(from_child[1])
    child_env["TBF_CKPT_OUTDIR"] = str(outdir.resolve())
    child_env["NVC_MAX_THREADS"] = "1"

    parent_log = outdir / "parent.log"
    result = CkptRun(parent_log=parent_log)
    proc: subprocess.Popen[str] | None = None
    cmd_fd = to_child[1]
    st_fd = from_child[0]
    try:
        with parent_log.open("w", encoding="utf-8") as logf:
            proc = subprocess.Popen(
                cmd,
                cwd=str(cwd),
                env=child_env,
                stdout=logf,
                stderr=subprocess.STDOUT,
                text=True,
                pass_fds=(to_child[0], from_child[1]),
            )
            os.close(to_child[0])
            os.close(from_child[1])
            to_child = (-1, cmd_fd)
            from_child = (st_fd, -1)

            magic, ver = struct.unpack("<II", _read_full(st_fd, 8, timeout=header_timeout))
            if magic != CKPT_MAGIC or ver != 1:
                raise RuntimeError(
                    f"forkserver not ready: magic=0x{magic:08x} ver={ver} "
                    f"(see {parent_log})"
                )

            wall0 = time.perf_counter()
            inflight = 0
            next_i = 0
            reaped = 0
            n = len(slots)
            pids: dict[int, int] = {}
            while reaped < n:
                while inflight < jobs and next_i < n:
                    slot = slots[next_i]
                    _write_full(cmd_fd, struct.pack("<II", CMD_SPAWN, slot))
                    next_i += 1
                    inflight += 1
                tag = struct.unpack("<I", _read_full(st_fd, 4, timeout=child_timeout))[0]
                if tag == ST_ERROR:
                    err = struct.unpack("<i", _read_full(st_fd, 4, timeout=5.0))[0]
                    raise RuntimeError(f"forkserver error {err}")
                if tag == ST_SPAWN:
                    slot, pid, ns = struct.unpack(
                        "<IIQ", _read_full(st_fd, 16, timeout=child_timeout)
                    )
                    result.spawn_ns.append(int(ns))
                    pids[int(pid)] = int(slot)
                elif tag == ST_REAP:
                    pid, status = struct.unpack(
                        "<Ii", _read_full(st_fd, 8, timeout=child_timeout)
                    )
                    result.reaps.append((int(pid), int(status), pids.get(int(pid), -1)))
                    inflight -= 1
                    reaped += 1
                else:
                    raise RuntimeError(f"unknown forkserver status tag {tag:#x}")

            _write_full(cmd_fd, struct.pack("<I", CMD_EXIT))
            result.wall_s = time.perf_counter() - wall0
            try:
                result.parent_rc = proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                raise RuntimeError("forkserver parent did not exit after CMD_EXIT") from None
    finally:
        for fd in (to_child[0], to_child[1], from_child[0], from_child[1]):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    for seq in range(len(slots)):
        path = outdir / f"child-{seq}.log"
        result.child_logs.append(path)
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            result.verdicts.update(parse_flow_verdicts(text))
            _scan_leaks(path, result.leaks)
    if parent_log.is_file():
        _scan_leaks(parent_log, result.leaks)
    return result


def tbf_run_cmd(
    tb: str,
    sim: str,
    workdir: Path,
    *,
    src: list[str],
    generics: dict[str, str],
    accel: str = "on",
    extra: list[str] | None = None,
) -> list[str]:
    cmd = [
        sys.executable,
        "-m",
        "tbf",
        "run",
        tb,
        "--sim",
        sim,
        "--workdir",
        str(workdir),
        "--accel",
        accel,
    ]
    for key, val in generics.items():
        cmd.extend(["-g", f"{key}={val}"])
    for item in src:
        cmd.extend(["--src", str(item)])
    if extra:
        cmd.extend(extra)
    return cmd
