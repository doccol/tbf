"""Handlers the ``tb_tbf_py_*`` testbenches call.

``FIR`` matches ``tbf_fir`` in ``tbf_vecmath_pkg``: sample ``k`` is
``sum_j taps[j] * x[k-j]`` with ``x`` out of range equal to 0, then an
arithmetic right shift (floor, Python ``>>``). ``DFT_MAG`` matches
``tbf_dft_mag``: unnormalised DFT, real part ``sum x cos``, imaginary part
``-sum x sin``, magnitude ``hypot``. NumPy's ``abs(fft)`` uses that convention;
without NumPy the same sum is evaluated in pure Python.

``require_numpy()`` raises ``ImportError`` with install guidance. ``DFT_MAG``
and ``FFT`` do not call it: they fall back to the pure-Python sum.
"""

from __future__ import annotations

import math
import time
from typing import Any

from .codec import Slv
from .registry import Registry

__all__ = [
    "ADD",
    "DFT_MAG",
    "ECHO_HEX",
    "ECHO_INT",
    "ECHO_INTS",
    "ECHO_REAL",
    "ECHO_REALS",
    "ECHO_SLV",
    "ECHO_STR",
    "FAIL_ME",
    "FFT",
    "FIR",
    "MAC",
    "SATADD",
    "SLEEP",
    "SUM_INTS",
    "register_all",
    "require_numpy",
]


def require_numpy() -> Any:
    try:
        import numpy as np
    except ImportError as exc:
        raise ImportError(
            "NumPy is required for this tbf_cosim handler; "
            "install it with the optional numpy extra (pip install tbf-cosim[numpy])"
        ) from exc
    return np


def ECHO_INT(value: int) -> int:
    return int(value)


def ECHO_REAL(value: float) -> float:
    return float(value)


def ECHO_INTS(values: list[int]) -> list[int]:
    return [int(v) for v in values]


def ECHO_REALS(values: list[float]) -> list[float]:
    return [float(v) for v in values]


def ECHO_SLV(value: Slv) -> Slv:
    if isinstance(value, Slv):
        return value
    return Slv(str(value))


def ECHO_HEX(value: Any) -> Any:
    if isinstance(value, Slv):
        return value
    return str(value)


def ECHO_STR(value: str) -> str:
    return str(value)


def ADD(a: Any, b: Any) -> Any:
    if isinstance(a, float) or isinstance(b, float):
        return float(a) + float(b)
    return int(a) + int(b)


def SUM_INTS(values: list[int]) -> int:
    return sum(int(v) for v in values)


def SLEEP(seconds: float) -> int:
    """Sleep ``seconds`` and return 0 (``i:0``), which ``py_int("SLEEP", ...)`` accepts."""
    time.sleep(float(seconds))
    return 0


def FAIL_ME() -> None:
    raise ValueError("deliberate")


def FIR(taps: list[int], samples: list[int], shift: int = 0) -> list[int]:
    """Integer FIR, bit-exact with ``tbf_fir`` (flooring arithmetic shift)."""
    shift_n = int(shift)
    if shift_n < 0:
        raise ValueError("shift must be >= 0")
    y: list[int] = []
    for n in range(len(samples)):
        acc = 0
        for j, coef in enumerate(taps):
            if n >= j:
                acc += int(coef) * int(samples[n - j])
        if shift_n:
            acc >>= shift_n
        y.append(acc)
    return y


def _dft_mag_python(samples: list[float]) -> list[float]:
    n = len(samples)
    if n == 0:
        return []
    out: list[float] = []
    for k in range(n):
        real = 0.0
        imag = 0.0
        for i, sample in enumerate(samples):
            ang = math.tau * k * i / n
            real += float(sample) * math.cos(ang)
            imag -= float(sample) * math.sin(ang)
        out.append(math.hypot(real, imag))
    return out


def DFT_MAG(samples: list[float]) -> list[float]:
    """Magnitude of the unnormalised DFT, agreeing with ``tbf_dft_mag``."""
    try:
        import numpy as np
    except ImportError:
        return _dft_mag_python(list(samples))
    spec = np.fft.fft(np.asarray(samples, dtype=float))
    return [float(v) for v in np.abs(spec)]


def MAC(left: Any, right: Any = None) -> int:
    """Dot product. Accepts two integer lists (and the probe's ``a ; b`` string)."""
    if right is None and isinstance(left, str) and ";" in left:
        a, b = left.split(";", 1)
        xs = [int(v) for v in a.split()]
        ys = [int(v) for v in b.split()]
        return sum(x * y for x, y in zip(xs, ys))
    return sum(int(x) * int(y) for x, y in zip(left, right))


def SATADD(a: int, b: int) -> int:
    """8-bit saturating add used by the co-sim probe (clamp at 255)."""
    return min(255, int(a) + int(b))


def FFT(n: Any, k: int | None = None) -> Any:
    """Probe FFT: ``|FFT(cos 3 cycles)[k]|``, or magnitudes when given one vector."""
    if isinstance(n, (list, tuple)):
        return DFT_MAG(list(n))
    count = int(n)
    bin_k = int(k or 0)
    try:
        np = require_numpy()
        wave = np.cos(2 * np.pi * 3 * np.arange(count) / count)
        return float(abs(np.fft.fft(wave)[bin_k]))
    except ImportError:
        wave = [math.cos(2 * math.pi * 3 * i / count) for i in range(count)]
        return _dft_mag_python(wave)[bin_k]


def register_all(registry: Registry) -> None:
    for fn in (
        ECHO_INT,
        ECHO_REAL,
        ECHO_INTS,
        ECHO_REALS,
        ECHO_SLV,
        ECHO_HEX,
        ECHO_STR,
        ADD,
        SUM_INTS,
        SLEEP,
        FAIL_ME,
        FIR,
        DFT_MAG,
        MAC,
        SATADD,
        FFT,
    ):
        registry.register(fn.__name__, fn)
