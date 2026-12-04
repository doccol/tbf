"""Syntactic VHDL mutations for the fault fallback.

Comments and string literals are left unchanged. This is independent of
any probe mutator.
"""

from __future__ import annotations

import random
from pathlib import Path

from tbf._common import move_aside as _move_aside

__all__ = ["apply_force_const", "apply_rel_swap", "write_mutant"]


def _skip_noise(text: str, i: int) -> int | None:
    """If ``text[i]`` starts a comment or string, return the index after it."""
    n = len(text)
    if text.startswith("--", i):
        j = text.find("\n", i)
        return n if j < 0 else j
    if i < n and text[i] == '"':
        j = i + 1
        while j < n:
            if text[j] == '"':
                if j + 1 < n and text[j + 1] == '"':
                    j += 2
                    continue
                return j + 1
            j += 1
        return n
    if i + 2 < n and text[i] == "'" and text[i + 2] == "'" and text[i + 1] != "'":
        return i + 3
    return None


def _is_ident_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _match_ident(text: str, i: int, name: str) -> int | None:
    n = len(name)
    if i + n > len(text):
        return None
    if text[i : i + n].lower() != name.lower():
        return None
    if i > 0 and _is_ident_char(text[i - 1]):
        return None
    end = i + n
    if end < len(text) and _is_ident_char(text[end]):
        return None
    return end


def _find_assignment(text: str, signal: str) -> tuple[int, int, str] | None:
    """First ``signal <= ...;`` outside comments and strings.

    Returns ``(start, end, rhs)`` with ``end`` just past the semicolon.
    """
    i = 0
    n = len(text)
    while i < n:
        skipped = _skip_noise(text, i)
        if skipped is not None:
            i = skipped
            continue
        end_name = _match_ident(text, i, signal)
        if end_name is None:
            i += 1
            continue
        j = end_name
        while j < n and text[j] in " \t\r\n":
            j += 1
        if not text.startswith("<=", j):
            i += 1
            continue
        j += 2
        rhs_start = j
        depth = 0
        while j < n:
            skipped = _skip_noise(text, j)
            if skipped is not None:
                j = skipped
                continue
            ch = text[j]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif ch == ";" and depth == 0:
                rhs = text[rhs_start:j].strip()
                return i, j + 1, rhs
            j += 1
        return None
    return None


def _decl_width(text: str, signal: str) -> tuple[str, int | None]:
    """``("bit"|"vector"|"unknown", width)`` from a port or signal declaration."""
    i = 0
    n = len(text)
    while i < n:
        skipped = _skip_noise(text, i)
        if skipped is not None:
            i = skipped
            continue
        end_name = _match_ident(text, i, signal)
        if end_name is None:
            i += 1
            continue
        j = end_name
        while j < n and text[j] in " \t\r\n":
            j += 1
        if j >= n or text[j] != ":":
            i += 1
            continue
        j += 1
        while j < n and text[j] in " \t\r\n":
            j += 1
        for mode in ("inout", "buffer", "out", "in"):
            end_mode = _match_ident(text, j, mode)
            if end_mode is not None:
                j = end_mode
                while j < n and text[j] in " \t\r\n":
                    j += 1
                break
        window = text[j : j + 80].lower()
        if window.startswith("std_logic_vector") or window.startswith("unsigned") or window.startswith("signed"):
            k = text.find("(", j)
            semi = text.find(";", j)
            if k < 0 or (semi >= 0 and k > semi):
                return "vector", 8
            depth = 0
            m = k
            while m < n:
                if text[m] == "(":
                    depth += 1
                elif text[m] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                m += 1
            inside = text[k + 1 : m]
            nums = []
            cur = ""
            for ch in inside:
                if ch.isdigit():
                    cur += ch
                elif cur:
                    nums.append(int(cur))
                    cur = ""
            if cur:
                nums.append(int(cur))
            if len(nums) >= 2:
                return "vector", abs(nums[0] - nums[1]) + 1
            return "vector", 8
        if window.startswith("std_logic") or window.startswith("bit"):
            return "bit", 1
        i += 1
    return "unknown", None


