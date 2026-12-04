"""Bench adequacy: VHDL mutation campaigns and signal-fault observability.

The campaign enumerates syntactic mutants (relational flips, inverted
compares, reset removal, and/or swaps, off-by-one constants, case-choice
swaps, and stuck-at assignments), optionally samples them, and scores each
testbench by whether the bench fails. Signal stuck-at / SEU faults are an
optional second phase when the simulator exposes ``TBF_CAP_FAULT``.

Stdlib only. Comments and string literals are never edited.
"""

from __future__ import annotations

import html
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from tbf._common import emit_format, move_aside, repo_root
from tbf.fault import _INFRA_LOGS, _claim_dir, _matches_source, _source_list, _verdict, infra_reason

__all__ = [
    "OPS",
    "VERDICTS",
    "Mutant",
    "Port",
    "Tok",
    "apply_mutant",
    "cmd_campaign",
    "default_runner",
    "entity_name",
    "enumerate_mutants",
    "instrument_observer",
    "parse_ports",
    "parse_signals",
    "prepare_sources",
    "run_campaign",
    "run_one",
    "sample_mutants",
    "summary_lines",
    "tokenize",
    "write_report",
]

OPS = ("rel", "inv", "rst", "andor", "const", "case", "stuck")
VERDICTS = ("KILL", "SURVIVE", "INVALID", "TIMEOUT")

RunFn = Callable[[list[str], dict[str, str], float], tuple[int | None, str]]

_TWO_OPS = ("<=", ">=", "/=", ":=", "=>", "**", "?=")
_BIT_PREFIXES = {"b", "o", "x", "d", "ub", "uo", "ux", "sb", "so", "sx"}
_DECL_KW = {
    "signal", "variable", "constant", "type", "subtype",
    "attribute", "alias", "file", "shared",
}
_TIME_UNITS = {"fs", "ps", "ns", "us", "ms", "sec", "min", "hr"}
_END_KIND = {
    "if", "case", "process", "loop", "generate", "block",
    "component", "record", "units", "protected",
}
_REL_FLIP = {"<": "<=", "<=": "<", ">": ">=", ">=": ">", "=": "/=", "/=": "="}
_MODES = ("inout", "buffer", "out", "in")
_RST_RE = re.compile(r"rst|reset", re.IGNORECASE)
_STMT_PREV = {";", "then", "else", "begin", "loop"}


@dataclass
class Tok:
    """One VHDL token. ``line`` and ``col`` are 1-based."""

    kind: str
    text: str
    start: int
    end: int
    line: int
    col: int


@dataclass
class Mutant:
    """A single syntactic edit set. ``edits`` are ``(start, end, replacement)``."""

    id: str
    op: str
    line: int
    col: int
    orig: str
    repl: str
    desc: str
    edits: list[tuple[int, int, str]]

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "op": self.op,
            "line": self.line,
            "col": self.col,
            "orig": self.orig,
            "repl": self.repl,
            "desc": self.desc,
            "edits": [list(edit) for edit in self.edits],
        }


@dataclass
class Port:
    """Entity port or architecture signal (``mode`` is empty for signals)."""

    name: str
    mode: str
    type_text: str
    width: int | None
    kind: str


# VHDL-2008 reserved words: a quote after one of these opens a character
# literal (``else '0'``), not an attribute tick.
_RESERVED = frozenset(
    """abs access after alias all and architecture array assert assume attribute begin block body
    buffer bus case component configuration constant context cover default disconnect downto else
    elsif end entity exit fairness file for force function generate generic group guarded if impure
    in inertial inout is label library linkage literal loop map mod nand new next nor not null of on
    open or others out package parameter port postponed procedure process property protected pure
    range record register reject release rem report restrict return rol ror select sequence severity
    shared signal sla sll sra srl strong subtype then to transport type unaffected units until use
    variable vmode vprop vunit wait when while with xnor xor""".split()
)


def tokenize(text: str) -> list[Tok]:
    """Lex ``text``. Comments are dropped. Strings and bit-strings are one token.

    A ``'`` that follows an identifier or ``)`` is an attribute tick (``op``),
    not a character literal.
    """
    tokens: list[Tok] = []
    i = 0
    n = len(text)
    line = 1
    col = 1
    last: Tok | None = None

    def emit(kind: str, start: int, end: int, line0: int, col0: int) -> None:
        nonlocal last
        tok = Tok(kind, text[start:end], start, end, line0, col0)
        tokens.append(tok)
        last = tok

    while i < n:
        ch = text[i]
        if ch in " \t\r\n\f\v":
            if ch == "\n":
                line += 1
                col = 1
            else:
                col += 1
            i += 1
            continue
        if text.startswith("--", i):
            j = text.find("\n", i)
            if j < 0:
                break
            i = j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            end = n if j < 0 else j + 2
            while i < end:
                if text[i] == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                i += 1
            continue
        line0, col0, start = line, col, i
        pref = _bit_prefix_len(text, i)
        if pref and text[i + pref] == '"':
            end = _scan_string(text, i + pref)
            emit("str", start, end, line0, col0)
        elif ch == '"':
            end = _scan_string(text, i)
            emit("str", start, end, line0, col0)
        elif ch == "'":
            prev_tick = last is not None and (
                (last.kind == "ident" and last.text.lower() not in _RESERVED) or last.text == ")"
            )
            if not prev_tick and i + 2 < n and text[i + 2] == "'" and text[i + 1] != "'":
                end = i + 3
                emit("char", start, end, line0, col0)
            else:
                end = i + 1
                emit("op", start, end, line0, col0)
        elif ch.isascii() and ch.isalpha():
            end = i + 1
            while end < n and text[end].isascii() and (text[end].isalnum() or text[end] == "_"):
                end += 1
            emit("ident", start, end, line0, col0)
        elif ch.isascii() and ch.isdigit():
            end = i + 1
            while end < n and text[end] in "0123456789_./#":
                end += 1
            emit("num", start, end, line0, col0)
        else:
            two = text[i : i + 2]
            if two in _TWO_OPS:
                end = i + 2
            else:
                end = i + 1
            emit("op", start, end, line0, col0)
        for k in range(start, end):
            if text[k] == "\n":
                line += 1
                col = 1
            else:
                col += 1
        i = end
    return tokens


def _bit_prefix_len(text: str, i: int) -> int:
    """Length of a bit-string base prefix immediately followed by ``"``."""
    for size in (2, 1):
        chunk = text[i : i + size]
        if (
            len(chunk) == size
            and chunk.isalpha()
            and chunk.lower() in _BIT_PREFIXES
            and i + size < len(text)
            and text[i + size] == '"'
        ):
            return size
    return 0


def _scan_string(text: str, i: int) -> int:
    """Index just past a double-quoted string that starts at ``i``."""
    j = i + 1
    n = len(text)
    while j < n:
        if text[j] == '"':
            if j + 1 < n and text[j + 1] == '"':
                j += 2
                continue
            return j + 1
        j += 1
    return n


def apply_mutant(text: str, mutant: Mutant) -> str:
    """Apply ``mutant`` edits from right to left so earlier offsets stay valid."""
    out = text
    for start, end, repl in sorted(mutant.edits, key=lambda item: item[0], reverse=True):
        out = out[:start] + repl + out[end:]
    return out


