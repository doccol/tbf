"""Per-window CRC-32 signatures shared with lib/tbf/src/tbf_sig_pkg.vhd and lib/debug/rtl/dbg_sig_misr.vhd.

One beat is ``nbytes`` probe bytes, little endian. A window signature is
``zlib.crc32`` of the concatenated beat bytes. ``TOTAL`` is ``zlib.crc32`` of
the window signatures packed as 4-byte little-endian words.
"""

from __future__ import annotations

import math
import re
import zlib
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "ID_SIG",
    "OFF_ID",
    "OFF_CTRL",
    "OFF_WIN",
    "OFF_SKIP",
    "OFF_BEATS",
    "OFF_COUNT",
    "OFF_TOTAL",
    "OFF_WIN_IDX",
    "OFF_WIN_SIG",
    "OFF_PERTURB",
    "OFF_INFO",
    "CTRL_ARM",
    "CTRL_CLEAR",
    "CTRL_FLUSH",
    "PERTURB_EN",
    "beat_bytes",
    "window_sigs",
    "total",
    "Beat",
    "parse_beats_log",
    "load_beats",
    "SigLine",
    "parse_sig_lines",
    "first_mismatch",
    "MisrModel",
    "Measurement",
    "measure_model",
    "choose_window",
    "Localization",
    "localize",
    "beat_time_ns",
]

ID_SIG = 0xDB61C600
OFF_ID = 0x00
OFF_CTRL = 0x04
OFF_WIN = 0x08
OFF_SKIP = 0x0C
OFF_BEATS = 0x10
OFF_COUNT = 0x14
OFF_TOTAL = 0x18
OFF_WIN_IDX = 0x1C
OFF_WIN_SIG = 0x20
OFF_PERTURB = 0x24
OFF_INFO = 0x28
CTRL_ARM = 1
CTRL_CLEAR = 2
CTRL_FLUSH = 4
PERTURB_EN = 0x80000000

_U32 = 0xFFFFFFFF
_SIG_RE = re.compile(
    r"TBF SIG name=(\S+) win=(\d+) sig=([0-9A-Fa-f]{8}) beat0=(\d+) t_ns=(\d+)"
)
_TOK_RE = re.compile(r"(j|t_ns|hex)=(\S*)")


def beat_bytes(value: int, nbytes: int) -> bytes:
    """``value`` masked to ``nbytes`` bytes, little endian."""
    if nbytes < 0:
        raise ValueError("nbytes must be >= 0")
    if nbytes == 0:
        return b""
    mask = (1 << (nbytes * 8)) - 1
    return (value & mask).to_bytes(nbytes, "little")


def window_sigs(beats, window: int, skip: int = 0, flush: bool = False) -> list[int]:
    """CRC-32 of each window of beat byte-strings.

    Window ``k`` is ``beats[skip + k*window : skip + (k+1)*window]``.
    ``window <= 0`` is treated as 1. A trailing partial window is included
    only when ``flush`` is true and the partial window is non-empty.
    """
    width = window if window > 0 else 1
    if skip < 0:
        raise ValueError("skip must be >= 0")
    out: list[int] = []
    i = skip
    n = len(beats)
    while i < n:
        chunk = beats[i : i + width]
        if len(chunk) < width and not flush:
            break
        if not chunk:
            break
        digest = zlib.crc32(b"".join(chunk)) & _U32
        out.append(digest)
        if len(chunk) < width:
            break
        i += width
    return out


def total(sigs) -> int:
    """CRC-32 of window signatures as 4-byte little-endian words. ``total([]) == 0``."""
    blob = b"".join(int(s).to_bytes(4, "little") for s in sigs)
    return zlib.crc32(blob) & _U32


@dataclass(frozen=True)
class Beat:
    j: int
    t_ns: int
    data: bytes


def parse_beats_log(text: str) -> list[Beat]:
    """Parse beat lines ``j=<int> t_ns=<int> hex=<hex>`` in any token order.

    Extra tokens are ignored. An empty ``hex=`` yields ``b""``. Lines without
    ``j=`` are skipped. Order of returned beats matches the file.
    """
    beats: list[Beat] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        fields = {k: v for k, v in _TOK_RE.findall(line)}
        if "j" not in fields:
            continue
        hex_text = fields.get("hex", "")
        data = bytes.fromhex(hex_text) if hex_text else b""
        t_ns = int(fields["t_ns"]) if "t_ns" in fields and fields["t_ns"] != "" else 0
        beats.append(Beat(j=int(fields["j"]), t_ns=t_ns, data=data))
    return beats


