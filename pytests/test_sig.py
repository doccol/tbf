"""Self-checks for the pure-Python signature lockstep model."""

from __future__ import annotations

import math
import zlib

from tbf.sig import (
    CTRL_ARM,
    ID_SIG,
    OFF_CTRL,
    OFF_ID,
    OFF_INFO,
    PERTURB_EN,
    Beat,
    MisrModel,
    beat_bytes,
    beat_time_ns,
    choose_window,
    first_mismatch,
    load_beats,
    localize,
    measure_model,
    parse_beats_log,
    parse_sig_lines,
    total,
    window_sigs,
)


def _xorshift32(x: int) -> int:
    x &= 0xFFFFFFFF
    x ^= (x << 13) & 0xFFFFFFFF
    x ^= x >> 17
    x ^= (x << 5) & 0xFFFFFFFF
    return x & 0xFFFFFFFF


def _values(n: int = 100, seed: int = 1) -> list[int]:
    x = seed & 0xFFFFFFFF
    out: list[int] = []
    for _ in range(n):
        x = _xorshift32(x)
        x2 = _xorshift32(x)
        x3 = _xorshift32(x2)
        out.append(x | (x2 << 32) | ((x3 & 0xFF) << 64))
        x = x3
    return out


def _ref_bytes(values, nbytes: int = 9) -> list[bytes]:
    return [beat_bytes(v, nbytes) for v in values]


def test_window_sigs_hand_example_skip_flush_and_zero():
    beats = [b"\x01\x02", b"\x03\x04", b"\x05"]
    full = b"\x01\x02\x03\x04"
    assert window_sigs(beats, 2) == [zlib.crc32(full) & 0xFFFFFFFF]
    assert window_sigs(beats, 2, skip=2) == []
    assert window_sigs(beats, 2, skip=2, flush=True) == [zlib.crc32(b"\x05") & 0xFFFFFFFF]
    assert window_sigs(beats, 2, skip=1) == [zlib.crc32(b"\x03\x04\x05") & 0xFFFFFFFF]
    as_one = window_sigs(beats, 0, flush=True)
    expect = [
        zlib.crc32(b) & 0xFFFFFFFF
        for b in beats
    ]
    assert as_one == expect
    assert window_sigs(beats, 0) == expect


def test_total_empty_and_two_words():
    assert total([]) == 0
    assert total([1, 2]) == zlib.crc32(bytes([1, 0, 0, 0, 2, 0, 0, 0])) & 0xFFFFFFFF


def test_parse_beats_and_sig_lines(tmp_path):
    text = "\n".join(
        [
            "j=0 t_ns=1000 hex=0a0b",
            "note: no index here",
            "../tb.vhd:10:5:@0ms:(report note): t_ns=2500 hex=ff j=4 extra=foo",
            "j=2 t_ns=3 hex=",
        ]
    )
    beats = parse_beats_log(text)
    assert beats == [
        Beat(0, 1000, bytes.fromhex("0a0b")),
        Beat(4, 2500, bytes.fromhex("ff")),
        Beat(2, 3, b""),
    ]
    path = tmp_path / "beats.log"
    path.write_text(text, encoding="utf-8")
    assert load_beats(path) == beats
    assert beat_time_ns(beats, 4) == 2500
    assert beat_time_ns(beats, 9) is None

    sig_text = (
        "tb.vhd:12:5:@100ns:(report note): "
        "TBF SIG name=wb win=3 sig=DEADBEEF beat0=48 t_ns=1234\n"
        "TBF SIG name=other win=1 sig=00000001 beat0=0 t_ns=9\n"
    )
    lines = parse_sig_lines(sig_text)
    assert len(lines) == 2
    assert lines[0].name == "wb"
    assert lines[0].win == 3
    assert lines[0].sig == 0xDEADBEEF
    assert lines[0].beat0 == 48
    assert lines[0].t_ns == 1234
    only = parse_sig_lines(sig_text, name="wb")
    assert [s.name for s in only] == ["wb"]