def enumerate_mutants(text: str, ops: Iterable[str] | None = None) -> list[Mutant]:
    """Every syntactic mutant after the first ``architecture`` keyword.

    Ids are ``{op}{n:03d}`` numbered per operator in source order. ``ops``
    restricts the operator set; the default is :data:`OPS`.
    """
    selected = set(OPS if ops is None else ops)
    unknown = sorted(selected - set(OPS))
    if unknown:
        raise ValueError(f"unknown mutation operator(s): {', '.join(unknown)} (known: {', '.join(OPS)})")
    toks = tokenize(text)
    arch_at = _first_arch(toks)
    if arch_at is None:
        return []
    targets = _stuck_targets(text)
    found: list[Mutant] = []
    _walk_mutants(text, toks, arch_at, selected, targets, found)
    return found


def _first_arch(toks: list[Tok]) -> int | None:
    for i, tok in enumerate(toks):
        if tok.kind == "ident" and tok.text.lower() == "architecture":
            return i
    return None


def _stuck_targets(text: str) -> set[str]:
    names: set[str] = set()
    for port in parse_ports(text):
        if port.mode.lower() in {"out", "buffer", "inout"}:
            names.add(port.name.lower())
    for sig in parse_signals(text):
        names.add(sig.name.lower())
    return names


def _walk_mutants(
    text: str,
    toks: list[Tok],
    arch_at: int,
    selected: set[str],
    targets: set[str],
    found: list[Mutant],
) -> None:
    """One forward scan. Region flags decide which operators may fire."""
    paren = 0
    in_decl = False
    pending_map = False
    map_until: int | None = None
    conds: list[tuple[str, int]] = []
    cases: list[dict] = []
    procs: list[dict] = []
    n = len(toks)

    def low(tok: Tok) -> str:
        return tok.text.lower() if tok.kind == "ident" else tok.text

    def in_map(depth: int, tok: Tok) -> bool:
        if map_until is None:
            return False
        if tok.text == ")" and depth == map_until:
            return True
        return depth >= map_until

    for i in range(arch_at + 1, n):
        tok = toks[i]
        prev = toks[i - 1]
        inside_map = in_map(paren, tok)
        while conds and paren == conds[-1][1] and _cond_closes(low(tok), conds[-1][0]):
            conds.pop()
        in_cond = bool(conds)
        frame = _innermost_case(cases)
        in_choice = bool(frame and frame.get("choice_from") is not None and i >= frame["choice_from"])
        begun = bool(procs and procs[-1]["begun"])
        active = not in_decl and not inside_map

        if active and in_cond and "rel" in selected and tok.text in _REL_FLIP:
            _maybe_rel(toks, i, found)
        if active and in_cond and "inv" in selected and tok.kind == "ident":
            _maybe_inv(text, toks, i, found)
        if active and "rst" in selected and low(tok) in {"if", "elsif"}:
            _maybe_rst(text, toks, i, found)
        if active and "andor" in selected and tok.kind == "ident" and low(tok) in {"and", "or"}:
            _maybe_andor(toks, i, in_cond, found)
        if active and not in_choice and "const" in selected and tok.kind == "num":
            _maybe_const(toks, i, found)
        if (
            active and begun and not in_cond and not in_choice and paren == 0
            and "stuck" in selected and tok.kind == "ident"
        ):
            _maybe_stuck(text, toks, i, prev, targets, found)

        # State updates after mutant matching so closers are outside the region.
        if tok.text == "(":
            paren += 1
            if pending_map:
                map_until = paren
                pending_map = False
        elif tok.text == ")":
            if map_until is not None and paren == map_until:
                map_until = None
            paren = max(0, paren - 1)
        ident = low(tok) if tok.kind == "ident" else ""
        after_end = prev.kind == "ident" and prev.text.lower() == "end"
        if ident == "map" and prev.kind == "ident" and prev.text.lower() in {"port", "generic"}:
            pending_map = True
        if ident in _DECL_KW and not in_decl and not inside_map and paren == 0:
            in_decl = True
        elif in_decl and tok.text == ";" and paren == 0:
            in_decl = False
        if ident in {"if", "elsif"} and not inside_map and not after_end:
            conds.append(("then", paren))
        elif ident == "while" and not inside_map and not after_end:
            conds.append(("loop", paren))
        elif ident == "until" and not inside_map and not after_end:
            conds.append(("semi", paren))
        if ident == "case" and not in_decl and not inside_map and not after_end:
            cases.append({"base": paren, "phase": "head", "arms": [], "choice_from": None})
        if ident == "is" and cases and cases[-1]["phase"] == "head" and paren == cases[-1]["base"]:
            cases[-1]["phase"] = "body"
        if ident == "when" and frame and frame["phase"] == "body" and paren == frame["base"]:
            prev_l = prev.text.lower() if prev.kind == "ident" else prev.text
            if prev_l in {";", "is"}:
                frame["choice_from"] = i + 1
            elif not inside_map:
                conds.append(("when", paren))
        elif ident == "when" and not inside_map:
            conds.append(("when", paren))
        if tok.text == "=>" and frame and frame.get("choice_from") is not None and paren == frame["base"]:
            _close_choice(text, toks, frame, i)
        if ident == "end" and i + 1 < n and toks[i + 1].text.lower() == "case" and cases:
            if "case" in selected:
                _emit_case_swaps(text, cases[-1], found)
            cases.pop()
        if ident == "process" and not in_decl and not inside_map and not after_end:
            procs.append({"base": paren, "begun": False})
        if ident == "begin" and procs and not procs[-1]["begun"] and paren == procs[-1]["base"]:
            procs[-1]["begun"] = True
        if ident == "end" and i + 1 < n and toks[i + 1].text.lower() == "process" and procs:
            procs.pop()
        # Re-read frame after pushes so the next iteration sees new cases.
        del frame


_LOGICAL = {"and", "or", "xor", "nand", "nor", "xnor"}
_STOP_LEFT = {";", "then", "loop", "else", "if", "elsif", "when", "while", "until", "return",
              ":=", "=>", ",", "begin", "is", "generate", "report", "assert", "severity"}
_STOP_RIGHT = {";", "then", "loop", "else", "when", ",", "=>", "generate", "report", "severity"}


def _operand_bounds(toks: list[Tok], i: int, in_cond: bool) -> tuple[int, int, bool]:
    """Left start, right end (token indexes) of the operands around logical op ``i``.

    The third value is True when another logical operator shares the same
    expression level, so a lone flip would mix ``and`` with ``or`` (illegal
    without parentheses, LRM 9.1; GHDL and Questa reject it, stock NVC 1.23
    accepts it).
    """
    mixed = False
    depth = 0
    left = i - 1
    start = i
    while left >= 0:
        tok = toks[left]
        word = tok.text.lower() if tok.kind == "ident" else tok.text
        if tok.text == ")":
            depth += 1
        elif tok.text == "(":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0:
            if word in _STOP_LEFT or (word == "<=" and not in_cond):
                break
            if tok.kind == "ident" and word in _LOGICAL:
                mixed = True
                break
        start = left
        left -= 1
    depth = 0
    right = i + 1
    end = i
    while right < len(toks):
        tok = toks[right]
        word = tok.text.lower() if tok.kind == "ident" else tok.text
        if tok.text == "(":
            depth += 1
        elif tok.text == ")":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0:
            if word in _STOP_RIGHT:
                break
            if tok.kind == "ident" and word in _LOGICAL:
                mixed = True
                break
        end = right
        right += 1
    return start, end, mixed


