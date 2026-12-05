"""LRM conformance pack: Python oracle, VHDL benches, multi-sim runner.

Expected values come from this module, never from a simulator.
Run ``python -m tbf.lrm_pack gen|check|run``.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from tbf_cosim.sims import CANDIDATE_SIMS, FORKLINE_MISSING, REFERENCE_SIMS, get_sim, tbf_lib_dir
from tbf_flow.runner import strip_sim_prefix

PACK_BENCHES = (
    "tb_tbf_lrm_shift",
    "tb_tbf_lrm_image",
    "tb_tbf_lrm_textio",
    "tb_tbf_lrm_trap",
)
# Same text as the adapter's skip message (tbf_cosim.sims.FORKLINE_MISSING).
FORKLINE_SKIP = FORKLINE_MISSING
# REVIEW-2 finding ids, plus NEW for pack cases that no REVIEW-2 finding covers.
_REFS = ("C1", "C2", "N1", "N2", "N3", "NEW")
# Cases outside every REVIEW-2 finding: enum 'leftof/'rightof/'high/'low and the
# write(time) unit argument.
_NEW_IDS = frozenset({"att_leftof", "att_rightof", "att_high", "att_low", "wr_time_ns"})
_EVT_RE = re.compile(r"^TBF EVT t_ns=\d+ src=lrm kind=(\S+) val=(\S*)\s*$")
_SHIFT_BITS = "10110011"
_SWAP = {"sll": "srl", "srl": "sll", "sla": "sra", "sra": "sla", "rol": "ror", "ror": "rol"}
_KIND_TYPE = {
    "bv": "bit_vector(7 downto 0)",
    "bvto": "bit_vector(0 to 7)",
    "slv": "std_logic_vector(7 downto 0)",
    "uns": "unsigned(7 downto 0)",
    "sgn": "signed(7 downto 0)",
}


@dataclass(frozen=True)
class Case:
    id: str
    family: str
    ref: str
    vhdl_decl: str
    vhdl_body: str
    expected: str


@dataclass
class RunOut:
    rc: int
    output: str
    timed_out: bool
    stage: str


def _logical_left(bits: str, n: int) -> str:
    if n <= 0:
        return bits
    if n >= len(bits):
        return "0" * len(bits)
    return bits[n:] + ("0" * n)


def _logical_right(bits: str, n: int) -> str:
    if n <= 0:
        return bits
    if n >= len(bits):
        return "0" * len(bits)
    return ("0" * n) + bits[:-n]


def _arith_right(bits: str, n: int) -> str:
    """Arithmetic right. Fill with the leftmost bit. n >= len -> all that bit."""
    if n <= 0:
        return bits
    if n >= len(bits):
        return bits[0] * len(bits)
    return (bits[0] * n) + bits[:-n]


def _bv_sla(bits: str, n: int) -> str:
    """bit_vector sla: drop n leftmost, append copies of the rightmost bit."""
    if n <= 0:
        return bits
    if n >= len(bits):
        return bits[-1] * len(bits)
    return bits[n:] + (bits[-1] * n)


def _bv_sra(bits: str, n: int) -> str:
    """bit_vector sra: drop n rightmost, prepend copies of the leftmost bit."""
    return _arith_right(bits, n)


def _rot_l(bits: str, n: int) -> str:
    n %= len(bits)
    if n == 0:
        return bits
    return bits[n:] + bits[:n]


def _rot_r(bits: str, n: int) -> str:
    n %= len(bits)
    if n == 0:
        return bits
    return bits[-n:] + bits[:-n]


def _predef_shift(op: str, bits: str, n: int) -> str:
    """LRM 9.2.4 predefined shift. Negative count swaps the operator."""
    if n < 0:
        op = _SWAP[op]
        n = -n
    if op == "sll":
        return _logical_left(bits, n)
    if op == "srl":
        return _logical_right(bits, n)
    if op == "sla":
        return _bv_sla(bits, n)
    if op == "sra":
        return _bv_sra(bits, n)
    if op == "rol":
        return _rot_l(bits, n)
    if op == "ror":
        return _rot_r(bits, n)
    raise ValueError(op)


def _num_rotate(op: str, bits: str, n: int) -> str:
    if n < 0:
        op = _SWAP[op]
        n = -n
    if op == "rol":
        return _rot_l(bits, n)
    if op == "ror":
        return _rot_r(bits, n)
    raise ValueError(op)


def _signed_shift(op: str, bits: str, n: int) -> str:
    """numeric_std-2008 signed shift/rotate bodies."""
    if op in ("rol", "ror"):
        return _num_rotate(op, bits, n)
    if op == "sll":
        return _logical_left(bits, n) if n >= 0 else _logical_right(bits, -n)
    if op == "srl":
        return _logical_right(bits, n) if n >= 0 else _logical_left(bits, -n)
    if op == "sla":
        return _logical_left(bits, n) if n >= 0 else _arith_right(bits, -n)
    if op == "sra":
        return _arith_right(bits, n) if n >= 0 else _logical_left(bits, -n)
    raise ValueError(op)


def _unsigned_shift(op: str, bits: str, n: int) -> str:
    """numeric_std unsigned: sll/sla are logical left, srl/sra logical right."""
    if op in ("rol", "ror"):
        return _num_rotate(op, bits, n)
    if op in ("sll", "sla"):
        return _logical_left(bits, n) if n >= 0 else _logical_right(bits, -n)
    if op in ("srl", "sra"):
        return _logical_right(bits, n) if n >= 0 else _logical_left(bits, -n)
    raise ValueError(op)


def shift(op: str, kind: str, bits: str, n: int) -> str:
    """Shift ``bits`` (left-to-right index order) the way VHDL-2008 does."""
    if kind in ("bv", "bvto"):
        return _predef_shift(op, bits, n)
    if kind == "slv":
        if op not in ("sll", "srl", "rol", "ror"):
            raise ValueError(op)
        return _predef_shift(op, bits, n)
    if kind == "uns":
        return _unsigned_shift(op, bits, n)
    if kind == "sgn":
        return _signed_shift(op, bits, n)
    raise ValueError(kind)


def _digit_groups(bits: str, width: int) -> str:
    pad = (-len(bits)) % width
    padded = ("0" * pad) + bits
    out: list[str] = []
    for i in range(0, len(padded), width):
        group = padded[i : i + width]
        if all(ch in "01" for ch in group):
            value = int(group, 2)
            out.append("0123456789ABCDEF"[value] if width == 4 else str(value))
        elif group and all(ch == "Z" for ch in group):
            out.append("Z")
        else:
            out.append("X")
    return "".join(out)


def hstring(bits: str) -> str:
    """to_hstring / hwrite image: pad left to a nibble, then hex or Z or X."""
    return _digit_groups(bits, 4)


def ostring(bits: str) -> str:
    """to_ostring / owrite image: pad left to 3 bits, then octal or Z or X."""
    return _digit_groups(bits, 3)


def justify(s: str, side: str, field: int) -> str:
    """textio justification. A value longer than ``field`` is unchanged."""
    if len(s) >= field:
        return s
    pad = " " * (field - len(s))
    if side == "right":
        return pad + s
    if side == "left":
        return s + pad
    raise ValueError(side)


def _bits_from_hex(text: str) -> str:
    return "".join(f"{int(ch, 16):04b}" for ch in text)


def _chk(idx: int, cid: str, got_expr: str, expected: str) -> str:
    return (
        f"chk({idx}, string'(\"{cid}\"), {got_expr}, "
        f"string'(\"{expected}\"), r_res({idx}));"
    )


def _shift_cases() -> list[Case]:
    cases: list[Case] = []
    plan: list[tuple[str, str, int]] = []
    for kind in ("bv", "bvto", "uns", "sgn"):
        for op in ("sll", "srl", "sla", "sra", "rol", "ror"):
            for n in (3, -2, 9):
                plan.append((kind, op, n))
    for op in ("sll", "srl", "rol", "ror"):
        for n in (3, -2, 9):
            plan.append(("slv", op, n))
    for kind, op, n in plan:
        tag = f"{'p' if n >= 0 else 'm'}{abs(n)}"
        cid = f"sh_{kind}_{op}_{tag}"
        expected = shift(op, kind, _SHIFT_BITS, n)
        typ = _KIND_TYPE[kind]
        decl = f"variable v_a : {typ};\nvariable v_n : integer;\nvariable v_r : {typ};"
        body = "\n".join([
            'v_a := "10110011";',
            f"v_n := {n};",
            f"v_r := v_a {op} v_n;",
            _chk(len(cases), cid, "to_string(v_r)", expected),
        ])
        cases.append(Case(cid, "shift", "C1", decl, body, expected))
    # Signal path: the operator is applied to a signal, read after a delta.
    sigs = (
        ("sh_sig_uns_sll_p3", "uns", "sll", 3, "s_uns"),
        ("sh_sig_bv_ror_p3", "bv", "ror", 3, "s_bv"),
    )
    for cid, kind, op, n, sig in sigs:
        expected = shift(op, kind, _SHIFT_BITS, n)
        typ = _KIND_TYPE[kind]
        decl = f"variable v_a : {typ};\nvariable v_n : integer;"
        body = "\n".join([
            'v_a := "10110011";',
            f"v_n := {n};",
            f"{sig} <= v_a {op} v_n;",
            "wait for 0 ns;",
            _chk(len(cases), cid, f"to_string({sig})", expected),
        ])
        cases.append(Case(cid, "shift", "C1", decl, body, expected))
    return cases


def _image_cases() -> list[Case]:
    rows: list[tuple[str, str, str, str]] = [
        ("img_enum_idle", "variable v : t_st;", "v := Idle;", "t_st'image(v)", "idle"),
        ("img_enum_run", "variable v : t_st;", "v := RUN;", "t_st'image(v)", "run"),
        ("img_enum_done", "variable v : t_st;", "v := done_x;", "t_st'image(v)", "done_x"),
        ("img_char_a", "variable c : character;", "c := 'a';", "character'image(c)", "'a'"),
        ("img_char_upper", "variable c : character;", "c := 'Z';", "character'image(c)", "'Z'"),
        ("img_bool", "variable b : boolean;", "b := true;", "boolean'image(b)", "true"),
        ("img_bit", "variable bt : bit;", "bt := '1';", "bit'image(bt)", "'1'"),
        ("img_sl", "variable sl : std_logic;", "sl := 'X';", "std_logic'image(sl)", "'X'"),
        ("img_sl_dc", "variable u : std_ulogic;", "u := '-';", "std_ulogic'image(u)", "'-'"),
        ("img_int_neg", "variable i : integer;", "i := -42;", "integer'image(i)", "-42"),
        ("img_int_zero", "variable i : integer;", "i := 0;", "integer'image(i)", "0"),
        (
            "val_int",
            "variable s : string(1 to 5);",
            's := " -12 ";',
            "integer'image(integer'value(s))",
            "-12",
        ),
        (
            "val_enum_upper",
            "variable s : string(1 to 3);",
            's := "RUN";',
            "t_st'image(t_st'value(s))",
            "run",
        ),
        (
            "val_enum_space",
            "variable s : string(1 to 8);",
            's := " done_X ";',
            "t_st'image(t_st'value(s))",
            "done_x",
        ),
        (
            "val_bool",
            "variable s : string(1 to 4);",
            's := "TRUE";',
            "boolean'image(boolean'value(s))",
            "true",
        ),
        ("att_succ", "variable v : t_st;", "v := Idle;", "t_st'image(t_st'succ(v))", "run"),
        ("att_pred", "variable v : t_st;", "v := done_x;", "t_st'image(t_st'pred(v))", "run"),
        ("att_pos", "variable v : t_st;", "v := done_x;", "integer'image(t_st'pos(v))", "2"),
        ("att_val", "variable k : integer;", "k := 1;", "t_st'image(t_st'val(k))", "run"),
        ("att_leftof", "variable v : t_st;", "v := RUN;", "t_st'image(t_st'leftof(v))", "idle"),
        ("att_rightof", "variable v : t_st;", "v := RUN;", "t_st'image(t_st'rightof(v))", "done_x"),
        ("att_high", "", "", "t_st'image(t_st'high)", "done_x"),
        ("att_low", "", "", "t_st'image(t_st'low)", "idle"),
        ("att_int_succ", "variable i : integer;", "i := 5;", "integer'image(integer'succ(i))", "6"),
        ("str_int", "variable i : integer;", "i := 42;", "to_string(i)", "42"),
        ("str_bool", "variable b : boolean;", "b := false;", "to_string(b)", "false"),
    ]
    cases: list[Case] = []
    for cid, decl, assign, expr, expected in rows:  # type: ignore[misc]
        idx = len(cases)
        parts = [ln for ln in (assign,) if ln]
        parts.append(_chk(idx, cid, expr, expected))
        ref = "NEW" if cid in _NEW_IDS else "N3"
        cases.append(Case(cid, "image", ref, decl, "\n".join(parts), expected))
    return cases


def _io_case(cid: str, ref: str, decl: str, build: str, expected: str, cases: list[Case]) -> None:
    idx = len(cases)
    body = "\n".join([
        build,
        _chk(idx, cid, "l.all", expected),
        "deallocate(l);",
    ])
    full_decl = "variable l : line;"
    if decl:
        full_decl = full_decl + "\n" + decl
    cases.append(Case(cid, "textio", ref, full_decl, body, expected))


def _textio_cases() -> list[Case]:
    cases: list[Case] = []
    hex_rows = [
        ("hw_8", "std_logic_vector(7 downto 0)", 'x"0F"', hstring(_bits_from_hex("0F"))),
        (
            "hw_72",
            "std_logic_vector(71 downto 0)",
            'x"AB0123456789ABCDEF"',
            hstring(_bits_from_hex("AB0123456789ABCDEF")),
        ),
        ("hw_x", "std_logic_vector(3 downto 0)", '"01X1"', hstring("01X1")),
        ("hw_pad5", "std_logic_vector(4 downto 0)", '"10110"', hstring("10110")),
        ("hw_z", "std_logic_vector(7 downto 0)", '"ZZZZ0001"', hstring("ZZZZ0001")),
        ("hw_u", "std_logic_vector(7 downto 0)", '"UUUU1010"', hstring("UUUU1010")),
        ("hw_case", "std_logic_vector(7 downto 0)", 'x"ab"', hstring(_bits_from_hex("AB"))),
        ("hw_bv", "bit_vector(7 downto 0)", 'x"B3"', hstring(_bits_from_hex("B3"))),
    ]
    for cid, typ, literal, expected in hex_rows:
        _io_case(
            cid, "N1",
            f"variable v : {typ};",
            f"v := {literal};\nhwrite(l, v);",
            expected, cases,
        )
    _io_case(
        "ow_6", "N1",
        "variable v : std_logic_vector(5 downto 0);",
        'v := "101110";\nowrite(l, v);',
        ostring("101110"), cases,
    )
    _io_case(
        "ow_pad", "N1",
        "variable v : std_logic_vector(3 downto 0);",
        'v := "1111";\nowrite(l, v);',
        ostring("1111"), cases,
    )
    _io_case(
        "bw_slv", "N1",
        "variable v : std_logic_vector(3 downto 0);",
        'v := "01X1";\nwrite(l, v);',
        "01X1", cases,
    )
    _io_case(
        "ths", "N1",
        "variable v : std_logic_vector(4 downto 0);",
        'v := "10110";\nwrite(l, to_hstring(v));',
        hstring("10110"), cases,
    )
    _io_case(
        "tos", "N1",
        "variable v : std_logic_vector(5 downto 0);",
        'v := "101110";\nwrite(l, to_ostring(v));',
        ostring("101110"), cases,
    )
    _io_case(
        "tstr", "N1",
        "variable v : std_logic_vector(3 downto 0);",
        'v := "01ZX";\nwrite(l, to_string(v));',
        "01ZX", cases,
    )
    writes = [
        ("wr_int_r5", "variable v_i : integer;", "v_i := 42;", "write(l, v_i, right, 5);", justify("42", "right", 5)),
        ("wr_int_l5", "variable v_i : integer;", "v_i := 42;", "write(l, v_i, left, 5);", justify("42", "left", 5)),
        ("wr_neg_l4", "variable v_i : integer;", "v_i := -7;", "write(l, v_i, left, 4);", justify("-7", "left", 4)),
        ("wr_int_narrow", "variable v_i : integer;", "v_i := 12345;", "write(l, v_i, right, 3);", justify("12345", "right", 3)),
        # No write(l, <boolean>, ...): Questa 2025.2 writes TRUE/FALSE, GHDL and NVC true/false.
        ("wr_str_r4", "", "", 'write(l, string\'("ab"), right, 4);', justify("ab", "right", 4)),
        ("wr_str_l4", "", "", 'write(l, string\'("ab"), left, 4);', justify("ab", "left", 4)),
        ("wr_chr_r3", "variable v_c : character;", "v_c := 'z';", "write(l, v_c, right, 3);", justify("z", "right", 3)),
        (
            "wr_bv_r10",
            "variable v_bv : bit_vector(7 downto 0);",
            'v_bv := "10110011";',
            "write(l, v_bv, right, 10);",
            justify("10110011", "right", 10),
        ),
        (
            "wr_real_d2",
            "variable v_r : real;",
            "v_r := 3.25;",
            "write(l, v_r, right, 8, 2);",
            justify("3.25", "right", 8),
        ),
        (
            "wr_real_d3l",
            "variable v_r : real;",
            "v_r := -0.5;",
            "write(l, v_r, left, 8, 3);",
            justify("-0.500", "left", 8),
        ),
        (
            "wr_time_ns",
            "variable v_t : time;",
            "v_t := 20 ns;",
            "write(l, v_t, right, 0, ns);",
            justify("20 ns", "right", 0),
        ),
        ("wr_sl", "variable v_s : std_logic;", "v_s := '1';", "write(l, v_s);", "1"),
    ]
    for cid, decl, assign, call, expected in writes:
        build = call if not assign else assign + "\n" + call
        _io_case(cid, "NEW" if cid in _NEW_IDS else "N2", decl, build, expected, cases)
    return cases


# Illegal op, the expression printed on LRM AFTER, legal statements, got expr, expected.
# Integer overflow (integer'high + 1) is not in the pack: Questa 2025.2 wraps it
# to integer'low at run time with no diagnostic, so it is not portable across the
# four reference simulators (see docs/reference/CONFORMANCE.md).
_TRAPS: list[dict[str, str]] = [
    {
        "name": "idx_var",
        "decl": "variable av : t_arr := (others => 0);\nvariable i : integer;",
        "illegal": "i := 4;\nav(i) := 1;",
        "after": "integer'image(av(i))",
        "legal": "i := 3;\nav(i) := 1;",
        "got": "integer'image(av(i))",
        "expected": "1",
    },
    {
        "name": "idx_sig",
        "decl": "variable i : integer;",
        "illegal": "i := 4;\ns_arr(i) <= 1;\nwait for 0 ns;",
        "after": "integer'image(s_arr(i))",
        "legal": "i := 3;\ns_arr(i) <= 1;\nwait for 0 ns;",
        "got": "integer'image(s_arr(i))",
        "expected": "1",
    },
    {
        "name": "nat_neg",
        "decl": "variable n : natural := 0;\nvariable k : integer;",
        "illegal": "k := 1;\nn := n - k;",
        "after": "integer'image(n)",
        "legal": "k := 0;\nn := n - k;",
        "got": "integer'image(n)",
        "expected": "0",
    },
    {
        "name": "len_mismatch",
        "decl": "variable a8 : std_logic_vector(7 downto 0);\nvariable w : integer;",
        "illegal": "w := 4;\na8 := (w-1 downto 0 => '1');",
        "after": "to_string(a8)",
        "legal": "w := 8;\na8 := (w-1 downto 0 => '1');",
        "got": "to_string(a8)",
        "expected": "11111111",
    },
    {
        "name": "div_zero",
        "decl": "variable q : integer;\nvariable z : integer;",
        "illegal": "z := 0;\nq := 10 / z;",
        "after": "integer'image(q)",
        "legal": "z := 5;\nq := 10 / z;",
        "got": "integer'image(q)",
        "expected": "2",
    },
    {
        "name": "succ_last",
        "decl": "variable e : t_ab;",
        "illegal": "e := B;\ne := t_ab'succ(e);",
        "after": "t_ab'image(e)",
        "legal": "e := A;\ne := t_ab'succ(e);",
        "got": "t_ab'image(e)",
        "expected": "b",
    },
    {
        "name": "pred_first",
        "decl": "variable e : t_ab;",
        "illegal": "e := A;\ne := t_ab'pred(e);",
        "after": "t_ab'image(e)",
        "legal": "e := B;\ne := t_ab'pred(e);",
        "got": "t_ab'image(e)",
        "expected": "a",
    },
    {
        "name": "val_range",
        "decl": "variable e : t_ab;\nvariable k : integer;",
        "illegal": "k := 2;\ne := t_ab'val(k);",
        "after": "t_ab'image(e)",
        "legal": "k := 1;\ne := t_ab'val(k);",
        "got": "t_ab'image(e)",
        "expected": "b",
    },
    {
        "name": "sub_range",
        "decl": "variable s : t_small;\nvariable m : integer;",
        "illegal": "m := 8;\ns := m;",
        "after": "integer'image(s)",
        "legal": "m := 7;\ns := m;",
        "got": "integer'image(s)",
        "expected": "7",
    },
    {
        "name": "mod_zero",
        "decl": "variable q : integer;\nvariable z : integer;",
        "illegal": "z := 0;\nq := 10 mod z;",
        "after": "integer'image(q)",
        "legal": "z := 3;\nq := 10 mod z;",
        "got": "integer'image(q)",
        "expected": "1",
    },
]


def _trap_cases() -> tuple[list[Case], list[Case]]:
    """Return (illegal case rows, trap_ok rows)."""
    illegal: list[Case] = []
    ok: list[Case] = []
    for spec in _TRAPS:
        illegal.append(Case(
            spec["name"], "trap", "C2", spec["decl"], spec["illegal"], spec["expected"],
        ))
    for spec in _TRAPS:
        cid = f"trap_ok_{spec['name']}"
        idx = len(ok)
        number = idx + 1
        legal_body = "\n".join([
            spec["legal"],
            _chk(idx, cid, spec["got"], spec["expected"]),
        ])
        # g_CASE = <n> runs the illegal op in this same process so a signal
        # written here has a single driver. g_CASE = 0 runs the legal op.
        decl = spec["decl"] + "\nvariable l : line;"
        body = "\n".join([
            f"if g_CASE = {number} then",
            "  wait for 1 ns;",
            f'  write(l, string\'("LRM BEFORE {spec["name"]}"));',
            "  writeline(output, l);",
            _indent(spec["illegal"], 2),
            f'  write(l, string\'("LRM AFTER {spec["name"]} "));',
            f'  write(l, {spec["after"]});',
            "  writeline(output, l);",
            f'  write_fail(string\'("{spec["name"]}"));',
            "  finish(1);",
            "elsif g_CASE /= 0 then",
            f"  r_res({idx}) <= '-';",
            "else",
            f"  wait for {idx + 1} ns;",
            f"  if {idx} >= g_FIRST then",
            _indent(legal_body, 4),
            "  else",
            f"    r_res({idx}) <= '-';",
            "  end if;",
            "end if;",
        ])
        # A legal twin that prints an enum image fails on an 'image bug (N3), not a trap.
        ok_ref = "N3" if "t_ab'image" in spec["got"] else "C2"
        ok.append(Case(cid, "trap", ok_ref, decl, body, spec["expected"]))
    # VM-path twins (g_CASE = 11..20): the same illegal op in a minimal process
    # that uses only `report` (no textio), so simulators with a separate fast
    # path for simple processes are checked on that path too (REVIEW-2 C2).
    for spec in _TRAPS:
        illegal.append(Case(
            f"{spec['name']}_vm", "trap", "C2", spec["decl"].replace("s_arr", "s_arr_vm"),
            spec["illegal"].replace("s_arr", "s_arr_vm"), spec["expected"],
        ))
    return illegal, ok


def _vm_trap_blocks() -> list[str]:
    """One report-only process per VM-path trap twin (g_CASE = 11..20)."""
    blocks: list[str] = []
    base = len(_TRAPS)
    for k, spec in enumerate(_TRAPS):
        name = f"{spec['name']}_vm"
        number = base + k + 1
        decl = [f"    {ln}" for ln in spec["decl"].replace("s_arr", "s_arr_vm").splitlines() if ln]
        after = spec["after"].replace("s_arr", "s_arr_vm")
        body = "\n".join([
            f"    if g_CASE = {number} then",
            "      wait for 1 ns;",
            f'      report "LRM BEFORE {name}";',
            _indent(spec["illegal"].replace("s_arr", "s_arr_vm"), 6),
            f'      report "LRM AFTER {name} " & {after};',
            "      finish(1);",
            "    end if;",
            "    wait;",
        ])
        blocks.append("\n".join([f"  p_vm{k} : process", *decl, "  begin", body, "  end process;"]))
    return blocks


def _indent(text: str, spaces: int) -> str:
    pad = " " * spaces
    return "\n".join(pad + ln if ln else ln for ln in text.splitlines())


SHIFT_CASES = _shift_cases()
IMAGE_CASES = _image_cases()
TEXTIO_CASES = _textio_cases()
TRAP_CASES, TRAP_OK_CASES = _trap_cases()

_BENCH_CASES: dict[str, list[Case]] = {
    "tb_tbf_lrm_shift": SHIFT_CASES,
    "tb_tbf_lrm_image": IMAGE_CASES,
    "tb_tbf_lrm_textio": TEXTIO_CASES,
    "tb_tbf_lrm_trap": TRAP_OK_CASES,
}
_BENCH_PURPOSE = {
    "tb_tbf_lrm_shift": "LRM shift operators for bit_vector, std_logic_vector, unsigned and signed.",
    "tb_tbf_lrm_image": "LRM 'image/'value/attributes and to_string for enum, scalar and string values.",
    "tb_tbf_lrm_textio": "LRM textio hwrite/owrite/to_hstring/to_ostring and justified write.",
    "tb_tbf_lrm_trap": "LRM runtime traps (out of range, overflow, div/mod zero) and their legal twins.",
}
_BENCH_EXTRA_DECL = {
    "tb_tbf_lrm_shift": "\n".join([
        "  signal s_uns : unsigned(7 downto 0);",
        "  signal s_bv : bit_vector(7 downto 0);",
    ]),
    "tb_tbf_lrm_image": "  type t_st is (Idle, RUN, done_x);",
    "tb_tbf_lrm_textio": "",
    "tb_tbf_lrm_trap": "\n".join([
        "  type t_ab is (A, B);",
        "  type t_arr is array (0 to 3) of integer;",
        "  signal s_arr : t_arr := (others => 0);",
        "  signal s_arr_vm : t_arr := (others => 0);",
        "  subtype t_small is integer range 0 to 7;",
    ]),
}


def examples_dir() -> Path:
    return tbf_lib_dir() / "examples"


def _vhdl_write(fragment: str) -> str:
    literal = '"' + fragment.replace('"', '""') + '"'
    return f"write(l, string'({literal}));"


def _summary_procedure() -> str:
    """Architecture procedure: count r_res, print the summary, write JSON, finish."""
    lines = [
        "  procedure write_summary(signal res : in std_logic_vector) is",
        "    file jf : text;",
        "    variable l : line;",
        "    variable pass_n : integer := 0;",
        "    variable fail_n : integer := 0;",
        "    variable norun_n : integer := 0;",
        "    variable skip_n : integer := 0;",
        "    variable first_item : boolean := true;",
        "  begin",
        "    for i in res'range loop",
        "      if res(i) = '1' then",
        "        pass_n := pass_n + 1;",
        "      elsif res(i) = '0' then",
        "        fail_n := fail_n + 1;",
        "      elsif res(i) = 'U' then",
        "        norun_n := norun_n + 1;",
        "      else",
        "        skip_n := skip_n + 1;",
        "      end if;",
        "    end loop;",
        '    write(l, string\'("LRM SUMMARY bench="));',
        "    write(l, c_bench);",
        '    write(l, string\'(" cases="));',
        "    write(l, res'length);",
        '    write(l, string\'(" pass="));',
        "    write(l, pass_n);",
        '    write(l, string\'(" fail="));',
        "    write(l, fail_n);",
        '    write(l, string\'(" norun="));',
        "    write(l, norun_n);",
        '    write(l, string\'(" skipped="));',
        "    write(l, skip_n);",
        "    writeline(output, l);",
        "    for i in res'range loop",
        "      if res(i) = 'U' then",
        '        write(l, string\'("LRM NORUN "));',
        "        write(l, f_id(i));",
        "        writeline(output, l);",
        "      end if;",
        "    end loop;",
        '    file_open(jf, "tbf_summary.json", write_mode);',
        f"    {_vhdl_write('{')}",
        "    writeline(jf, l);",
        f"    {_vhdl_write('  \"suite\": \"')}",
        "    write(l, c_bench);",
        f"    {_vhdl_write('\",')}",
        "    writeline(jf, l);",
        "    if fail_n + norun_n > 0 then",
        f"      {_vhdl_write('  \"status\": \"FAIL\",')}",
        "    else",
        f"      {_vhdl_write('  \"status\": \"PASS\",')}",
        "    end if;",
        "    writeline(jf, l);",
        f"    {_vhdl_write('  \"failures\": [')}",
        "    writeline(jf, l);",
        "    for i in res'range loop",
        "      if res(i) = '0' or res(i) = 'U' then",
        "        if not first_item then",
        f"          {_vhdl_write(',')}",
        "          writeline(jf, l);",
        "        end if;",
        "        first_item := false;",
        f"        {_vhdl_write('    {\"test\": \"')}",
        "        write(l, f_id(i));",
        f"        {_vhdl_write('\"}')}",
        "        writeline(jf, l);",
        "      end if;",
        "    end loop;",
        f"    {_vhdl_write('  ],')}",
        "    writeline(jf, l);",
        f"    {_vhdl_write('  \"totals\": {\"tests\": ')}",
        "    write(l, res'length);",
        f"    {_vhdl_write(', \"checks\": ')}",
        "    write(l, res'length - skip_n);",
        f"    {_vhdl_write(', \"failures\": ')}",
        "    write(l, fail_n + norun_n);",
        f"    {_vhdl_write(', \"passed_tests\": ')}",
        "    write(l, pass_n);",
        f"    {_vhdl_write('},')}",
        "    writeline(jf, l);",
        f"    {_vhdl_write('  \"first_fail_ns\": -1,')}",
        "    writeline(jf, l);",
        f"    {_vhdl_write('  \"recent_events\": []')}",
        "    writeline(jf, l);",
        f"    {_vhdl_write('}')}",
        "    writeline(jf, l);",
        "    file_close(jf);",
        "    if fail_n + norun_n > 0 then",
        "      finish(1);",
        "    else",
        "      finish(0);",
        "    end if;",
        "  end procedure;",
    ]
    return "\n".join(lines)


def _fail_procedure() -> str:
    lines = [
        "  procedure write_fail(name : string) is",
        "    file jf : text;",
        "    variable l : line;",
        "  begin",
        '    file_open(jf, "tbf_summary.json", write_mode);',
        f"    {_vhdl_write('{')}",
        "    writeline(jf, l);",
        f"    {_vhdl_write('  \"suite\": \"')}",
        "    write(l, c_bench);",
        f"    {_vhdl_write('\",')}",
        "    writeline(jf, l);",
        f"    {_vhdl_write('  \"status\": \"FAIL\",')}",
        "    writeline(jf, l);",
        f"    {_vhdl_write('  \"failures\": [{\"test\": \"')}",
        "    write(l, name);",
        f"    {_vhdl_write('\"}],')}",
        "    writeline(jf, l);",
        f"    {_vhdl_write('  \"totals\": {\"tests\": 1, \"checks\": 1, \"failures\": 1, \"passed_tests\": 0},')}",
        "    writeline(jf, l);",
        f"    {_vhdl_write('  \"first_fail_ns\": -1,')}",
        "    writeline(jf, l);",
        f"    {_vhdl_write('  \"recent_events\": []')}",
        "    writeline(jf, l);",
        f"    {_vhdl_write('}')}",
        "    writeline(jf, l);",
        "    file_close(jf);",
        "  end procedure;",
    ]
    return "\n".join(lines)


def _helpers(cases: list[Case], trap: bool) -> str:
    enc = "\n".join([
        "  function enc(s : string) return string is",
        "    variable r : string(s'range);",
        "  begin",
        "    for i in s'range loop",
        "      if s(i) = ' ' then",
        "        r(i) := '~';",
        "      else",
        "        r(i) := s(i);",
        "      end if;",
        "    end loop;",
        "    return r;",
        "  end function;",
    ])
    fid = ["  function f_id(i : natural) return string is", "  begin", "    case i is"]
    for idx, case in enumerate(cases):
        fid.append(f'      when {idx} => return string\'("{case.id}");')
    fid += ["      when others => return string'(\"unknown\");", "    end case;", "  end function;"]
    chk = "\n".join([
        "  procedure chk(",
        "    idx : natural;",
        "    id : string;",
        "    got : string;",
        "    exp : string;",
        "    signal res : out std_logic",
        "  ) is",
        "    variable l : line;",
        "  begin",
        '    write(l, string\'("TBF EVT t_ns="));',
        "    write(l, idx + 1);",
        '    write(l, string\'(" src=lrm kind="));',
        "    write(l, id);",
        '    write(l, string\'(" val="));',
        "    write(l, enc(got));",
        "    writeline(output, l);",
        "    if got = exp then",
        '      write(l, string\'("LRM CASE "));',
        "      write(l, id);",
        '      write(l, string\'(" PASS"));',
        "      writeline(output, l);",
        "      res <= '1';",
        "    else",
        '      write(l, string\'("LRM CASE "));',
        "      write(l, id);",
        '      write(l, string\'(" FAIL got="));',
        "      write(l, enc(got));",
        '      write(l, string\'(" exp="));',
        "      write(l, enc(exp));",
        "      writeline(output, l);",
        '      write(l, string\'("TBF FAIL "));',
        "      write(l, c_bench);",
        '      write(l, string\'("."));',
        "      write(l, id);",
        '      write(l, string\'(" @ "));',
        "      write(l, idx + 1);",
        '      write(l, string\'(" ns  got="));',
        "      write(l, enc(got));",
        '      write(l, string\'(" exp="));',
        "      write(l, enc(exp));",
        "      writeline(output, l);",
        "      res <= '0';",
        "    end if;",
        "  end procedure;",
    ])
    parts = [enc, "\n".join(fid), chk, _summary_procedure()]
    if trap:
        parts.append(_fail_procedure())
    return "\n".join(parts)


def _process_block(idx: int, case: Case, trap: bool) -> str:
    decl_lines = [f"    {ln}" for ln in case.vhdl_decl.splitlines() if ln]
    if trap:
        # Body already contains the g_CASE / g_FIRST skeleton and its own waits.
        body = _indent(case.vhdl_body, 4)
        inner = body + "\n    wait;"
    else:
        body = _indent(case.vhdl_body, 6)
        inner = "\n".join([
            f"    wait for {idx + 1} ns;",
            f"    if {idx} >= g_FIRST then",
            body,
            "    else",
            f"      r_res({idx}) <= '-';",
            "    end if;",
            "    wait;",
        ])
    decl = ("\n".join(decl_lines) + "\n") if decl_lines else ""
    return f"  p_c{idx} : process\n{decl}  begin\n{inner}\n  end process;"


def render_bench(name: str) -> str:
    cases = _BENCH_CASES[name]
    trap = name == "tb_tbf_lrm_trap"
    n = len(cases)
    if trap:
        generic = "\n".join([
            "  generic (",
            "    g_FIRST : natural := 0;",
            "    g_CASE : natural := 0",
            "  );",
        ])
    else:
        generic = "\n".join([
            "  generic (",
            "    g_FIRST : natural := 0",
            "  );",
        ])
    extra = _BENCH_EXTRA_DECL[name]
    extra_block = (extra + "\n") if extra else ""
    header = "\n".join([
        "-- GENERATED by python -m tbf.lrm_pack gen. Do not edit.",
        f"-- {_BENCH_PURPOSE[name]}",
        "library ieee;",
        "use ieee.std_logic_1164.all;",
        "use ieee.numeric_std.all;",
        "use std.textio.all;",
        "use std.env.all;",
        "",
        f"entity {name} is",
        generic,
        f"end entity {name};",
        "",
        f"architecture sim of {name} is",
        f"  constant c_bench : string := \"{name}\";",
        f"  signal r_res : std_logic_vector(0 to {n - 1});",
        extra_block.rstrip("\n"),
        _helpers(cases, trap),
        "begin",
    ])
    blocks = [_process_block(i, case, trap) for i, case in enumerate(cases)]
    if trap:
        blocks.extend(_vm_trap_blocks())
    if trap:
        summary_guard = "\n".join([
            "  p_sum : process",
            "  begin",
            "    if g_CASE /= 0 then",
            "      wait;",
            "    end if;",
            f"    wait for {n + 2} ns;",
            "    write_summary(r_res);",
            "    wait;",
            "  end process;",
        ])
    else:
        summary_guard = "\n".join([
            "  p_sum : process",
            "  begin",
            f"    wait for {n + 2} ns;",
            "    write_summary(r_res);",
            "    wait;",
            "  end process;",
        ])
    text = header + "\n" + "\n".join(blocks) + "\n" + summary_guard + "\nend architecture sim;\n"
    too_long = [i for i, ln in enumerate(text.splitlines(), 1) if len(ln) > 160]
    if too_long:
        raise RuntimeError(f"{name} lines exceed 160 chars: {too_long[:8]}")
    return text


def render_benches() -> dict[str, str]:
    return {name: render_bench(name) for name in PACK_BENCHES}


def write_benches(out: Path | None = None) -> list[Path]:
    root = out if out is not None else examples_dir()
    root.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, text in render_benches().items():
        path = root / f"{name}.vhd"
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


def check_benches() -> list[str]:
    """Return unified diffs for committed benches that differ. Empty means match."""
    diffs: list[str] = []
    fresh = render_benches()
    for name, text in fresh.items():
        path = examples_dir() / f"{name}.vhd"
        if not path.is_file():
            diffs.append(f"{path} is missing\n")
            continue
        have = path.read_text(encoding="utf-8")
        if have != text:
            diffs.append("".join(difflib.unified_diff(
                have.splitlines(keepends=True),
                text.splitlines(keepends=True),
                fromfile=str(path),
                tofile=f"{name}.generated",
            )))
    return diffs


def _resolve_sim(name: str):
    try:
        sim = get_sim(name)
    except KeyError:
        return None
    if not sim.available():
        return None
    return sim


def _skip_message(name: str) -> str:
    if name == "forkline":
        return FORKLINE_SKIP
    return f"{name} not found"


def bench_file(tb: str) -> Path:
    return examples_dir() / f"{tb}.vhd"


def _exec(cmd: list[str], cwd: Path, env: dict[str, str], timeout: float) -> tuple[int, str, bool]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout or "", False
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        return 124, out, True


# A node-locked Questa license allows one session per machine. When another
# session holds it, vsim exits before loading the design; that is not a verdict.
_LICENSE_BUSY_RE = re.compile(
    r"License checkout has been disallowed|only one session is allowed to run|Unable to checkout a license",
    re.IGNORECASE,
)


def license_busy(output: str) -> bool:
    """True when ``output`` shows the simulator could not get its license."""
    return bool(_LICENSE_BUSY_RE.search(output or ""))


def _license_wait_s() -> float:
    """Total seconds to wait for a busy license (``TBF_LICENSE_WAIT_S``, default 1800)."""
    try:
        return max(0.0, float(os.environ.get("TBF_LICENSE_WAIT_S", "1800")))
    except ValueError:
        return 1800.0


def run_bench(
    sim,
    tb: str,
    workdir: Path | str,
    generics: dict | None = None,
    timeout: float = 300,
) -> RunOut:
    """Like :func:`_run_bench_once`, but waits and retries while the license is busy."""
    deadline = time.monotonic() + _license_wait_s()
    delay = 5.0
    while True:
        out = _run_bench_once(sim, tb, workdir, generics, timeout)
        if not license_busy(out.output) or time.monotonic() + delay > deadline:
            return out
        time.sleep(delay)
        delay = min(delay * 2, 60.0)


def _run_bench_once(
    sim,
    tb: str,
    workdir: Path | str,
    generics: dict | None = None,
    timeout: float = 300,
) -> RunOut:
    """Compile and run one bench in a fresh ``workdir``. Compile failure: stage compile."""
    work = Path(workdir)
    work.mkdir(parents=True, exist_ok=True)
    env = sim.env(str(work))
    src = str(bench_file(tb))
    chunks: list[str] = []
    try:
        commands = sim.compile(str(work), [], [src], tb, generics)
    except Exception as exc:  # adapter rejected the compile
        return RunOut(1, str(exc), False, "compile")
    for cmd in commands:
        rc, out, timed = _exec(list(cmd), work, env, timeout)
        chunks.append(out)
        if timed:
            return RunOut(rc, "".join(chunks), True, "compile")
        if rc != 0:
            return RunOut(rc, "".join(chunks), False, "compile")
    try:
        run_cmd = sim.run_cmd(str(work), tb, generics)
    except Exception as exc:
        chunks.append(str(exc))
        return RunOut(1, "".join(chunks), False, "compile")
    rc, out, timed = _exec(list(run_cmd), work, env, timeout)
    chunks.append(out)
    return RunOut(rc, "".join(chunks), timed, "run")


def parse_cases(output: str) -> dict[str, str]:
    """Map case id -> got string. ``~`` in the event value is a space."""
    found: dict[str, str] = {}
    for raw in (output or "").splitlines():
        line = strip_sim_prefix(raw.strip())
        match = _EVT_RE.match(line)
        if not match:
            continue
        found[match.group(1)] = match.group(2).replace("~", " ")
    return found


def _marker_noise(output: str) -> list[str]:
    kept: list[str] = []
    for raw in (output or "").splitlines():
        line = strip_sim_prefix(raw.strip())
        if not line:
            continue
        if line.startswith("LRM") or line.startswith("TBF"):
            continue
        kept.append(line)
    return kept


def _has_marker(output: str, prefix: str) -> bool:
    """True when ``prefix`` is a whole marker on some line.

    Textio markers start the line; report-based markers (VM-path traps) sit
    after a simulator prefix such as ``** Note:`` or ``(report note):``.
    """
    pat = re.compile(r"(?:^|[\s:])" + re.escape(prefix) + r"(?:\s|$)")
    for raw in (output or "").splitlines():
        line = strip_sim_prefix(raw.strip())
        if pat.search(line):
            return True
    return False


# A simulator diagnostic, not a summary counter such as forkline's "errors=0".
_DIAG_RE = re.compile(r"\*\*\s*(?:error|fatal|failure)|\berror(?:\[|:)|:error:|\(assertion (?:error|failure)\)", re.IGNORECASE)


def _blank(case: Case, status: str, note: str = "", got: str = "") -> dict:
    return {
        "family": case.family,
        "ref": case.ref,
        "got": got,
        "exp": case.expected,
        "status": status,
        "note": note,
    }


def run_table(sim, tb: str, workdir: Path | str, extra_generics: dict | None = None) -> dict[str, dict]:
    """Run ``tb`` and, when a case is missing, skip it and continue (cap 60)."""
    cases = _BENCH_CASES[tb]
    work = Path(workdir)
    work.mkdir(parents=True, exist_ok=True)
    status: dict[str, dict] = {}
    g_first = 0
    reruns = 0
    while True:
        generics = {"g_FIRST": g_first}
        if extra_generics:
            generics.update(extra_generics)
        out = run_bench(sim, tb, work / f"g{g_first}", generics=generics)
        parsed = parse_cases(out.output)
        for case in cases:
            if case.id in status or case.id not in parsed:
                continue
            got = parsed[case.id]
            st = "pass" if got == case.expected else "fail"
            status[case.id] = _blank(case, st, got=got)
        missing = [case for case in cases if case.id not in status]
        if not missing:
            break
        # A compile break or a timeout will not be cured by raising g_FIRST.
        give_up = out.stage == "compile" or out.timed_out or reruns >= 60
        note = " | ".join(_marker_noise(out.output)[-3:])
        status[missing[0].id] = _blank(missing[0], "abort", note=note)
        if give_up:
            for case in missing[1:]:
                status[case.id] = _blank(case, "norun", note=note)
            break
        g_first = cases.index(missing[0]) + 1
        reruns += 1
    for case in cases:
        status.setdefault(case.id, _blank(case, "norun"))
    return status


def run_traps(sim, workdir: Path | str) -> tuple[dict[str, dict], dict[str, dict]]:
    """Illegal g_CASE=1..20 (10 textio-path traps, 10 VM-path twins) plus the legal g_CASE=0 table."""
    work = Path(workdir)
    traps: dict[str, dict] = {}
    for number, case in enumerate(TRAP_CASES, 1):
        out = run_bench(
            sim,
            "tb_tbf_lrm_trap",
            work / f"c{number}",
            generics={"g_CASE": number, "g_FIRST": 0},
        )
        before = _has_marker(out.output, f"LRM BEFORE {case.id}")
        after = _has_marker(out.output, f"LRM AFTER {case.id}")
        noisy = _marker_noise(out.output)
        if before and not after:
            st = "trapped"
        elif after and any(_DIAG_RE.search(ln) for ln in noisy):
            st = "continued"
        elif after:
            st = "silent"
        else:
            st = "error"
        traps[case.id] = {"status": st, "rc": out.rc}
    table = run_table(sim, "tb_tbf_lrm_trap", work / "ok", extra_generics={"g_CASE": 0})
    return table, traps


def _ordered_cases() -> list[Case]:
    return list(SHIFT_CASES) + list(IMAGE_CASES) + list(TEXTIO_CASES) + list(TRAP_OK_CASES)


def run_pack(sims: list[str] | tuple[str, ...], workdir: Path | str) -> dict:
    """JSON-able per-sim case and trap results. Missing adapters are skipped."""
    root = Path(workdir)
    root.mkdir(parents=True, exist_ok=True)
    result: dict = {}
    for name in sims:
        sim = _resolve_sim(name)
        if sim is None:
            result[name] = {"available": False, "skip": _skip_message(name)}
            continue
        cases: dict[str, dict] = {}
        for tb in PACK_BENCHES[:3]:
            cases.update(run_table(sim, tb, root / name / tb))
        trap_cases, traps = run_traps(sim, root / name / "tb_tbf_lrm_trap")
        cases.update(trap_cases)
        result[name] = {
            "available": True,
            "binary": getattr(sim, "binary", "") or "",
            "cases": cases,
            "traps": traps,
        }
    return result


def _ref_order_ids() -> list[tuple[str, str]]:
    """(ref, id) in bench order, traps included under C2 after trap_ok rows."""
    rows = [(case.ref, case.id) for case in _ordered_cases()]
    rows.extend(("C2", case.id) for case in TRAP_CASES)
    return rows


def judge(result: dict) -> tuple[bool, list[str]]:
    """Reference sims must pass and agree. Candidate sims are reported only."""
    lines: list[str] = []
    ok = True
    available_refs: list[str] = []
    for name in REFERENCE_SIMS:
        info = result.get(name)
        if not info or not info.get("available"):
            continue
        available_refs.append(name)
        cases = info.get("cases") or {}
        traps = info.get("traps") or {}
        for case in _ordered_cases():
            rec = cases.get(case.id)
            if rec is None or rec.get("status") != "pass":
                ok = False
                got = "" if rec is None else rec.get("got", "")
                st = "missing" if rec is None else rec.get("status")
                lines.append(
                    f"reference {name} {st} {case.id} got={got} exp={case.expected}"
                )
        for case in TRAP_CASES:
            rec = traps.get(case.id) or {}
            if rec.get("status") != "trapped":
                ok = False
                lines.append(
                    f"reference {name} trap {case.id} status={rec.get('status', 'missing')} exp=trapped"
                )
    if len(available_refs) >= 2:
        base = result[available_refs[0]]["cases"]
        for name in available_refs[1:]:
            other = result[name]["cases"]
            for case in _ordered_cases():
                g0 = (base.get(case.id) or {}).get("got")
                g1 = (other.get(case.id) or {}).get("got")
                if g0 != g1:
                    ok = False
                    lines.append(
                        f"reference got mismatch {case.id} {available_refs[0]}={g0} {name}={g1}"
                    )
    for name in CANDIDATE_SIMS:
        info = result.get(name)
        if not info or not info.get("available"):
            continue
        cases = info.get("cases") or {}
        traps = info.get("traps") or {}
        reds: dict[str, list[str]] = {ref: [] for ref in _REFS}
        for case in _ordered_cases():
            rec = cases.get(case.id)
            if rec is None or rec.get("status") != "pass":
                got = "" if rec is None else rec.get("got", "")
                exp = case.expected if rec is None else rec.get("exp", case.expected)
                reds[case.ref].append(
                    f"candidate {name} RED {case.ref} {case.id} got={got} exp={exp}"
                )
        for case in TRAP_CASES:
            rec = traps.get(case.id) or {}
            if rec.get("status") != "trapped":
                reds["C2"].append(
                    f"candidate {name} RED C2 {case.id} got={rec.get('status', 'missing')} exp=trapped"
                )
        for ref in _REFS:
            lines.extend(reds[ref])
        if available_refs:
            ref_cases = result[available_refs[0]]["cases"]
            ref_traps = result[available_refs[0]].get("traps") or {}
            first = None
            for case in _ordered_cases():
                cg = (cases.get(case.id) or {}).get("got")
                rg = (ref_cases.get(case.id) or {}).get("got")
                cs = (cases.get(case.id) or {}).get("status")
                rs = (ref_cases.get(case.id) or {}).get("status")
                if cg != rg or cs != rs:
                    first = case.id
                    break
            if first is None:
                for case in TRAP_CASES:
                    cs = (traps.get(case.id) or {}).get("status")
                    rs = (ref_traps.get(case.id) or {}).get("status")
                    if cs != rs:
                        first = case.id
                        break
            if first is not None:
                lines.append(f"first divergence: {first}")
    return ok, lines


def _default_sims() -> list[str]:
    chosen = [name for name in REFERENCE_SIMS if _resolve_sim(name) is not None]
    if _resolve_sim("forkline") is not None:
        chosen.append("forkline")
    return chosen


def _sims_from_arg(raw: str | None) -> list[str]:
    """No ``--sims``: the single resolved default. ``all``: every simulator found."""
    from tbf_cosim.defsim import resolve_sim

    if not raw:
        return [resolve_sim(None)]
    out: list[str] = []
    for item in (s.strip() for s in raw.split(",")):
        for name in (_default_sims() if item.lower() == "all" else [item]):
            if item and name not in out:
                out.append(name)
    return out


def _print_table(sims: list[str], result: dict) -> None:
    total_known = len(_ordered_cases())
    for name in sims:
        info = result.get(name) or {}
        if not info.get("available"):
            print(f"{name} unavailable")
            continue
        cases = info.get("cases") or {}
        traps = info.get("traps") or {}
        passed = sum(1 for rec in cases.values() if rec.get("status") == "pass")
        total = len(cases) if cases else total_known
        trapped = sum(1 for rec in traps.values() if rec.get("status") == "trapped")
        print(f"{name} {passed}/{total} traps {trapped}/{len(TRAP_CASES)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tbf.lrm_pack")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_gen = sub.add_parser("gen", help="write the four LRM benches")
    p_gen.add_argument("--out", type=Path, default=None)
    sub.add_parser("check", help="exit 1 when committed benches differ")
    p_run = sub.add_parser("run", help="run the pack and judge it")
    p_run.add_argument("--sims", default=None, help="comma-separated simulator names, or `all` (default: the one resolved simulator)")
    p_run.add_argument("--workdir", type=Path, default=None)
    p_run.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.cmd == "gen":
        paths = write_benches(args.out)
        for path in paths:
            print(path)
        return 0
    if args.cmd == "check":
        diffs = check_benches()
        if diffs:
            sys.stderr.write("\n".join(diffs))
            return 1
        print("ok")
        return 0
    sims = _sims_from_arg(args.sims)
    if args.workdir is not None:
        work = args.workdir
    else:
        work = Path(tempfile.mkdtemp(prefix="lrm_pack_"))
    result = run_pack(sims, work)
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    ok, lines = judge(result)
    for line in lines:
        print(line)
    _print_table(sims, result)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