def test_misr_matches_window_crc_ring_and_perturb():
    values = _values(100)
    ref = _ref_bytes(values, 9)
    model = MisrModel(n_log2=6, nbytes=9, win=8)
    assert model.read(OFF_ID) == ID_SIG
    meas = measure_model(model, values, 8, 0)
    expect = window_sigs(ref, 8, 0, flush=True)
    assert meas.sigs == expect
    assert meas.total == total(expect)
    assert meas.count == len(expect)
    assert meas.beats == 100
    assert model.read(OFF_CTRL) == 0  # FLUSH write clears ARM

    small = MisrModel(n_log2=2, nbytes=9, win=8)
    meas_r = measure_model(small, values, 8, 0)
    assert meas_r.count == 13
    assert len(meas_r.sigs) == 4
    assert meas_r.sigs == expect[:4]
    assert small.read(OFF_INFO) == 4 | (9 << 16)

    clean = measure_model(MisrModel(n_log2=6, nbytes=9), values, 8, 0)
    pert = MisrModel(n_log2=6, nbytes=9)
    pert.write(0x24, PERTURB_EN | 37)
    dirty = measure_model(pert, values, 8, 0)
    assert len(clean.sigs) == len(dirty.sigs)
    diffs = [i for i, (a, b) in enumerate(zip(clean.sigs, dirty.sigs)) if a != b]
    assert diffs == [37 // 8]


def test_localize_perturb_clean_and_dropped_beat():
    values = _values(100)
    ref = _ref_bytes(values, 9)
    window = 16
    n_ring = 64
    first = choose_window(len(ref), window, n_ring)
    bound = 1 + math.ceil(math.log(window) / math.log(8)) + 1

    def board(beat):
        def measure(w, skip, beat=beat):
            model = MisrModel(n_log2=6, nbytes=9)
            model.perturb = PERTURB_EN | beat
            return measure_model(model, values, w, skip)

        return measure

    for b in (0, 37, 99, 63):
        loc = localize(board(b), ref, window, n_ring)
        assert loc.reason == "localized"
        assert loc.beat == b
        assert loc.window0 == b // first
        assert loc.first_window == first
        assert loc.runs <= bound
        assert loc.as_dict()["reason"] == "localized"

    clean = localize(lambda w, skip: measure_model(MisrModel(nbytes=9), values, w, skip), ref, window, n_ring)
    assert clean.reason == "match"
    assert clean.runs == 1
    assert clean.beat is None

    dropped = [v for i, v in enumerate(values) if i != 50]

    def measure_drop(w, skip):
        return measure_model(MisrModel(nbytes=9), dropped, w, skip)

    loc = localize(measure_drop, ref, window, n_ring)
    assert loc.reason == "localized"
    assert loc.beat == 50
    assert loc.runs <= bound


def test_first_mismatch_edges():
    assert first_mismatch([1, 2], [1, 2]) is None
    assert first_mismatch([], []) is None
    assert first_mismatch([1, 9, 3], [1, 2, 3]) == 1
    assert first_mismatch([1, 2], [1, 2, 3]) == 2
    assert first_mismatch([1, 2, 3], [1, 2]) == 2
    assert first_mismatch([], [1]) == 0
    assert first_mismatch([1], []) == 0


def test_ctrl_clear_before_flush_and_arm_gate():
    model = MisrModel(nbytes=1, win=4, arm=False)
    model.beat(1)
    assert model.beats == 0
    model.write(OFF_CTRL, CTRL_ARM)
    model.beat(0x11)
    model.beat(0x22)
    assert model.in_win == 2
    model.write(OFF_CTRL, 2 | 4)  # CLEAR then FLUSH: nothing closed
    assert model.count == 0
    assert model.in_win == 0
    assert model.total_sigs == []
    assert model.read(OFF_ID) == ID_SIG


def test_bench_golden_constants_are_zlib():
    """tb_tbf_sig embeds zlib values; recompute them from the same xorshift stream."""
    import re
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "examples" / "tb_tbf_sig.vhd").read_text(encoding="utf-8")
    body = src.split("c_GOLD :", 1)[1].split(";", 1)[0]
    gold = [int(h, 16) for h in re.findall(r'x"([0-9A-Fa-f]{8})"', body)]
    beats = _ref_bytes(_values(100, 1))
    sigs = window_sigs(beats, 8, 0, flush=True)
    assert gold == sigs
    m_total = re.search(r'c_GOLD_TOTAL\s*:\s*std_logic_vector\(31 downto 0\)\s*:=\s*x"([0-9A-Fa-f]{8})"', src)
    m_skip = re.search(r'c_GOLD_TOTAL_SKIP5\s*:\s*std_logic_vector\(31 downto 0\)\s*:=\s*x"([0-9A-Fa-f]{8})"', src)
    assert int(m_total.group(1), 16) == total(sigs)
    assert int(m_skip.group(1), 16) == total(window_sigs(beats, 8, 5, flush=True))