def load_beats(path) -> list[Beat]:
    """Read a UTF-8 beats log and parse it."""
    text = Path(path).read_text(encoding="utf-8")
    return parse_beats_log(text)


@dataclass(frozen=True)
class SigLine:
    name: str
    win: int
    sig: int
    beat0: int
    t_ns: int


def parse_sig_lines(text: str, name: str | None = None) -> list[SigLine]:
    """Find ``TBF SIG name=...`` records anywhere on a line.

    Simulators prefix report text; the pattern is searched, not anchored.
    ``name`` keeps only that signature stream.
    """
    found: list[SigLine] = []
    for line in text.splitlines():
        m = _SIG_RE.search(line)
        if m is None:
            continue
        got = m.group(1)
        if name is not None and got != name:
            continue
        found.append(
            SigLine(
                name=got,
                win=int(m.group(2)),
                sig=int(m.group(3), 16),
                beat0=int(m.group(4)),
                t_ns=int(m.group(5)),
            )
        )
    return found


def first_mismatch(a, b) -> int | None:
    """First index where ``a[i] != b[i]``.

    When the common prefix matches and the lengths differ, return
    ``min(len(a), len(b))``. Return ``None`` when the sequences are equal.
    """
    n = min(len(a), len(b))
    for i in range(n):
        if a[i] != b[i]:
            return i
    if len(a) != len(b):
        return n
    return None


class MisrModel:
    """Python model of the dbg_sig_misr register block.

    The ring holds the first ``N = 2**n_log2`` window signatures after CLEAR.
    Later windows still update ``count`` and ``TOTAL``.
    """

    def __init__(self, n_log2: int = 6, nbytes: int = 9, win: int = 16, arm: bool = True):
        if n_log2 < 0:
            raise ValueError("n_log2 must be >= 0")
        self.n_log2 = n_log2
        self.nbytes = nbytes
        self.N = 1 << n_log2
        self.arm = bool(arm)
        self.win = win & _U32
        self.skip = 0
        self.perturb = 0
        self.win_idx = 0
        self.beats = 0
        self.count = 0
        self.in_win = 0
        self._buf = bytearray()
        self.total_sigs: list[int] = []
        self.ring: list[int] = [0] * self.N

    def _close(self) -> None:
        sig = zlib.crc32(bytes(self._buf)) & _U32
        if self.count < self.N:
            self.ring[self.count] = sig
        self.count += 1
        self.total_sigs.append(sig)
        self._buf.clear()
        self.in_win = 0

    def beat(self, value: int) -> None:
        if not self.arm:
            return
        j = self.beats
        data = bytearray(beat_bytes(value, self.nbytes))
        if (self.perturb & PERTURB_EN) and j == (self.perturb & 0x7FFFFFFF):
            if data:
                data[0] ^= 1
        self.beats += 1
        if j >= self.skip:
            self._buf.extend(data)
            self.in_win += 1
            if self.in_win == max(self.win, 1):
                self._close()

    def write(self, off: int, val: int) -> None:
        val &= _U32
        if off == OFF_CTRL:
            self.arm = bool(val & CTRL_ARM)
            if val & CTRL_CLEAR:
                self.beats = 0
                self.count = 0
                self.in_win = 0
                self._buf.clear()
                self.total_sigs = []
            if (val & CTRL_FLUSH) and self.in_win > 0:
                self._close()
            return
        if off == OFF_WIN:
            self.win = val
        elif off == OFF_SKIP:
            self.skip = val
        elif off == OFF_WIN_IDX:
            self.win_idx = val
        elif off == OFF_PERTURB:
            self.perturb = val

    def read(self, off: int) -> int:
        if off == OFF_ID:
            return ID_SIG
        if off == OFF_CTRL:
            return int(self.arm)
        if off == OFF_WIN:
            return self.win
        if off == OFF_SKIP:
            return self.skip
        if off == OFF_BEATS:
            return self.beats
        if off == OFF_COUNT:
            return self.count
        if off == OFF_TOTAL:
            return total(self.total_sigs)
        if off == OFF_WIN_IDX:
            return self.win_idx
        if off == OFF_WIN_SIG:
            return self.ring[self.win_idx % self.N] if self.N else 0
        if off == OFF_PERTURB:
            return self.perturb
        if off == OFF_INFO:
            return self.N | ((self.nbytes & 0xFFFF) << 16)
        return 0