def _maybe_andor(toks: list[Tok], i: int, in_cond: bool, found: list[Mutant]) -> None:
    """Flip ``and``/``or``. In a chain, parenthesise the two operands so the result stays legal."""
    tok = toks[i]
    word = tok.text.lower()
    repl = "or" if word == "and" else "and"
    start, end, mixed = _operand_bounds(toks, i, in_cond)
    edits = [(tok.start, tok.end, repl)]
    desc = f"{word} -> {repl}"
    if mixed and start < i < end:
        edits = [(toks[start].start, toks[start].start, "("), *edits, (toks[end].end, toks[end].end, ")")]
        desc += " (operands parenthesised: the chain mixes logical operators)"
    _add(found, "andor", tok, tok.text, repl, desc, edits)


def _cond_closes(text_l: str, mode: str) -> bool:
    if mode == "then":
        return text_l == "then"
    if mode == "loop":
        return text_l == "loop"
    if mode == "semi":
        return text_l == ";"
    if mode == "when":
        return text_l in {"else", ";"}
    return False


def _innermost_case(cases: list[dict]) -> dict | None:
    for frame in reversed(cases):
        if frame["phase"] == "body":
            return frame
    return None


def _add(
    found: list[Mutant],
    op: str,
    tok: Tok,
    orig: str,
    repl: str,
    desc: str,
    edits: list[tuple[int, int, str]],
) -> None:
    if orig == repl or not edits:
        return
    n = sum(1 for item in found if item.op == op)
    found.append(Mutant(f"{op}{n:03d}", op, tok.line, tok.col, orig, repl, desc, edits))


def _maybe_rel(toks: list[Tok], i: int, found: list[Mutant]) -> None:
    tok = toks[i]
    if tok.text in {"=", "/="} and i + 1 < len(toks) and toks[i + 1].kind == "char":
        return
    repl = _REL_FLIP[tok.text]
    _add(found, "rel", tok, tok.text, repl, f"relational {tok.text} -> {repl}",
         [(tok.start, tok.end, repl)])


def _maybe_inv(text: str, toks: list[Tok], i: int, found: list[Mutant]) -> None:
    tok = toks[i]
    if _RST_RE.search(tok.text):
        return
    j = _after_optional_parens(toks, i + 1)
    if j + 1 >= len(toks):
        return
    cmp_tok = toks[j]
    char_tok = toks[j + 1]
    if cmp_tok.text not in {"=", "/="} or char_tok.kind != "char":
        return
    if char_tok.text not in {"'0'", "'1'"}:
        return
    repl = "'0'" if char_tok.text == "'1'" else "'1'"
    _add(found, "inv", char_tok, char_tok.text, repl,
         f"invert {tok.text} compare {char_tok.text} -> {repl}",
         [(char_tok.start, char_tok.end, repl)])
    del text


def _maybe_rst(text: str, toks: list[Tok], i: int, found: list[Mutant]) -> None:
    if i + 4 >= len(toks):
        return
    ident, eq, char, then = toks[i + 1 : i + 5]
    if ident.kind != "ident" or not _RST_RE.search(ident.text):
        return
    if eq.text != "=" or char.kind != "char" or char.text not in {"'0'", "'1'"}:
        return
    if then.kind != "ident" or then.text.lower() != "then":
        return
    orig = text[ident.start : char.end]
    _add(found, "rst", ident, orig, "false", f"reset condition {orig} -> false",
         [(ident.start, char.end, "false")])


def _maybe_const(toks: list[Tok], i: int, found: list[Mutant]) -> None:
    tok = toks[i]
    if not re.fullmatch(r"[0-9][0-9_]*", tok.text):
        return
    prev = toks[i - 1].text.lower() if i else ""
    nxt = toks[i + 1].text.lower() if i + 1 < len(toks) else ""
    if prev in {"downto", "to", ","} or nxt in {"downto", "to"} or nxt in _TIME_UNITS:
        return
    value = int(tok.text.replace("_", ""))
    repls = [str(value + 1)] if value == 0 else [str(value + 1), str(value - 1)]
    for repl in repls:
        _add(found, "const", tok, tok.text, repl, f"constant {tok.text} -> {repl}",
             [(tok.start, tok.end, repl)])


def _maybe_stuck(
    text: str,
    toks: list[Tok],
    i: int,
    prev: Tok,
    targets: set[str],
    found: list[Mutant],
) -> None:
    prev_l = prev.text.lower() if prev.kind == "ident" else prev.text
    if prev_l not in _STMT_PREV and not (prev.text == "=>"):
        return
    if toks[i].text.lower() not in targets:
        return
    j = _after_optional_parens(toks, i + 1)
    if j >= len(toks) or toks[j].text != "<=":
        return
    tgt_end = toks[j - 1].end if j > i + 1 else toks[i].end
    # j-1 is the token before <=. When there were no parens, j == i+1 and
    # the token before <= is the name itself.
    if j == i + 1:
        tgt_end = toks[i].end
    tgt = text[toks[i].start : tgt_end]
    semi = _semi_at_depth0(toks, j + 1)
    if semi is None:
        return
    raw_start = toks[j].end
    raw_end = toks[semi].start
    raw = text[raw_start:raw_end]
    core = raw.strip()
    if not core:
        return
    if _compact(core) == _compact(tgt):
        return
    lead = len(raw) - len(raw.lstrip())
    trail = len(raw) - len(raw.rstrip())
    start = raw_start + lead
    end = raw_end - trail
    _add(found, "stuck", toks[i], core, tgt, f"stuck {tgt} <= {core} -> {tgt}",
         [(start, end, tgt)])


def _after_optional_parens(toks: list[Tok], j: int) -> int:
    if j >= len(toks) or toks[j].text != "(":
        return j
    depth = 0
    while j < len(toks):
        if toks[j].text == "(":
            depth += 1
        elif toks[j].text == ")":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return j


def _semi_at_depth0(toks: list[Tok], k: int) -> int | None:
    depth = 0
    while k < len(toks):
        if toks[k].text == "(":
            depth += 1
        elif toks[k].text == ")":
            depth = max(0, depth - 1)
        elif toks[k].text == ";" and depth == 0:
            return k
        k += 1
    return None


def _compact(text: str) -> str:
    return "".join(text.split()).lower()


def _close_choice(text: str, toks: list[Tok], frame: dict, arrow: int) -> None:
    start_i = frame["choice_from"]
    frame["choice_from"] = None
    if start_i is None or start_i >= arrow:
        return
    chunk = toks[start_i:arrow]
    if not chunk:
        return
    is_others = any(tok.kind == "ident" and tok.text.lower() == "others" for tok in chunk)
    body = text[chunk[0].start:chunk[-1].end]
    frame["arms"].append((chunk[0].start, chunk[-1].end, body, is_others, chunk[0].line, chunk[0].col))


def _emit_case_swaps(text: str, frame: dict, found: list[Mutant]) -> None:
    del text
    arms = frame.get("arms") or []
    for left, right in zip(arms, arms[1:]):
        if left[3] or right[3] or left[2] == right[2]:
            continue
        anchor = Tok("str", left[2], left[0], left[1], left[4], left[5])
        _add(
            found, "case", anchor, left[2], right[2],
            f"swap case choice {left[2]} with {right[2]}",
            [(left[0], left[1], right[2]), (right[0], right[1], left[2])],
        )


