"""Independent golden vectors for tbf_vecmath_pkg.

Python is the reference. The VHDL package is adjusted to match these
formulas, not the other way around.

  sine: round_half_away(amp * sin(2*pi*periods*i/n + phase))
        round_half_away(x) = floor(abs(x)+0.5) * sign(x)
        (math_real.round is half away from zero, same rule)
  FIR:  y[n] = sum_k h[k] * x[n-k]  with x[<0] = 0, then y >> shift
        Python >> is floor division, including negatives.
  LFSR: Galois, taps 0x80200003, right shift. state 0 stays 0.
        Each stored word is the signed 32-bit view of the state after
        one step. Seed must be non-zero (a zero seed never leaves 0).
  DFT:  X[k] = sum_n x[n] * exp(-j*2*pi*k*n/N), magnitude then the
        same half-away round to an integer. Naive O(N^2), math.sin/cos.

VHDL integer accumulation is 32-bit. These vectors stay inside that range
(sine amplitude 1000, tap sum 16, shift 3).
"""

import math
import os

import math

from tbf_vec import write_bv, write_i32

_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")


def round_half_away(x):
    if x >= 0.0:
        return int(math.floor(x + 0.5))
    return -int(math.floor(-x + 0.5))


def sine_q(n, amp, periods=1, phase=0.0):
    out = []
    for i in range(n):
        x = amp * math.sin(2.0 * math.pi * periods * i / n + phase)
        out.append(round_half_away(x))
    return out


def fir(x, h, shift):
    y = []
    for n in range(len(x)):
        acc = 0
        for k in range(len(h)):
            if n >= k:
                acc += h[k] * x[n - k]
        y.append(acc >> shift)
    return y


def lfsr32_next(s):
    s &= 0xFFFFFFFF
    if s == 0:
        return 0
    nxt = (s >> 1) & 0x7FFFFFFF
    if s & 1:
        nxt ^= 0x80200003
    return nxt & 0xFFFFFFFF


def to_signed32(u):
    u &= 0xFFFFFFFF
    if u >= 0x80000000:
        return u - 0x100000000
    return u


def lfsr32_seq(seed, n):
    s = seed & 0xFFFFFFFF
    out = []
    for _ in range(n):
        s = lfsr32_next(s)
        out.append(to_signed32(s))
    return out


def dft_mag_q(x):
    n = len(x)
    mags = []
    for k in range(n):
        re = 0.0
        im = 0.0
        for i in range(n):
            ang = -2.0 * math.pi * k * i / n
            re += x[i] * math.cos(ang)
            im += x[i] * math.sin(ang)
        mags.append(round_half_away(math.sqrt(re * re + im * im)))
    return mags


def f64_bulk(n=40000):
    """Bit-exact binary64 samples, specials first, then a deterministic tail."""
    sub = math.ldexp(1.0, -1074)
    min_norm = math.ldexp(1.0, -1022)
    max_f = sys_max_float()
    head = [
        -0.0,
        0.0,
        sub,
        -sub,
        min_norm,
        -min_norm,
        1e308,
        -1e308,
        max_f,
        -max_f,
        math.pi,
        -math.pi,
        1.0,
        -1.0,
        0.5,
        2.0,
    ]
    tail = []
    for i in range(n - len(head)):
        tail.append(math.sin(i * 0.17) * math.ldexp(1.0, (i % 40) - 20))
    return head + tail


def sys_max_float():
    # (2 - 2^-52) * 2^1023, the largest finite binary64 value.
    return math.ldexp(2.0 - math.ldexp(1.0, -52), 1023)


def i8_bulk():
    vals = [-128, 127]
    for i in range(510):
        vals.append(((i * 17) % 256) - 128)
    return vals


def i16_bulk():
    vals = [-32768, 32767]
    for i in range(1022):
        vals.append(((i * 37) % 65536) - 32768)
    return vals


def i32_frames():
    data = list(range(-5, 55))
    return data, [10, 20, 30]


def main():
    os.makedirs(_DATA, exist_ok=True)
    sine = sine_q(64, 1000, 3)
    write_i32(os.path.join(_DATA, "sine_q.bin"), sine)
    write_i32(
        os.path.join(_DATA, "fir_golden.bin"),
        fir(sine, [1, 2, 3, 4, 3, 2, 1], 3),
    )
    write_i32(
        os.path.join(_DATA, "lfsr_golden.bin"),
        lfsr32_seq(0xACE1ACE1, 32),
    )
    write_i32(
        os.path.join(_DATA, "dft_mag_q.bin"),
        dft_mag_q(sine[:16]),
    )
    write_bv(os.path.join(_DATA, "tbv2_f64.bin"), f64_bulk(40000), "f64")
    write_bv(os.path.join(_DATA, "tbv2_i8.bin"), i8_bulk(), "i8")
    write_bv(os.path.join(_DATA, "tbv2_i16.bin"), i16_bulk(), "i16")
    framed, lengths = i32_frames()
    write_bv(
        os.path.join(_DATA, "tbv2_i32_frames.bin"),
        framed,
        "i32",
        frames=lengths,
    )


if __name__ == "__main__":
    main()