def _rhs_is_char(rhs: str) -> bool:
    return len(rhs) == 3 and rhs[0] == "'" and rhs[2] == "'"


def _rhs_hex_width(rhs: str) -> int | None:
    low = rhs.lower().replace(" ", "")
    if len(low) >= 4 and low[0] == "x" and low[1] == '"' and low.endswith('"'):
        return (len(low) - 3) * 4
    if len(low) >= 3 and low[0] == '"' and low.endswith('"') and len(low) > 3:
        return len(low) - 2
    return None


def _const_literal(value: str, rhs: str, kind: str, width: int | None) -> str:
    raw = value.strip()
    if raw.startswith("'") or raw.lower().startswith('x"') or raw.startswith('"') or raw.startswith("("):
        return raw
    ones = raw in {"1", "'1'", "sa1"}
    bit = _rhs_is_char(rhs) or (kind == "bit" and _rhs_hex_width(rhs) is None and kind != "vector")
    if kind == "vector":
        bit = False
    if _rhs_is_char(rhs) and kind != "vector":
        bit = True
    if bit and kind != "vector" and _rhs_hex_width(rhs) is None and not rhs.lower().startswith("(others"):
        if kind == "unknown" and not _rhs_is_char(rhs):
            bit = False
        else:
            return "'1'" if ones else "'0'"
    hex_w = _rhs_hex_width(rhs)
    if hex_w is None:
        hex_w = width or 8
    if rhs.startswith('"') and not rhs.lower().startswith('x"') and not rhs.lower().startswith("x\""):
        # Binary string of the original width, when the RHS was one.
        n = len(rhs) - 2 if rhs.endswith('"') and len(rhs) >= 2 else hex_w
        return '"' + ("1" if ones else "0") * n + '"'
    nibbles = max(1, (hex_w + 3) // 4)
    digit = "F" if ones else "0"
    return 'x"' + (digit * nibbles) + '"'


def apply_force_const(text: str, signal: str, value: str) -> str:
    """Replace the first assignment to ``signal`` with a constant.

    A vector RHS (or an 8-bit register declaration) becomes ``x"00"`` or
    ``x"FF"``. A ``std_logic`` character RHS becomes ``'0'`` or ``'1'``.
    """
    found = _find_assignment(text, signal)
    if found is None:
        raise ValueError(f"no assignment to {signal}")
    start, end, rhs = found
    kind, width = _decl_width(text, signal)
    literal = _const_literal(value, rhs, kind, width)
    return text[:start] + f"{signal} <= {literal};" + text[end:]


def _find_rel_eq(text: str) -> tuple[int, int] | None:
    """First relational ``=`` that is not ``<=``, ``>=``, ``/=``, ``:=``, or ``=>``."""
    i = 0
    n = len(text)
    while i < n:
        skipped = _skip_noise(text, i)
        if skipped is not None:
            i = skipped
            continue
        if text[i] == "=":
            prev = text[i - 1] if i else ""
            if prev not in "<>=/:":
                return i, i + 1
        i += 1
    return None


def apply_rel_swap(text: str, rng: random.Random | None = None) -> str:
    """Flip the first bare ``=`` into ``/=``. ``rng`` is accepted and unused."""
    del rng
    found = _find_rel_eq(text)
    if found is None:
        raise ValueError("no relational '=' to swap")
    start, end = found
    return text[:start] + "/=" + text[end:]


def write_mutant(src: Path, dest: Path, **kw) -> None:
    """Write a mutated copy of ``src`` to ``dest``. An existing dest is moved aside."""
    src = Path(src)
    dest = Path(dest)
    text = src.read_text(encoding="utf-8")
    if "signal" in kw:
        text = apply_force_const(text, str(kw["signal"]), str(kw.get("value", "0")))
    elif kw.get("rel_swap"):
        text = apply_rel_swap(text, kw.get("rng"))
    if dest.exists():
        _move_aside(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