def sample_mutants(mutants: list[Mutant], budget: int, seed: int) -> list[Mutant]:
    """Stratified sample. ``budget <= 0`` or a full budget keeps source order.

    Otherwise each operator's list is shuffled with ``random.Random(seed)``
    and mutants are taken round-robin in :data:`OPS` order. The chosen list
    is sorted by ``(line, col, id)``.
    """
    if budget <= 0 or budget >= len(mutants):
        return list(mutants)
    buckets: dict[str, list[Mutant]] = {op: [] for op in OPS}
    for mutant in mutants:
        buckets.setdefault(mutant.op, []).append(mutant)
    for op, group in buckets.items():
        random.Random(seed).shuffle(group)
        del op
    picked: list[Mutant] = []
    while len(picked) < budget:
        progressed = False
        for op in list(buckets):
            if op not in OPS and op not in buckets:
                continue
            group = buckets.get(op) or []
            if not group:
                continue
            picked.append(group.pop(0))
            progressed = True
            if len(picked) >= budget:
                break
        if not progressed:
            break
    # OPS order for the round-robin, but extra ops (if any) follow OPS.
    return sorted(picked, key=lambda item: (item.line, item.col, item.id))


def entity_name(text: str) -> str | None:
    """The first entity name, ignoring ``end entity``."""
    toks = tokenize(text)
    for i, tok in enumerate(toks):
        if tok.kind != "ident" or tok.text.lower() != "entity":
            continue
        if i and toks[i - 1].text.lower() == "end":
            continue
        if i + 1 < len(toks) and toks[i + 1].kind == "ident":
            return toks[i + 1].text
    return None


def parse_ports(text: str) -> list[Port]:
    """Ports of the first ``entity ... port (...)`` clause."""
    toks = tokenize(text)
    begin = _port_open(toks)
    if begin is None:
        return []
    close = _match_paren(toks, begin)
    if close is None:
        return []
    return _parse_interface(text, toks, begin + 1, close, want_mode=True)


def parse_signals(text: str) -> list[Port]:
    """Architecture ``signal`` declarations. ``mode`` is empty."""
    toks = tokenize(text)
    arch = _first_arch(toks)
    if arch is None:
        return []
    end = _arch_end_index(toks, arch)
    stop = end if end is not None else len(toks)
    ports: list[Port] = []
    paren = 0
    i = arch + 1
    while i < stop:
        tok = toks[i]
        if tok.text == "(":
            paren += 1
        elif tok.text == ")":
            paren = max(0, paren - 1)
        if (
            paren == 0
            and tok.kind == "ident"
            and tok.text.lower() == "signal"
        ):
            group, i = _one_interface_group(text, toks, i + 1, stop, want_mode=False, base_paren=0)
            ports.extend(group)
            continue
        i += 1
    return ports


def _port_open(toks: list[Tok]) -> int | None:
    """Index of the ``(`` that opens the entity port list."""
    i = 0
    n = len(toks)
    while i < n:
        if toks[i].kind == "ident" and toks[i].text.lower() == "entity":
            if i and toks[i - 1].text.lower() == "end":
                i += 1
                continue
            break
        i += 1
    else:
        return None
    while i < n and not (toks[i].kind == "ident" and toks[i].text.lower() == "is"):
        i += 1
    i += 1
    if (
        i < n
        and toks[i].kind == "ident"
        and toks[i].text.lower() == "generic"
    ):
        j = i + 1
        while j < n and toks[j].text != "(":
            j += 1
        if j >= n:
            return None
        close = _match_paren(toks, j)
        if close is None:
            return None
        i = close + 1
        if i < n and toks[i].text == ";":
            i += 1
    if i < n and toks[i].kind == "ident" and toks[i].text.lower() == "port":
        j = i + 1
        while j < n and toks[j].text != "(":
            j += 1
        return j if j < n else None
    return None


def _match_paren(toks: list[Tok], open_at: int) -> int | None:
    depth = 0
    for i in range(open_at, len(toks)):
        if toks[i].text == "(":
            depth += 1
        elif toks[i].text == ")":
            depth -= 1
            if depth == 0:
                return i
    return None


def _parse_interface(
    text: str,
    toks: list[Tok],
    start: int,
    stop: int,
    *,
    want_mode: bool,
) -> list[Port]:
    ports: list[Port] = []
    i = start
    while i < stop:
        if toks[i].text in {";", ")"}:
            i += 1
            continue
        group, i = _one_interface_group(text, toks, i, stop, want_mode=want_mode, base_paren=0)
        ports.extend(group)
    return ports


def _one_interface_group(
    text: str,
    toks: list[Tok],
    i: int,
    stop: int,
    *,
    want_mode: bool,
    base_paren: int,
) -> tuple[list[Port], int]:
    names: list[Tok] = []
    while i < stop and toks[i].kind == "ident":
        names.append(toks[i])
        if i + 1 < stop and toks[i + 1].text == ",":
            i += 2
            continue
        i += 1
        break
    if i < stop and toks[i].text == ":":
        i += 1
    mode = ""
    if want_mode and i < stop and toks[i].kind == "ident" and toks[i].text.lower() in _MODES:
        mode = toks[i].text.lower()
        i += 1
    type_start = i
    depth = base_paren
    while i < stop:
        if toks[i].text == "(":
            depth += 1
        elif toks[i].text == ")":
            if depth == base_paren:
                break
            depth -= 1
        elif toks[i].text == ";" and depth == base_paren:
            break
        elif toks[i].text == ":=" and depth == base_paren:
            break
        i += 1
    type_toks = toks[type_start:i]
    if type_toks:
        type_text = text[type_toks[0].start : type_toks[-1].end].strip()
    else:
        type_text = ""
    kind, width = _kind_width(type_toks)
    if i < stop and toks[i].text == ":=":
        depth = base_paren
        i += 1
        while i < stop:
            if toks[i].text == "(":
                depth += 1
            elif toks[i].text == ")":
                if depth == base_paren:
                    break
                depth -= 1
            elif toks[i].text == ";" and depth == base_paren:
                break
            i += 1
    if i < stop and toks[i].text == ";":
        i += 1
    ports = [
        Port(name.text, mode, type_text, width, kind)
        for name in names
    ]
    return ports, i


def _kind_width(type_toks: list[Tok]) -> tuple[str, int | None]:
    name = ""
    for tok in type_toks:
        if tok.kind == "ident":
            name = tok.text.lower()
            break
    if name in {"std_logic", "std_ulogic", "bit"}:
        return "bit", 1
    if name in {"integer", "natural", "positive"}:
        return "int", None
    if name == "boolean":
        return "bool", None
    if name in {"std_logic_vector", "std_ulogic_vector", "unsigned", "signed", "bit_vector"}:
        return "vector", _range_width(type_toks)
    return "other", None


def _range_width(type_toks: list[Tok]) -> int | None:
    for i, tok in enumerate(type_toks):
        if tok.text != "(":
            continue
        # ( A downto/to B )
        nums: list[int] = []
        expect_dir = False
        saw_dir = False
        depth = 0
        for inner in type_toks[i:]:
            if inner.text == "(":
                depth += 1
                continue
            if inner.text == ")":
                depth -= 1
                if depth == 0:
                    break
                continue
            if depth != 1:
                continue
            if inner.kind == "num" and re.fullmatch(r"[0-9][0-9_]*", inner.text) and not expect_dir:
                nums.append(int(inner.text.replace("_", "")))
                expect_dir = True
            elif inner.kind == "ident" and inner.text.lower() in {"downto", "to"} and expect_dir:
                saw_dir = True
                expect_dir = False
            elif inner.kind == "num" and saw_dir and not expect_dir and len(nums) == 1:
                if re.fullmatch(r"[0-9][0-9_]*", inner.text):
                    nums.append(int(inner.text.replace("_", "")))
                break
            elif inner.text not in {","} and inner.kind == "ident" and not saw_dir:
                return None
        if len(nums) >= 2:
            return abs(nums[0] - nums[1]) + 1
        return None
    return None


