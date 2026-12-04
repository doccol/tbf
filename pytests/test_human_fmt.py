"""Tests for py/tbf/human_fmt.py visual failure card renderer."""

from __future__ import annotations

from pathlib import Path

from tbf.human_fmt import format_card


def test_format_card_vector_mismatch_with_snippet(tmp_path: Path) -> None:
    tb = tmp_path / "tb_demo.vhd"
    tb.write_text(
        "line 1\n"
        "tbf_axil_expect(clk, m2s, s2m, 16#10#, x\"CAFEBABE\");\n"
        "line 3\n",
        encoding="utf-8",
    )
    summary = {
        "suite": "tb_demo",
        "seed": 1,
        "result": "FAIL",
        "totals": {"checks": 1, "failures": 1},
        "failures": [
            {
                "test": "write_read_word",
                "t_ns": 105,
                "what": "deliberate_mismatch: expected 0xcafebabe, got 0xdeadbeef [bits differing: 28,26,22,20,17,16,10,6,4,0]",
            }
        ],
        "recent_events": [
            {"t_ns": 35, "kind": "test", "msg": "write_read_word"},
            {"t_ns": 105, "kind": "FAIL", "msg": "deliberate_mismatch"},
        ],
    }
    raw_log = (
        "   Procedure ADD_FAIL at /repo/src/tbf_ctrl_pkg.vhd:556\n"
        f"   Process :tb_demo:p_main at {tb}:2\n"
    )
    out = format_card(
        summary,
        raw_log=raw_log,
        sim="nvc",
        wall_ms=78,
        cache="hit",
        wave_file="/tmp/fail.fst",
    )
    assert "FAIL  tb_demo.write_read_word  @ 105 ns" in out
    assert "tbf_ctrl_pkg.vhd" not in out
    assert ">    2 | tbf_axil_expect" in out
    assert "10 bits differ" in out
    assert "0xCAFEBABE  1100_1010_1111_1110_1011_1010_1011_1110" in out
    assert "0xDEADBEEF  1101_1110_1010_1101_1011_1110_1110_1111" in out
    assert "...^_.^.._.^.^_..^^_...._.^.._.^.^_...^" in out
    assert "wave : /tmp/fail.fst" in out


def test_format_card_protocol_timeout_and_pass() -> None:
    mon_out = format_card(
        {
            "suite": "tb_mon",
            "result": "FAIL",
            "totals": {"checks": 1, "failures": 1},
            "failures": [{"test": "axis", "t_ns": 420, "what": "mon axis_m0: tdata changed"}],
        },
        sim="nvc",
    )
    assert "[PROTOCOL VIOLATION]" in mon_out

    to_out = format_card(
        {
            "suite": "tb_wb",
            "result": "FAIL",
            "totals": {"checks": 0, "failures": 1},
            "failures": [{"test": "cfg", "t_ns": 1020, "task": "cfg", "what": "wb ack timeout at addr 0x08"}],
        },
        sim="nvc",
    )
    assert "[TIMEOUT]" in to_out
    assert "task : cfg" in to_out

    pass_out = format_card(
        {
            "suite": "tb_ok",
            "result": "PASS",
            "tests": [{"name": "t1"}],
            "totals": {"checks": 5, "failures": 0},
        },
        sim="nvc",
        wall_ms=42,
        cache="hit",
    )
    assert "PASS  tb_ok  (1 tests, 5 checks, nvc, 42 ms, cache=hit)" == pass_out
