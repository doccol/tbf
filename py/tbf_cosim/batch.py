"""Batch stimulus and capture helpers for handler authors.

Python writes one TBV2 file, VHDL streams it at clock rate, then Python
checks the capture in a single RPC. ``stim_file`` lands in the co-sim
workdir (``current_server().workdir``, else the process cwd) under a unique
name. Returned paths use forward slashes so VHDL ``file_open`` can use them
on Windows as well as POSIX.
"""

from __future__ import annotations

import os
from typing import Any

from tbf_vec import read_bv, write_bv

from .server import current_server

__all__ = ["compare", "load_capture", "stim_file"]

_seq = 0


def _workdir() -> str:
    srv = current_server()
    if srv is not None and getattr(srv, "workdir", None):
        return str(srv.workdir)
    return os.getcwd()


def stim_file(name: str, values, dtype, frames=None) -> str:
    """Write ``values`` as TBV2 and return the path the simulator should open."""
    global _seq
    _seq += 1
    base = os.path.basename(str(name).replace("\\", "/"))
    root, ext = os.path.splitext(base)
    if not root:
        root = "stim"
    if not ext:
        ext = ".tbv2"
    fname = "%s-%s-%d%s" % (root, os.getpid(), _seq, ext)
    path = os.path.join(_workdir(), fname)
    write_bv(path, values, dtype, frames=frames)
    return path.replace("\\", "/")


def load_capture(path: str):
    """Read a TBV2 capture.

    A relative path is opened under the co-sim workdir when a server is
    running, which is where the simulator writes.

    With NumPy this is an ndarray (and a frame-length list when the file is
    framed). Without NumPy it is a list, or ``(list, frames)``.
    """
    raw = str(path)
    if not os.path.isabs(raw):
        raw = os.path.join(_workdir(), raw)
    values, frames = read_bv(raw)
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None:
        values = np.asarray(values)
    if frames is not None:
        return values, frames
    return values


def _flat(seq) -> list:
    if isinstance(seq, tuple) and len(seq) == 2 and not isinstance(seq[0], (int, float, str)):
        seq = seq[0]
    try:
        import numpy as np

        if isinstance(seq, np.ndarray):
            return [seq.reshape(-1)[i].item() for i in range(int(seq.size))]
    except ImportError:
        pass
    return list(seq)


def compare(expected, actual, *, tol=0) -> dict:
    """Element-wise compare. ``tol`` is an absolute tolerance (0 is exact)."""
    exp = _flat(expected)
    act = _flat(actual)
    n = max(len(exp), len(act))
    limit = float(tol)
    mismatches = 0
    first = None
    exp_at = None
    act_at = None
    for i in range(n):
        ev = exp[i] if i < len(exp) else None
        av = act[i] if i < len(act) else None
        if ev is None or av is None:
            bad = True
        else:
            bad = abs(float(ev) - float(av)) > limit
        if bad:
            mismatches += 1
            if first is None:
                first = i
                exp_at = ev
                act_at = av
    return {
        "ok": mismatches == 0 and len(exp) == len(act),
        "n": n,
        "mismatches": mismatches,
        "first_index": first,
        "expected_at_first": exp_at,
        "actual_at_first": act_at,
    }


def report_line(result: dict[str, Any]) -> str:
    """``ok`` or a one-line mismatch report for ``py_batch_check``."""
    if result.get("ok"):
        return "ok"
    return (
        "mismatch n=%s mismatches=%s first=%s exp=%s act=%s"
        % (
            result.get("n"),
            result.get("mismatches"),
            result.get("first_index"),
            result.get("expected_at_first"),
            result.get("actual_at_first"),
        )
    )