def instrument_observer(text: str) -> str:
    """Insert a passive ``p_tbf_obs`` process before the architecture end.

    Returns ``text`` unchanged when the entity has no observable port
    (out/buffer/inout of kind bit, vector, int, or bool). Raises
    ``ValueError`` when an observer is required but no architecture end
    is found.
    """
    observable = [
        port for port in parse_ports(text)
        if port.mode in {"out", "buffer", "inout"} and port.kind in {"bit", "vector", "int", "bool"}
    ]
    if not observable:
        return text
    toks = tokenize(text)
    arch = _first_arch(toks)
    end_i = _arch_end_index(toks, arch) if arch is not None else None
    if end_i is None:
        raise ValueError("no architecture end found for the adequacy observer")
    block = _observer_block(observable)
    at = toks[end_i].start
    prefix = text[:at]
    if prefix and not prefix.endswith("\n"):
        prefix += "\n"
    return prefix + block + text[at:]


def _arch_end_index(toks: list[Tok], arch_at: int | None) -> int | None:
    if arch_at is None:
        return None
    name = ""
    if arch_at + 1 < len(toks) and toks[arch_at + 1].kind == "ident":
        name = toks[arch_at + 1].text.lower()
    for i in range(arch_at + 1, len(toks)):
        if toks[i].kind != "ident" or toks[i].text.lower() != "end":
            continue
        if i + 1 >= len(toks):
            continue
        nxt = toks[i + 1]
        nxt_l = nxt.text.lower()
        if nxt_l == "architecture":
            return i
        if name and nxt.kind == "ident" and nxt_l == name and nxt_l not in _END_KIND:
            after = toks[i + 2].text if i + 2 < len(toks) else ";"
            if after == ";" or after.lower() == "architecture":
                return i
    return None


def _observer_block(ports: list[Port]) -> str:
    sens = ", ".join(port.name for port in ports)
    lines = [
        "  -- tbf adequacy observer (passive; added by tbf verify fault --campaign)",
        f"  p_tbf_obs : process ({sens})",
        '    file f_obs : std.textio.text open append_mode is "tbf_obs.txt";',
        "    variable v_l : std.textio.line;",
        "  begin",
        "    std.textio.write(v_l, integer'image(now / 1 ps));",
    ]
    for port in ports:
        image = _port_image(port)
        lines.append(f'    std.textio.write(v_l, string\'(" {port.name}=") & {image});')
    lines.append("    std.textio.writeline(f_obs, v_l);")
    lines.append("  end process p_tbf_obs;")
    return "\n".join(lines) + "\n"


def _port_image(port: Port) -> str:
    head = port.type_text.lower().lstrip()
    if port.kind == "bit":
        if head.startswith("bit"):
            return f"bit'image({port.name})"
        return f"std_logic'image({port.name})"
    if port.kind == "vector":
        if head.startswith("unsigned") or head.startswith("signed"):
            return f"to_hstring(std_logic_vector({port.name}))"
        return f"to_hstring({port.name})"
    if port.kind == "int":
        return f"integer'image({port.name})"
    if port.kind == "bool":
        return f"boolean'image({port.name})"
    return f"std_logic'image({port.name})"


