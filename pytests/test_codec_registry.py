"""Codec, Slv, and registry tests. No simulator."""

from __future__ import annotations

import math
import random

import pytest

from tbf_cosim.codec import (
    ProtocolError,
    Slv,
    decode_token,
    encode_token,
    format_real,
    format_request,
    format_response,
    parse_request,
    parse_response,
    percent_decode,
    percent_encode,
)
from tbf_cosim.registry import Registry, load_handlers


def test_real_format_matches_vhdl_example():
    assert format_real(1.25) == "1.25000000000000000e+00"
    token = encode_token(1.25)
    assert token == "r:1.25000000000000000e+00"
    assert decode_token(token) == 1.25


def test_real_rejects_non_finite():
    with pytest.raises(ProtocolError):
        encode_token(float("nan"))
    with pytest.raises(ProtocolError):
        encode_token(float("inf"))
    with pytest.raises(ProtocolError):
        encode_token(float("-inf"))


def test_randomized_round_trips():
    rng = random.Random(12345)
    for _ in range(200):
        value = rng.randint(-(10**12), 10**12)
        assert decode_token(encode_token(value)) == value
        real = rng.uniform(-1e6, 1e6)
        got = decode_token(encode_token(real))
        assert math.isfinite(got)
        assert got == pytest.approx(real, rel=0, abs=0)
        # %.17e must survive a second encode of the decoded float
        assert encode_token(got) == encode_token(real)
    edges = [0.0, -0.0, 1e-300, 1e300, math.ldexp(1.0, -1070), 2.2250738585072014e-308]
    for real in edges:
        assert math.isfinite(decode_token(encode_token(real)))


def test_vectors_and_none_and_bool():
    assert encode_token([1, 2, 3]) == "iv:1,2,3"
    assert encode_token([]) == "iv:"
    assert decode_token("iv:") == []
    assert encode_token([1, 2.5]) == "rv:" + ",".join(format_real(x) for x in (1.0, 2.5))
    assert encode_token(None) == "n:"
    assert encode_token(True) == "i:1"
    assert decode_token("rv:") == []


def test_percent_escape():
    raw = "a b%c\n\r" + chr(0x01) + "~"
    enc = percent_encode(raw)
    assert " " not in enc and "\n" not in enc
    assert "%20" in enc and "%25" in enc
    assert percent_decode(enc) == raw
    assert encode_token(raw).startswith("s:")
    assert decode_token(encode_token(raw)) == raw


def test_slv_int_hex_eq():
    value = Slv.from_int(0xA5, 8)
    assert value.bits == "10100101"
    assert value.width == 8
    assert value.hex == "A5"
    assert int(value) == 0xA5
    assert value == 0xA5
    assert value == "10100101"
    assert value == Slv("10100101")
    neg = Slv.from_int(-2, 4)
    assert neg.bits == "1110"
    assert int(neg) == 0b1110
    meta = Slv("01XU")
    with pytest.raises(ValueError):
        int(meta)
    assert meta != 1
    assert encode_token(meta) == "b:01XU"
    assert encode_token(value) == "x:A5/8"
    assert decode_token("x:A5/8") == value
    assert decode_token("b:01XU") == meta
    with pytest.raises(ValueError):
        Slv.from_int(16, 4)


def test_request_and_bad_argument():
    line = format_request(3, "ADD", [1, 2])
    assert parse_request(line + "\r") == (3, "ADD", [1, 2])
    with pytest.raises(ProtocolError, match="bad argument 2"):
        parse_request("4 ADD i:1 zz")
    resp = format_response(4, error="ValueError: deliberate")
    assert parse_response(resp) == (4, "ERR", "ValueError: deliberate")
    assert parse_response(format_response(1, None))[2] is None


def test_registry_decorator_and_numpy_flag(tmp_path):
    reg = Registry()

    @reg.handler()
    def add(a, b):
        return a + b

    @reg.handler("Echo")
    def echo(v):
        return v

    assert "ADD" in reg.ops()
    assert reg.call("add", [2, 3]) == 5
    path = tmp_path / "h.py"
    path.write_text("def register(registry):\n    registry.register('PINGY', lambda: 7)\n")
    load_handlers(str(path), reg)
    assert reg.call("PINGY", []) == 7

    try:
        import numpy as np
    except ImportError:
        pytest.skip("numpy not installed")

    @reg.handler("AS_NP", numpy=True)
    def as_np(values):
        return float(values.sum())

    assert as_np  # registered
    assert reg.call("AS_NP", [[1.0, 2.0, 3.0]]) == 6.0
    assert isinstance(reg._handlers["AS_NP"], type(as_np))
