"""Handlers for tb_tbf_py_fir_batch.

BATCH_STIM writes 4096 int16 samples as TBV2. BATCH_CHECK reads the capture
and compares it with the integer FIR (same taps and shift as tb_tbf_py_fir).
"""

from __future__ import annotations

from tbf_cosim.batch import compare, load_capture, report_line, stim_file
from tbf_cosim.stdlib_handlers import FIR

N = 4096
TAPS = [8, 16, 24, 16, 8]
SHIFT = 2


def samples():
    out = []
    for i in range(N):
        out.append((i * 13) % 64 - 32)
    return out


def BATCH_STIM():
    return stim_file("fir_stim", samples(), "i16")


def BATCH_CHECK(path: str):
    actual = load_capture(path)
    expected = FIR(TAPS, samples(), SHIFT)
    return report_line(compare(expected, actual, tol=0))


def register(registry):
    registry.register("BATCH_STIM", BATCH_STIM)
    registry.register("BATCH_CHECK", BATCH_CHECK)