def default_runner(cmd: list[str], env: dict[str, str], timeout: float) -> tuple[int | None, str]:
    """Run ``cmd`` under ``repo_root()``. A timeout returns ``(None, output)``."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
            cwd=str(repo_root()),
        )
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired as exc:
        return None, _timeout_text(exc)


def _timeout_text(exc: subprocess.TimeoutExpired) -> str:
    chunks = []
    for part in (exc.stdout, exc.stderr):
        if not part:
            continue
        if isinstance(part, bytes):
            chunks.append(part.decode("utf-8", "replace"))
        else:
            chunks.append(part)
    return "".join(chunks)


_LICENSE_BACKOFF_S: tuple[float, ...] = (10.0, 30.0, 60.0)


def _set_aside_license_logs(workdir: Path) -> None:
    """Move logs from a license-refused attempt aside so the retry is judged alone."""
    for pattern in _INFRA_LOGS:
        for path in sorted(Path(workdir).glob(pattern)):
            if path.is_file() and infra_reason(
                path.read_text(encoding="utf-8", errors="replace"), path / "-"
            ) == "license":
                move_aside(path)


def run_one(
    tb: str,
    sim: str,
    workdir: Path,
    sources: list[str],
    *,
    generics: dict[str, str] | list[str] | None = None,
    extra_env: dict[str, str] | None = None,
    timeout: float = 120.0,
    runner: RunFn | None = None,
    fault_spec: str | None = None,
) -> tuple[str, str]:
    """Run one bench. Returns ``(verdict, obs_text)``."""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "tbf", "run", tb, "--sim", sim, "--workdir", str(workdir)]
    if fault_spec and sim == "fork":
        cmd.extend(["--accel", "on"])
    for item in _generic_items(generics):
        cmd.extend(["-g", item])
    for src in sources:
        cmd.extend(["--src", src])
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"TBF_FAULT_SPEC", "TBF_FAULT_CAMPAIGN"}
    }
    env.update(extra_env or {})
    if fault_spec is not None:
        env["TBF_FAULT_SPEC"] = fault_spec
    fn = runner or default_runner
    rc, text = fn(cmd, env, timeout)
    # A node-locked license refuses a second simulator session. Retry with a
    # back-off; a run that never gets a license stays INVALID.
    for delay in _LICENSE_BACKOFF_S:
        if rc is None or infra_reason(text, workdir) != "license":
            break
        time.sleep(delay)
        _set_aside_license_logs(workdir)
        rc, text = fn(cmd, env, timeout)
    if rc is None:
        verdict = "TIMEOUT"
    else:
        verdict = _verdict(rc, text, workdir)
        if fault_spec is not None and (
            "TBF_FAULT_BIND_ERR" in text or "TBF_FAULT_BIND kind=" not in text
        ):
            verdict = "INVALID"
    obs_path = workdir / "tbf_obs.txt"
    obs = obs_path.read_text(encoding="utf-8") if obs_path.is_file() else ""
    return verdict, obs


def _generic_items(generics: dict[str, str] | list[str] | None) -> list[str]:
    if not generics:
        return []
    if isinstance(generics, dict):
        return [f"{key}={value}" for key, value in generics.items()]
    return [str(item) for item in generics]


def prepare_sources(listed: list[str], dut: Path, dest: Path, text: str) -> list[str]:
    """Copy ``listed`` into a fresh ``dest`` and overwrite the DUT copy with ``text``."""
    dest = _claim_dir(Path(dest))
    dut = Path(dut)
    copied: list[str] = []
    target: Path | None = None
    for item in listed:
        origin = Path(item)
        path = dest / origin.name
        if path.exists():
            move_aside(path)
        shutil.copy2(origin, path)
        copied.append(str(path))
        if _matches_source(origin, dut):
            target = path
    if target is None:
        raise ValueError(f"source {dut} is not in the --src list")
    target.write_text(text, encoding="utf-8")
    return copied


def run_campaign(
    tbs: list[str],
    sims: list[str],
    dut: Path,
    workdir: Path,
    *,
    ops: Iterable[str] | None = None,
    budget: int = 0,
    seed: int = 1,
    generics: dict[str, str] | list[str] | None = None,
    src: list[str] | None = None,
    signals: bool = True,
    seu: int = 0,
    jobs: int = 1,
    timeout: float = 120.0,
    runner: RunFn | None = None,
    cap_sims: set[str] | None = None,
) -> dict:
    """Score ``tbs`` against syntactic mutants and optional signal faults."""
    started = time.perf_counter()
    dut = Path(dut)
    workdir = Path(workdir)
    text = dut.read_text(encoding="utf-8")
    instrumented = instrument_observer(text)
    listed = {tb: _source_list(tb, src) for tb in tbs}
    fn = runner or default_runner
    if cap_sims is None:
        cap_sims = _detect_cap(sims)
    baselines: dict[str, dict] = {}
    base_obs: dict[tuple[str, str], str] = {}
    end_ns: dict[tuple[str, str], float] = {}
    notes: list[str] = []
    for tb in tbs:
        baselines[tb] = {}
        for sim in sims:
            src_dir = workdir / "baseline" / tb / sim / "src"
            run_dir = workdir / "baseline" / tb / sim / "run"
            copied = prepare_sources(listed[tb], dut, src_dir, instrumented)
            verdict, obs = run_one(
                tb, sim, run_dir, copied,
                generics=generics, timeout=timeout, runner=fn,
            )
            ns = _summary_end_ns(run_dir)
            baselines[tb][sim] = {"verdict": verdict, "end_ns": ns}
            base_obs[(tb, sim)] = obs
            end_ns[(tb, sim)] = ns
    all_mutants = enumerate_mutants(text, ops)
    chosen = sample_mutants(all_mutants, budget, seed)
    tasks: list[tuple] = []
    for mutant in chosen:
        mtext = instrument_observer(apply_mutant(text, mutant))
        for tb in tbs:
            for sim in sims:
                if baselines[tb][sim]["verdict"] != "SURVIVE":
                    continue
                tasks.append(("mut", mutant, tb, sim, mtext, None))
    signal_plan = _signal_plan(
        text, tbs, sims, listed, baselines, end_ns, signals, seu, seed, cap_sims, notes,
    )
    for item in signal_plan:
        tasks.append(("sig",) + item)
    results_mut: dict[str, dict] = {m.id: {} for m in chosen}
    results_sig: dict[tuple[str, str], list] = {}
    workers = max(1, int(jobs))
    if "questa" in sims:
        from tbf_cosim.defsim import cap_jobs

        workers = cap_jobs("questa", workers)
    if tasks:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(_exec_task, task, dut, workdir, listed, generics, timeout, fn)
                for task in tasks
            ]
            finished = [fut.result() for fut in futures]
        for kind, payload in finished:
            if kind == "mut":
                mid, tb, sim, verdict, obs = payload
                base = base_obs.get((tb, sim), "")
                klass: str | None
                if verdict == "SURVIVE":
                    if not base:
                        # No observer output (no observable ports, or the
                        # file was not written): do not guess a class.
                        klass = "unknown"
                    else:
                        klass = "unexercised" if obs == base else "unchecked"
                else:
                    klass = None
                results_mut[mid].setdefault(tb, {})[sim] = {"verdict": verdict, "class": klass}
            else:
                tb, sim, entry = payload
                results_sig.setdefault((tb, sim), []).append(entry)
    report = _assemble(
        dut, tbs, sims, ops, budget, seed, all_mutants, chosen, baselines,
        results_mut, results_sig, notes, time.perf_counter() - started,
    )
    return report


def _exec_task(task, dut, workdir, listed, generics, timeout, fn):
    kind = task[0]
    if kind == "mut":
        _, mutant, tb, sim, mtext, _spec = task
        src_dir = workdir / "mutants" / mutant.id / tb / sim / "src"
        run_dir = workdir / "mutants" / mutant.id / tb / sim / "run"
        copied = prepare_sources(listed[tb], dut, src_dir, mtext)
        verdict, obs = run_one(
            tb, sim, run_dir, copied, generics=generics, timeout=timeout, runner=fn,
        )
        return "mut", (mutant.id, tb, sim, verdict, obs)
    _tag, tb, sim, name, kind_name, spec, index, path, clean = task
    leaf = f"{name}_{kind_name}" if index is None else f"{name}_{kind_name}_{index}"
    src_dir = workdir / "signals" / tb / sim / leaf / "src"
    run_dir = workdir / "signals" / tb / sim / leaf / "run"
    copied = prepare_sources(listed[tb], dut, src_dir, clean)
    verdict, _obs = run_one(
        tb, sim, run_dir, copied,
        generics=generics, timeout=timeout, runner=fn, fault_spec=spec,
    )
    entry = {"signal": name, "path": path, "kind": kind_name, "verdict": verdict}
    return "sig", (tb, sim, entry)


def _detect_cap(sims: list[str]) -> set[str]:
    if "fork" not in sims:
        return set()
    try:
        from tbf_cosim.sims import get_sim, probe_tbf_abi

        binary = get_sim("fork").binary
        if probe_tbf_abi(binary):
            return {"fork"}
    except Exception:
        return set()
    return set()


def _summary_end_ns(run_dir: Path) -> float:
    path = Path(run_dir) / "tbf_summary.json"
    if not path.is_file():
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 0
    vals = []
    for item in data.get("tests") or []:
        if isinstance(item, dict) and "t_end_ns" in item:
            try:
                vals.append(float(item["t_end_ns"]))
            except (TypeError, ValueError):
                continue
    return max(vals) if vals else 0


def _signal_plan(
    text, tbs, sims, listed, baselines, end_ns, signals, seu, seed, cap_sims, notes,
):
    """Return tasks ``(tb, sim, name, kind, spec, index, path, clean_text)``."""
    plan = []
    if not signals:
        return plan
    cap = set(cap_sims or ())
    usable = [sim for sim in sims if sim in cap]
    if not usable:
        notes.append("signal faults skipped: no TBF_CAP_FAULT simulator")
        return plan
    ent = entity_name(text) or ""
    clean = instrument_observer(text)
    candidates = [
        item for item in [*parse_ports(text), *parse_signals(text)]
        if item.kind in {"bit", "vector"} and item.width and item.mode != "in"
    ]
    # Input ports are bench stimulus, and simulators collapse them into the
    # bench's actual signal, so a DUT-scoped path does not bind. Only DUT
    # outputs and internal signals belong in the observability map.
    for tb in tbs:
        bench = _bench_text(listed[tb], tb)
        wired = "tbf_fault_load" in bench.lower()
        if not wired:
            notes.append("signal faults skipped: bench does not call tbf_fault_load")
            continue
        label = _inst_label(bench, ent)
        for sim in usable:
            if baselines[tb][sim]["verdict"] != "SURVIVE":
                continue
            ns = end_ns.get((tb, sim), 0) or 0
            for item in candidates:
                path = f"{label}:{item.name}" if label else item.name
                width = int(item.width or 1)
                for kind in ("sa0", "sa1"):
                    spec = json.dumps(
                        {"faults": [
                            {"kind": kind, "signal": path, "bit": bit}
                            for bit in range(width)
                        ]},
                        separators=(",", ":"),
                    )
                    plan.append((tb, sim, item.name, kind, spec, None, path, clean))
                rng = random.Random(f"{seed}:{tb}:{item.name}")
                hi = max(2, int(ns) * 1000)
                for index in range(int(seu)):
                    spec = json.dumps(
                        {
                            "kind": "seu",
                            "signal": path,
                            "bit": rng.randrange(width),
                            "time_ps": rng.randrange(1, hi),
                        },
                        separators=(",", ":"),
                    )
                    plan.append((tb, sim, item.name, "seu", spec, index, path, clean))
    return plan


def _bench_text(listed: list[str], tb: str) -> str:
    for item in listed:
        path = Path(item)
        if path.stem == tb and path.is_file():
            return path.read_text(encoding="utf-8", errors="replace")
    return ""


def _inst_label(bench: str, entity: str) -> str | None:
    if not entity:
        return None
    match = re.search(
        rf"(\w+)\s*:\s*entity\s+work\.{re.escape(entity)}\b",
        bench,
        flags=re.IGNORECASE,
    )
    return match.group(1) if match else None


def _assemble(
    dut, tbs, sims, ops, budget, seed, all_mutants, chosen, baselines,
    results_mut, results_sig, notes, wall,
) -> dict:
    valid_sims = {
        tb: [sim for sim in sims if baselines[tb][sim]["verdict"] == "SURVIVE"]
        for tb in tbs
    }
    mutant_rows = []
    for mutant in chosen:
        res = results_mut.get(mutant.id, {})
        killed_by = []
        for tb in tbs:
            sims_here = valid_sims[tb]
            cells = [res.get(tb, {}).get(sim) for sim in sims_here]
            if sims_here and all(cell and cell["verdict"] in {"KILL", "TIMEOUT"} for cell in cells):
                killed_by.append(tb)
        agree = _mutant_agrees(res)
        row = mutant.as_dict()
        row["results"] = res
        row["agree"] = agree
        row["killed_by"] = killed_by
        mutant_rows.append(row)
    scores: dict = {}
    by_op: dict = {}
    for tb in tbs:
        scores[tb] = {}
        for sim in sims:
            if baselines[tb][sim]["verdict"] != "SURVIVE":
                continue
            scores[tb][sim] = _count_cells(mutant_rows, tb, sim, op=None)
    for op in OPS:
        by_op[op] = {}
        for tb in tbs:
            by_op[op][tb] = {}
            for sim in sims:
                if baselines[tb][sim]["verdict"] != "SURVIVE":
                    continue
                by_op[op][tb][sim] = _count_cells(mutant_rows, tb, sim, op=op)
    combined = {}
    for sim in sims:
        killed = 0
        valid = 0
        for row in mutant_rows:
            cells = [row["results"].get(tb, {}).get(sim) for tb in tbs]
            cells = [cell for cell in cells if cell]
            if not cells:
                continue
            if any(cell["verdict"] != "INVALID" for cell in cells):
                valid += 1
            if any(cell["verdict"] in {"KILL", "TIMEOUT"} for cell in cells):
                killed += 1
        combined[sim] = {
            "killed": killed,
            "valid": valid,
            "score": round(100.0 * killed / valid, 1) if valid else None,
        }
    with_runs = [row for row in mutant_rows if row["results"]]
    disagree = [row["id"] for row in with_runs if not row["agree"]]
    survivors = [_survivor_row(row, tbs, sims, valid_sims) for row in mutant_rows]
    survivors = [row for row in survivors if row is not None]
    signals: dict = {}
    unobserved: dict = {}
    for (tb, sim), entries in results_sig.items():
        signals.setdefault(tb, {})[sim] = entries
        names = []
        by_name: dict[str, list] = {}
        for entry in entries:
            by_name.setdefault(entry["signal"], []).append(entry)
        for name, group in by_name.items():
            if group and all(item["verdict"] == "SURVIVE" for item in group):
                names.append(name)
        unobserved.setdefault(tb, {})[sim] = names
    ops_list = list(OPS if ops is None else ops)
    return {
        "schema": "tbf.adequacy/1",
        "dut": str(dut),
        "tbs": list(tbs),
        "sims": list(sims),
        "ops": ops_list,
        "budget": budget,
        "seed": seed,
        "enumerated": len(all_mutants),
        "sampled": len(chosen),
        "baselines": baselines,
        "mutants": mutant_rows,
        "scores": scores,
        "by_op": by_op,
        "combined": combined,
        "agreement": {"agree": len(with_runs) - len(disagree), "total": len(with_runs), "disagree": disagree},
        "survivors": survivors,
        "signals": signals,
        "unobserved": unobserved,
        "notes": notes,
        "wall_s": wall,
    }


def _mutant_agrees(results: dict) -> bool:
    for _tb, sims_d in results.items():
        vals = {(cell["verdict"], cell["class"]) for cell in sims_d.values()}
        if len(vals) > 1:
            return False
    return True


def _count_cells(rows: list[dict], tb: str, sim: str, op: str | None) -> dict:
    counts = {
        "killed": 0, "survived": 0, "unchecked": 0,
        "unexercised": 0, "invalid": 0, "timeout": 0,
    }
    for row in rows:
        if op is not None and row["op"] != op:
            continue
        cell = row["results"].get(tb, {}).get(sim)
        if not cell:
            continue
        verdict = cell["verdict"]
        klass = cell["class"]
        if verdict in {"KILL", "TIMEOUT"}:
            counts["killed"] += 1
            if verdict == "TIMEOUT":
                counts["timeout"] += 1
        elif verdict == "INVALID":
            counts["invalid"] += 1
        elif verdict == "SURVIVE":
            counts["survived"] += 1
            if klass == "unexercised":
                counts["unexercised"] += 1
            else:
                counts["unchecked"] += 1
    valid = counts["killed"] + counts["survived"]
    counts["valid"] = valid
    counts["score"] = round(100.0 * counts["killed"] / valid, 1) if valid else None
    return counts


def _survivor_row(row: dict, tbs, sims, valid_sims) -> dict | None:
    if row["killed_by"]:
        return None
    res = row["results"]
    for sim in sims:
        survived = False
        for tb in tbs:
            cell = res.get(tb, {}).get(sim)
            if cell and cell["verdict"] == "SURVIVE":
                survived = True
                break
        if not survived:
            return None
    klass = None
    first = sims[0] if sims else None
    tbs_ok = []
    for tb in tbs:
        cell = res.get(tb, {}).get(first) if first else None
        if klass is None and cell and cell["verdict"] == "SURVIVE":
            klass = cell["class"]
        wanted = valid_sims.get(tb) or []
        cells = [res.get(tb, {}).get(sim) for sim in wanted]
        if wanted and all(cell and cell["verdict"] == "SURVIVE" for cell in cells):
            tbs_ok.append(tb)
    return {
        "id": row["id"],
        "op": row["op"],
        "line": row["line"],
        "col": row["col"],
        "orig": row["orig"],
        "repl": row["repl"],
        "desc": row["desc"],
        "class": klass,
        "tbs": tbs_ok,
    }


def write_report(report: dict, workdir: Path) -> tuple[Path, Path]:
    """Write ``campaign.json`` and a self-contained ``campaign.html``."""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    json_path = workdir / "campaign.json"
    html_path = workdir / "campaign.html"
    move_aside(json_path)
    move_aside(html_path)
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    html_path.write_text(_render_html(report), encoding="utf-8")
    return json_path, html_path


def _render_html(report: dict) -> str:
    esc = html.escape
    parts = [
        "<!DOCTYPE html>",
        "<html><head><meta charset=\"utf-8\"><title>tbf adequacy</title></head><body>",
        "<h1>tbf adequacy</h1>",
        f"<p>dut {esc(str(report.get('dut', '')))}</p>",
        f"<p>tbs {esc(', '.join(report.get('tbs') or []))}</p>",
        f"<p>sims {esc(', '.join(report.get('sims') or []))}</p>",
        "<h2>scores</h2>",
        "<table>",
        "<tr><th>tb</th><th>sim</th><th>killed</th><th>valid</th><th>score</th>"
        "<th>survivors</th><th>unchecked</th><th>unexercised</th><th>invalid</th><th>timeout</th></tr>",
    ]
    for tb, sims_d in (report.get("scores") or {}).items():
        for sim, cell in sims_d.items():
            parts.append(
                "<tr>"
                f"<td>{esc(str(tb))}</td><td>{esc(str(sim))}</td>"
                f"<td>{esc(str(cell.get('killed')))}</td>"
                f"<td>{esc(str(cell.get('valid')))}</td>"
                f"<td>{esc(str(cell.get('score')))}</td>"
                f"<td>{esc(str(cell.get('survived')))}</td>"
                f"<td>{esc(str(cell.get('unchecked')))}</td>"
                f"<td>{esc(str(cell.get('unexercised')))}</td>"
                f"<td>{esc(str(cell.get('invalid')))}</td>"
                f"<td>{esc(str(cell.get('timeout')))}</td>"
                "</tr>"
            )
    parts.append("</table>")
    parts.append("<h2>survivors</h2><table>")
    parts.append("<tr><th>file:line</th><th>op</th><th>orig</th><th>repl</th><th>class</th></tr>")
    dut = str(report.get("dut", ""))
    for row in report.get("survivors") or []:
        parts.append(
            "<tr>"
            f"<td>{esc(dut)}:{esc(str(row.get('line')))}</td>"
            f"<td>{esc(str(row.get('op')))}</td>"
            f"<td>{esc(str(row.get('orig')))}</td>"
            f"<td>{esc(str(row.get('repl')))}</td>"
            f"<td>{esc(str(row.get('class')))}</td>"
            "</tr>"
        )
    parts.append("</table>")
    parts.append("<h2>signals</h2><table>")
    parts.append("<tr><th>tb</th><th>sim</th><th>signal</th><th>path</th><th>kind</th><th>verdict</th></tr>")
    for tb, sims_d in (report.get("signals") or {}).items():
        for sim, entries in sims_d.items():
            for entry in entries:
                verdict = str(entry.get("verdict"))
                if verdict == "KILL":
                    style = "background:#8f8"
                elif verdict == "SURVIVE":
                    style = "background:#f88"
                else:
                    style = ""
                parts.append(
                    "<tr>"
                    f"<td>{esc(str(tb))}</td><td>{esc(str(sim))}</td>"
                    f"<td>{esc(str(entry.get('signal')))}</td>"
                    f"<td>{esc(str(entry.get('path')))}</td>"
                    f"<td>{esc(str(entry.get('kind')))}</td>"
                    f"<td style=\"{style}\">{esc(verdict)}</td>"
                    "</tr>"
                )
    parts.append("</table>")
    agree = report.get("agreement") or {}
    parts.append(
        f"<p>agreement {esc(str(agree.get('agree')))}/{esc(str(agree.get('total')))} "
        f"disagree {esc(', '.join(agree.get('disagree') or []))}</p>"
    )
    parts.append("<h2>notes</h2><ul>")
    for note in report.get("notes") or []:
        parts.append(f"<li>{esc(str(note))}</li>")
    parts.append("</ul></body></html>")
    return "\n".join(parts)


def summary_lines(report: dict) -> list[str]:
    """Human lines for ``emit_format``."""
    lines = []
    for tb, sims_d in (report.get("scores") or {}).items():
        for sim, cell in sims_d.items():
            score = cell.get("score")
            pct = "none" if score is None else f"{score:.1f}"
            lines.append(
                f"tbf: adequacy tb={tb} sim={sim} "
                f"score={cell.get('killed')}/{cell.get('valid')} ({pct}%) "
                f"survivors={cell.get('survived')} unchecked={cell.get('unchecked')} "
                f"unexercised={cell.get('unexercised')} invalid={cell.get('invalid')} "
                f"timeout={cell.get('timeout')}"
            )
    agree = report.get("agreement") or {}
    lines.append(f"tbf: adequacy agree={agree.get('agree')}/{agree.get('total')}")
    for tb, sims_d in (report.get("unobserved") or {}).items():
        # Only tb×sim pairs that actually recorded signal results.
        if tb not in (report.get("signals") or {}):
            continue
        for sim, names in sims_d.items():
            if sim not in report["signals"].get(tb, {}):
                continue
            shown = ", ".join(names) if names else "-"
            lines.append(f"tbf: adequacy unobserved tb={tb} sim={sim} signals={shown}")
    return lines


def cmd_campaign(args) -> int:
    """CLI entry: run a campaign, write the report, print the summary."""
    tb = getattr(args, "tb", None)
    extra = list(getattr(args, "with_tb", None) or [])
    tbs = []
    if tb:
        tbs.append(tb)
    for item in extra:
        if item and item not in tbs:
            tbs.append(item)
    sim = getattr(args, "sim", None)
    sims_raw = getattr(args, "sims", None)
    from tbf_cosim.defsim import parse_sims

    sims = parse_sims(sims_raw, sim)
    dut = getattr(args, "dut", None)
    if dut is None:
        from tbf_cosim.sims import tbf_lib_dir

        dut = tbf_lib_dir() / "examples" / "dut" / "fault_toy.vhd"
    dut = Path(dut)
    ops_raw = getattr(args, "ops", None)
    ops = [part.strip() for part in str(ops_raw).split(",") if part.strip()] if ops_raw else None
    bad = sorted(set(ops or ()) - set(OPS))
    if bad:
        print(f"tbf: adequacy unknown --ops {', '.join(bad)} (known: {', '.join(OPS)})", file=sys.stderr)
        return 2
    generics = {}
    for item in list(getattr(args, "generic", None) or []):
        name, value = str(item).split("=", 1)
        generics[name] = value
    src = list(args.src) if getattr(args, "src", None) else None
    workdir = getattr(args, "workdir", None)
    if not workdir:
        workdir = repo_root() / "build" / "tbf-adequacy" / (tb or "campaign")
    report = run_campaign(
        tbs,
        sims,
        dut,
        Path(workdir),
        ops=ops,
        budget=int(getattr(args, "budget", 0) or 0),
        seed=int(getattr(args, "seed", 1) or 1),
        generics=generics,
        src=src,
        signals=not bool(getattr(args, "no_signals", False)),
        seu=int(getattr(args, "seu", 0) or 0),
        jobs=int(getattr(args, "jobs", 1) or 1),
        timeout=float(getattr(args, "timeout", 120) or 120),
    )
    json_path, _html_path = write_report(report, Path(workdir))
    # The report path goes first so --format llm (15 lines) never drops it.
    lines = [f"tbf: adequacy report {json_path}"] + summary_lines(report)
    emit_format(getattr(args, "format", None) or "human", lines, report)
    bases = [
        cell.get("verdict")
        for tb_d in report["baselines"].values()
        for cell in tb_d.values()
    ]
    if not bases or all(item != "SURVIVE" for item in bases) or report["sampled"] == 0:
        return 2
    disagree = (report.get("agreement") or {}).get("disagree") or []
    min_score = getattr(args, "min_score", None)
    below = False
    if min_score is not None:
        limit = float(min_score)
        for sims_d in report["scores"].values():
            for cell in sims_d.values():
                score = cell.get("score")
                if score is None or float(score) < limit:
                    below = True
    if disagree or below:
        return 1
    return 0
