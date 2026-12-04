"""TBV2 bulk vectors: Python round trip and a bit-exact simulator pass."""

from __future__ import annotations

from tbf_cosim.sims import tbf_lib_dir
import math
import os
import struct
import time
from pathlib import Path

import pytest

from tbf_vec import encode_bv, read_bv, read_i32, write_bv, write_i32

from _tbf_cli_util import REPO, have, run_tbf

DATA = tbf_lib_dir() / "data"
SIMS = ("ghdl", "nvc", "fork")


def _bits(values):
    return [struct.pack("<d", float(v)) for v in values]


def _specials():
    sub = math.ldexp(1.0, -1074)
    min_norm = math.ldexp(1.0, -1022)
    max_f = math.ldexp(2.0 - math.ldexp(1.0, -52), 1023)
    return [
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


@pytest.mark.parametrize("dtype", ["i8", "i16", "i32", "f64"])
def test_roundtrip_dtypes(tmp_path, dtype):
    if dtype == "i8":
        values = [-128, -1, 0, 1, 127]
    elif dtype == "i16":
        values = [-32768, -2, 0, 3, 32767]
    elif dtype == "i32":
        values = [-2147483648, -5, 0, 9, 2147483647]
    else:
        values = _specials()
    path = tmp_path / ("v." + dtype)
    write_bv(path, values, dtype)
    got, frames = read_bv(path)
    assert frames is None
    if dtype == "f64":
        assert _bits(got) == _bits(values)
    else:
        assert got == values


def test_frames_roundtrip(tmp_path):
    values = list(range(-5, 55))
    frames = [10, 20, 30]
    path = tmp_path / "frames.bin"
    write_bv(path, values, "i32", frames=frames)
    got, got_frames = read_bv(path)
    assert got == values
    assert got_frames == frames


def test_numpy_and_struct_agree():
    pytest.importorskip("numpy")
    samples = {
        "i8": [-128, 0, 127, -1],
        "i16": [-32768, 32767, -2],
        "i32": [-2147483648, 2147483647, 42, -7],
        "f64": _specials(),
    }
    frames = [2, 2]
    for dtype, values in samples.items():
        a = encode_bv(values, dtype, engine="struct")
        b = encode_bv(values, dtype, engine="numpy")
        assert a == b
        if dtype == "i32":
            af = encode_bv(values[:4], dtype, frames=frames, engine="struct")
            bf = encode_bv(values[:4], dtype, frames=frames, engine="numpy")
            assert af == bf


def test_specials_are_binary64():
    blob = encode_bv(_specials(), "f64", engine="struct")
    payload = blob[12:]
    for i, value in enumerate(_specials()):
        chunk = payload[i * 8:(i + 1) * 8]
        assert chunk == struct.pack("<d", value)
    assert struct.pack("<d", _specials()[0]) == b"\x00" * 7 + b"\x80"


def test_tbv1_unchanged(tmp_path):
    path = tmp_path / "v1.bin"
    write_i32(path, [1, -2, 3])
    assert read_i32(path) == [1, -2, 3]
    assert path.read_bytes()[:4] == b"TBV1"


def test_dump_tbv2(tmp_path, capsys):
    path = tmp_path / "d.bin"
    write_bv(path, [1.0, -0.0], "f64")
    from tbf_vec import _dump
    _dump(str(path))
    text = capsys.readouterr().out
    assert "TBV2 dtype=f64" in text
    assert "count=2" in text


@pytest.mark.parametrize("sim", SIMS)
def test_sim_tbv2_bit_exact(sim):
    if not have(sim):
        pytest.skip(f"{sim} is not available")
    data = str(DATA) + "/"
    # Warm the cached tbf library so the timed run is the bulk round trip.
    warm = run_tbf(["run", "tb_tbf_tbv2", "--sim", sim, "-g", f"g_DATA_DIR={data}"])
    assert warm.returncode == 0, warm.stdout + warm.stderr
    started = time.perf_counter()
    proc = run_tbf(["run", "tb_tbf_tbv2", "--sim", sim, "-g", f"g_DATA_DIR={data}"])
    elapsed = time.perf_counter() - started
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    assert "TBV2 sim_ok" in blob
    work = REPO / "build" / "tbf-run" / sim / "tb_tbf_tbv2"
    golden, gframes = read_bv(DATA / "tbv2_f64.bin")
    got, frames = read_bv(work / "tbv2_f64_out.bin")
    assert gframes is None and frames is None
    assert _bits(got) == _bits(golden)
    gdata, gfr = read_bv(DATA / "tbv2_i32_frames.bin")
    odata, ofr = read_bv(work / "tbv2_i32_frames_out.bin")
    assert odata == gdata
    assert ofr == gfr
    if sim == "nvc":
        # Whole `tbf run` wall time (process start, elab, sim). Windows process
        # and file startup is slower: laptop measured 3.1 s on da30f70.
        bound = 6.0 if os.name == "nt" else 2.0
        assert elapsed < bound, f"nvc f64 round trip took {elapsed:.3f}s (bound {bound}s)"


def test_golden_files_present():
    f64, frames = read_bv(DATA / "tbv2_f64.bin")
    assert frames is None
    assert len(f64) == 40000
    assert _bits(f64[:16]) == _bits(_specials())
    i8, _ = read_bv(DATA / "tbv2_i8.bin")
    assert i8[0] == -128 and i8[1] == 127
    i16, _ = read_bv(DATA / "tbv2_i16.bin")
    assert i16[0] == -32768 and i16[1] == 32767
    data, fr = read_bv(DATA / "tbv2_i32_frames.bin")
    assert fr == [10, 20, 30]
    assert sum(fr) == len(data)