@dataclass
class Measurement:
    beats: int
    count: int
    total: int
    sigs: list[int]


def measure_model(model: MisrModel, values, window: int, skip: int) -> Measurement:
    """One hardware-style measurement: CLEAR, program, ARM, beat, FLUSH, read."""
    model.write(OFF_CTRL, CTRL_CLEAR)
    model.write(OFF_WIN, window)
    model.write(OFF_SKIP, skip)
    model.write(OFF_CTRL, CTRL_ARM)
    for value in values:
        model.beat(value)
    model.write(OFF_CTRL, CTRL_FLUSH)
    n = model.read(OFF_COUNT)
    limit = min(n, model.N)
    sigs: list[int] = []
    for i in range(limit):
        model.write(OFF_WIN_IDX, i)
        sigs.append(model.read(OFF_WIN_SIG))
    return Measurement(
        beats=model.read(OFF_BEATS),
        count=n,
        total=model.read(OFF_TOTAL),
        sigs=sigs,
    )


def choose_window(n_beats: int, window: int, n_ring: int) -> int:
    """Coarsest window that still fits the capture into the signature ring."""
    if n_ring <= 0:
        raise ValueError("n_ring must be > 0")
    need = math.ceil(n_beats / n_ring) if n_beats > 0 else 0
    return max(1, window, need)


@dataclass
class Localization:
    beat: int | None
    window0: int | None
    first_window: int
    steps: list[dict]
    runs: int
    reason: str

    def as_dict(self) -> dict:
        return {
            "beat": self.beat,
            "window0": self.window0,
            "first_window": self.first_window,
            "steps": self.steps,
            "runs": self.runs,
            "reason": self.reason,
        }


def _step(w: int, skip: int, k, m: Measurement) -> dict:
    return {
        "window": w,
        "skip": skip,
        "mismatch": k,
        "beats": m.beats,
        "count": m.count,
    }


def localize(measure, ref, window: int, n_ring: int, factor: int = 8, max_runs: int = 32) -> Localization:
    """Narrow a signature mismatch to one beat.

    ``measure(w, skip)`` is one board run and returns a ``Measurement``.
    ``ref`` is the reference beat byte-strings from simulation.
    """
    if factor < 2:
        raise ValueError("factor must be >= 2")
    first_w = choose_window(len(ref), window, n_ring)
    w = first_w
    skip = 0
    m = measure(w, 0)
    runs = 1
    ref_sigs = window_sigs(ref, w, 0, flush=True)
    if m.total == total(ref_sigs) and m.count == len(ref_sigs) and m.beats == len(ref):
        step = _step(w, skip, None, m)
        return Localization(None, None, first_w, [step], 1, "match")

    k = first_mismatch(m.sigs, ref_sigs[: len(m.sigs)])
    if k is None:
        k = first_mismatch(m.sigs, ref_sigs)
    if k is None:
        k = min(len(m.sigs), len(ref_sigs))
    window0 = k
    steps = [_step(w, skip, k, m)]

    while True:
        skip = skip + k * w
        if w == 1:
            return Localization(skip, window0, first_w, steps, runs, "localized")
        w = max(1, w // factor)
        if runs >= max_runs:
            return Localization(None, window0, first_w, steps, runs, "max_runs")
        m = measure(w, skip)
        runs += 1
        ref_sigs = window_sigs(ref, w, skip, flush=True)
        k = first_mismatch(m.sigs, ref_sigs[: len(m.sigs)]) if m.sigs else None
        if k is None and m.beats != len(ref):
            k = min(len(m.sigs), len(ref_sigs))
        if k is None:
            steps.append(_step(w, skip, None, m))
            return Localization(None, window0, first_w, steps, runs, "vanished")
        steps.append(_step(w, skip, k, m))


def beat_time_ns(beats: list[Beat], j: int) -> int | None:
    """``t_ns`` of the beat whose index is ``j``, or ``None`` if absent."""
    for beat in beats:
        if beat.j == j:
            return beat.t_ns
    return None
