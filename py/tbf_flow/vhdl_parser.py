"""Pure-Python parsers for VHDL packages and CSV/TSV/YAML signal lists.

Extracts constants, enums, records, and inferred register/bitfield maps from
existing RTL/TB VHDL packages without external dependencies, and normalizes
board/block signal spreadsheets or YAML signal catalogs for ``tbf_flow.signals``.
"""

from __future__ import annotations

import ast
import csv
import io
import operator
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tbf.configs.yaml_subset import load_yaml

__all__ = [
    "VhdlPackageInfo",
    "parse_vhdl_package",
    "parse_loc",
    "parse_signal_list",
]

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Div: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_,
    ast.BitXor: operator.xor,
    ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
}
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Invert: operator.invert,
}
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_REG_SKIP_SUFFIXES = ("_LO", "_HI", "_BIT", "_MASK", "_SHIFT", "_WIDTH", "_RESET")


@dataclass
class VhdlPackageInfo:
    """Extracted metadata from a VHDL package declaration."""

    name: str
    constants: dict[str, int] = field(default_factory=dict)
    raw_constants: dict[str, str] = field(default_factory=dict)
    constant_types: dict[str, str] = field(default_factory=dict)
    enums: dict[str, dict[int, str]] = field(default_factory=dict)
    enum_values: dict[str, dict[str, int]] = field(default_factory=dict)
    records: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    inferred_regs: dict[str, dict[str, Any]] = field(default_factory=dict)

    def lookup_const(self, name: str) -> int | None:
        key = name.strip()
        if key in self.constants:
            return self.constants[key]
        low = key.lower()
        for k, v in self.constants.items():
            if k.lower() == low:
                return v
        return None

    def lookup_enum(self, name: str) -> dict[int, str] | None:
        key = name.strip()
        if key in self.enums:
            return self.enums[key]
        low = key.lower()
        for k, v in self.enums.items():
            if k.lower() == low:
                return v
        return None


def _as_text(path_or_text: str | Path) -> str:
    if isinstance(path_or_text, Path):
        return path_or_text.read_text(encoding="utf-8")
    if "\n" not in path_or_text and "\r" not in path_or_text:
        p = Path(path_or_text)
        if p.is_file():
            return p.read_text(encoding="utf-8")
    return path_or_text


def _strip_vhdl_comments(text: str) -> str:
    """Remove ``--`` comments without corrupting double-quoted VHDL strings."""
    out_lines: list[str] = []
    for line in text.splitlines():
        in_str = False
        i = 0
        n = len(line)
        cut = n
        while i < n:
            ch = line[i]
            if ch == '"':
                if in_str and i + 1 < n and line[i + 1] == '"':
                    i += 2
                    continue
                in_str = not in_str
            elif not in_str and ch == "-" and i + 1 < n and line[i + 1] == "-":
                cut = i
                break
            i += 1
        out_lines.append(line[:cut])
    return "\n".join(out_lines)


def _find_package_span(clean: str) -> tuple[str, str]:
    """Return ``(pkg_name, declarative_body)`` for the first package declaration."""
    m = re.search(
        r"(?is)\bpackage\s+(?!body\b)([A-Za-z_][A-Za-z0-9_]*)\s+is\b",
        clean,
    )
    if not m:
        return "", clean
    pkg_name = m.group(1)
    start = m.end()
    body_text = clean[start:]

    # Track record..end record nesting so 'end record;' doesn't terminate package.
    tok_re = re.compile(
        r'(?is)"(?:[^"]|"")*"|\bpackage\s+body\b|\brecord\b|\bend\s+(?:package|record)?\s*(?:[A-Za-z_][A-Za-z0-9_]*)?\s*;'
    )
    depth = 0
    end_pos = len(body_text)
    for tm in tok_re.finditer(body_text):
        tok = tm.group(0)
        if tok.startswith('"'):
            continue
        low = re.sub(r"\s+", " ", tok.strip().lower())
        if low == "record":
            depth += 1
        elif low.startswith("end record"):
            if depth > 0:
                depth -= 1
        elif low == "package body":
            if depth == 0:
                end_pos = tm.start()
                break
        elif low.startswith("end"):
            if depth == 0:
                end_pos = tm.start()
                break
    return pkg_name, body_text[:end_pos]


def _parse_vhdl_literal_token(tok: str) -> int | None:
    s = tok.strip()
    if not s:
        return None
    # Single bit char literal: '0', '1'
    if len(s) == 3 and s[0] == "'" and s[2] == "'":
        if s[1] in ("0", "L"):
            return 0
        if s[1] in ("1", "H"):
            return 1
        return None
    # Based literal: 16#DEAD_BEEF#, 2#1010_0101#, 8#77#
    bm = re.fullmatch(r"(\d+)#([0-9A-Za-z_]+)#", s)
    if bm:
        base = int(bm.group(1))
        digits = bm.group(2).replace("_", "")
        try:
            return int(digits, base)
        except ValueError:
            return None
    # Bit-string literal: x"DEAD_BEEF", b"1010_0001", o"77", "1010"
    sm = re.fullmatch(r'([xXbBoOdD]?)"([0-9A-Za-z_]+)"', s)
    if sm:
        prefix = (sm.group(1) or "b").lower()
        digits = sm.group(2).replace("_", "")
        base_map = {"x": 16, "b": 2, "o": 8, "d": 10}
        base = base_map.get(prefix)
        if base is not None:
            try:
                return int(digits, base)
            except ValueError:
                return None
    # Decimal integer with optional underscores
    if re.fullmatch(r"\d[\d_]*", s):
        return int(s.replace("_", ""), 10)
    return None


def _vhdl_expr_to_py(expr: str) -> str:
    """Convert a constant VHDL arithmetic expression to a safe Python AST string."""
    s = expr.strip()

    # Unwrap to_unsigned(val, width) / to_signed(val, width) / unsigned(val) / std_logic_vector(val)
    # Iteratively handle nested calls without breaking inner parentheses.
    def _replace_conv(text: str) -> str:
        changed = True
        while changed:
            changed = False
            cm = re.search(
                r"(?i)\b(?:to_unsigned|to_signed|unsigned|signed|std_logic_vector|integer)\s*\(",
                text,
            )
            if not cm:
                break
            open_idx = cm.end() - 1
            depth = 0
            comma_idx = -1
            close_idx = -1
            in_str = False
            i = open_idx
            while i < len(text):
                ch = text[i]
                if ch == '"':
                    in_str = not in_str
                elif not in_str:
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                        if depth == 0:
                            close_idx = i
                            break
                    elif ch == "," and depth == 1 and comma_idx < 0:
                        comma_idx = i
                i += 1
            if close_idx < 0:
                break
            inner = text[open_idx + 1 : comma_idx if comma_idx >= 0 else close_idx].strip()
            text = text[: cm.start()] + f"({inner})" + text[close_idx + 1 :]
            changed = True
        return text

    s = _replace_conv(s)

    # Replace VHDL literals (bitstrings, based literals, char bits, underscored ints)
    lit_re = re.compile(
        r"""'[01LH]'|\d+#[0-9A-Za-z_]+#|[xXbBoOdD]?"[0-9A-Za-z_]+"|\b[A-Za-z_][A-Za-z0-9_]*\b|\b\d[\d_]*\b"""
    )

    def _repl(match: re.Match[str]) -> str:
        tok = match.group(0)
        lit = _parse_vhdl_literal_token(tok)
        if lit is not None:
            return str(lit)
        low = tok.lower()
        if low == "mod":
            return "%"
        if low == "rem":
            return "%"
        if low == "and":
            return "&"
        if low == "or":
            return "|"
        if low == "xor":
            return "^"
        if low == "not":
            return "~"
        return tok

    s = lit_re.sub(_repl, s)
    return s


def _eval_ast(node: ast.AST, env_ci: dict[str, int]) -> int:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body, env_ci)
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return int(node.value)
    if isinstance(node, ast.Name):
        low = node.id.lower()
        if low in env_ci:
            return env_ci[low]
        raise ValueError(f"unknown symbol {node.id}")
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return int(_UNARY_OPS[type(node.op)](_eval_ast(node.operand, env_ci)))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        lhs = _eval_ast(node.left, env_ci)
        rhs = _eval_ast(node.right, env_ci)
        if isinstance(node.op, ast.Pow) and (rhs < 0 or rhs > 64):
            raise ValueError("exponent out of range")
        return int(_BIN_OPS[type(node.op)](lhs, rhs))
    raise ValueError(f"unsupported AST node {type(node).__name__}")


def _eval_vhdl_expr(expr: str, env_ci: dict[str, int]) -> int | None:
    stripped = expr.strip()
    if not stripped:
        return None
    # Quick bypass for time/string messages not representing numeric values.
    if re.search(r'(?i)\b(fs|ps|ns|us|ms|sec|hr|true|false)\b', stripped):
        # Allow if 'true'/'false' isn't the expression; actually 'us'/'ms' are VHDL units
        return None
    py_expr = _vhdl_expr_to_py(stripped)
    try:
        tree = ast.parse(py_expr, mode="eval")
        return _eval_ast(tree, env_ci)
    except Exception:
        return None


def _mask_to_lohi(mask: int) -> tuple[int, int] | None:
    if mask <= 0:
        return None
    lo = (mask & -mask).bit_length() - 1
    shifted = mask >> lo
    if shifted & (shifted + 1) != 0:
        return None
    hi = lo + shifted.bit_length() - 1
    return lo, hi


def _infer_registers(constants: dict[str, int]) -> dict[str, dict[str, Any]]:
    regs: dict[str, dict[str, Any]] = {}
    # Pass 1: find base registers C_<REG>, ADDR_<REG>, REG_<REG>
    reg_prefixes: list[tuple[str, str, int, str]] = []
    for cname, val in constants.items():
        up = cname.upper()
        for pfx in ("C_", "ADDR_", "REG_"):
            if not up.startswith(pfx):
                continue
            rest = up[len(pfx) :]
            if not rest or any(rest.endswith(suf) for suf in _REG_SKIP_SUFFIXES):
                continue
            reg_name = cname[len(pfx) :]
            # Ignore width/count constants if another non-field pattern?
            regs[reg_name] = {
                "name": reg_name,
                "addr": val,
                "const_name": cname,
                "fields": {},
            }
            reg_prefixes.append((reg_name, cname.upper(), val, pfx))
            break

    # Sort longest prefix first so nested names like CTRL_AUX win over CTRL
    reg_prefixes.sort(key=lambda item: len(item[0]), reverse=True)

    # Pass 2: collect field metadata per register
    field_parts: dict[tuple[str, str], dict[str, int]] = {}
    for cname, val in constants.items():
        up = cname.upper()
        matched_kind = None
        for suf in ("_LO", "_HI", "_BIT", "_MASK", "_SHIFT", "_WIDTH"):
            if up.endswith(suf):
                matched_kind = suf[1:].lower()
                stem = cname[: -len(suf)]
                break
        if matched_kind is None:
            continue
        stem_up = stem.upper()
        for reg_name, reg_cname_up, _addr, pfx in reg_prefixes:
            candidates = (reg_cname_up + "_", reg_name.upper() + "_", "REG_" + reg_name.upper() + "_")
            field_raw = None
            for cand in candidates:
                if stem_up.startswith(cand) and len(stem) > len(cand):
                    field_raw = stem[len(cand) :]
                    break
            if field_raw is not None:
                key = (reg_name, field_raw)
                field_parts.setdefault(key, {})[matched_kind] = val
                break

    for (reg_name, field_name), parts in field_parts.items():
        lo: int | None = None
        hi: int | None = None
        mask: int | None = None
        if "lo" in parts and "hi" in parts:
            lo, hi = min(parts["lo"], parts["hi"]), max(parts["lo"], parts["hi"])
        elif "bit" in parts:
            lo = hi = parts["bit"]
        elif "shift" in parts:
            lo = parts["shift"]
            w = parts.get("width", 1)
            hi = lo + max(1, w) - 1
        elif "mask" in parts:
            mask = parts["mask"]
            lohi = _mask_to_lohi(mask)
            if lohi is not None:
                lo, hi = lohi
        if lo is None or hi is None:
            continue
        if mask is None:
            mask = ((1 << (hi - lo + 1)) - 1) << lo
        regs[reg_name]["fields"][field_name] = {
            "name": field_name,
            "lo": lo,
            "hi": hi,
            "width": hi - lo + 1,
            "mask": mask,
        }
    return regs


def parse_vhdl_package(path_or_text: str | Path) -> VhdlPackageInfo:
    """Parse a VHDL package declaration into a :class:`VhdlPackageInfo`."""
    raw = _as_text(path_or_text)
    clean = _strip_vhdl_comments(raw)
    pkg_name, body = _find_package_span(clean)

    info = VhdlPackageInfo(name=pkg_name)
    env_ci: dict[str, int] = {}

    # 1. Records: type <name> is record ... end record [name];
    rec_re = re.compile(
        r"(?is)\btype\s+([A-Za-z_][A-Za-z0-9_]*)\s+is\s+record\b(.*?)\bend\s+record\b(?:\s+[A-Za-z_][A-Za-z0-9_]*)?\s*;"
    )
    for rm in rec_re.finditer(body):
        rname = rm.group(1)
        fields_list: list[tuple[str, str]] = []
        for decl in rm.group(2).split(";"):
            decl = decl.strip()
            if ":" not in decl:
                continue
            lhs, rhs = decl.split(":", 1)
            typ = rhs.split(":=", 1)[0].strip()
            for fname in lhs.split(","):
                fn = fname.strip()
                if fn:
                    fields_list.append((fn, typ))
        info.records[rname] = fields_list

    # Remove records before splitting statements by ';'
    body_no_rec = rec_re.sub("", body)

    # 2. Split remaining package declarations on top-level ';' (respecting quotes)
    stmts: list[str] = []
    cur: list[str] = []
    in_str = False
    i = 0
    while i < len(body_no_rec):
        ch = body_no_rec[i]
        if ch == '"':
            if in_str and i + 1 < len(body_no_rec) and body_no_rec[i + 1] == '"':
                cur.append('""')
                i += 2
                continue
            in_str = not in_str
            cur.append(ch)
        elif ch == ";" and not in_str:
            stmt = "".join(cur).strip()
            if stmt:
                stmts.append(stmt)
            cur = []
        else:
            cur.append(ch)
        i += 1

    enum_re = re.compile(r"(?is)^type\s+([A-Za-z_][A-Za-z0-9_]*)\s+is\s*\((.*)\)\s*$")
    const_re = re.compile(
        r"(?is)^constant\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*([^:]+?)\s*:=\s*(.+)\s*$"
    )

    for stmt in stmts:
        em = enum_re.match(stmt)
        if em:
            ename = em.group(1)
            raw_items = [p.strip() for p in em.group(2).split(",") if p.strip()]
            if not raw_items or any(it.startswith("'") for it in raw_items):
                continue
            if all(_IDENT_RE.fullmatch(it) for it in raw_items):
                by_idx = {idx: lit for idx, lit in enumerate(raw_items)}
                by_name: dict[str, int] = {}
                for idx, lit in enumerate(raw_items):
                    by_name[lit] = idx
                    by_name[lit.lower()] = idx
                    by_name[lit.upper()] = idx
                info.enums[ename] = by_idx
                info.enum_values[ename] = by_name
            continue

        cm = const_re.match(stmt)
        if cm:
            cname = cm.group(1)
            ctype = " ".join(cm.group(2).split())
            cexpr = " ".join(cm.group(3).split())
            info.constant_types[cname] = ctype
            info.raw_constants[cname] = cexpr
            val = _eval_vhdl_expr(cexpr, env_ci)
            if val is not None:
                info.constants[cname] = val
                env_ci[cname.lower()] = val

    info.inferred_regs = _infer_registers(info.constants)
    return info


def _resolve_scalar(token: str, env_ci: dict[str, int]) -> int | None:
    s = token.strip()
    if not s:
        return None
    if re.fullmatch(r"0[xX][0-9A-Fa-f_]+", s):
        return int(s.replace("_", ""), 16)
    if re.fullmatch(r"0[bB][01_]+", s):
        return int(s.replace("_", ""), 2)
    lit = _parse_vhdl_literal_token(s)
    if lit is not None:
        return lit
    low = s.lower()
    if low in env_ci:
        return env_ci[low]
    return _eval_vhdl_expr(s, env_ci)


def _parse_bit_range(inner: str, env_ci: dict[str, int]) -> tuple[int, int]:
    s = inner.strip()
    m = re.match(r"(?is)^(.+?)\s+(downto|to)\s+(.+)$", s)
    if m:
        lhs = _resolve_scalar(m.group(1), env_ci)
        rhs = _resolve_scalar(m.group(3), env_ci)
        if lhs is None or rhs is None:
            raise ValueError(f"cannot resolve bit range {inner!r}")
        return (min(lhs, rhs), max(lhs, rhs))
    if ":" in s:
        a, b = s.split(":", 1)
        lhs = _resolve_scalar(a, env_ci)
        rhs = _resolve_scalar(b, env_ci)
        if lhs is None or rhs is None:
            raise ValueError(f"cannot resolve bit range {inner!r}")
        return (min(lhs, rhs), max(lhs, rhs))
    single = _resolve_scalar(s, env_ci)
    if single is None:
        raise ValueError(f"cannot resolve bit index {inner!r}")
    return (single, single)


def parse_loc(
    loc: str,
    consts: dict[str, int] | None = None,
    inferred_regs: dict[str, dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Parse flexible signal location syntax into ``{addr?, lo, hi, width, mask?}``."""
    raw = str(loc).strip()
    if not raw:
        return {"lo": 0, "hi": 0, "width": 1}

    env_ci = {k.lower(): int(v) for k, v in (consts or {}).items()}
    regs_ci: dict[str, dict[str, Any]] = {}
    for rname, rinfo in (inferred_regs or {}).items():
        regs_ci[rname.lower()] = rinfo
        cname = rinfo.get("const_name")
        if cname:
            regs_ci[str(cname).lower()] = rinfo

    # 1. "bit 4" or bare decimal "4"
    bm = re.fullmatch(r"(?is)bit\s+(\S+)", raw)
    if bm:
        b = _resolve_scalar(bm.group(1), env_ci)
        if b is None:
            raise ValueError(f"cannot resolve bit {loc!r}")
        return {"lo": b, "hi": b, "width": 1}
    if re.fullmatch(r"\d+", raw):
        b = int(raw, 10)
        return {"lo": b, "hi": b, "width": 1}

    # 2. Standalone bit slice: "[3:1]", "3:1", "3 downto 1", "1 to 3", "[4]"
    if raw.startswith("[") and raw.endswith("]"):
        lo, hi = _parse_bit_range(raw[1:-1], env_ci)
        return {"lo": lo, "hi": hi, "width": hi - lo + 1}
    if ":" in raw or re.search(r"(?i)\b(?:downto|to)\b", raw):
        if "[" not in raw and not raw.lower().startswith(("0x", "16#")):
            lo, hi = _parse_bit_range(raw, env_ci)
            return {"lo": lo, "hi": hi, "width": hi - lo + 1}

    # 3. Dotted register field: "C_CTRL.EN" or "CTRL.EN"
    dm = re.fullmatch(r"([A-Za-z_0-9#]+)\.([A-Za-z_][A-Za-z0-9_]*)", raw)
    if dm:
        base_tok, field_tok = dm.group(1), dm.group(2)
        reg_entry = regs_ci.get(base_tok.lower())
        if reg_entry is not None:
            fmap = {k.lower(): v for k, v in (reg_entry.get("fields") or {}).items()}
            if field_tok.lower() in fmap:
                f = fmap[field_tok.lower()]
                return {
                    "addr": int(reg_entry["addr"]),
                    "lo": int(f["lo"]),
                    "hi": int(f["hi"]),
                    "width": int(f["width"]),
                    "mask": int(f["mask"]),
                }
        addr_v = _resolve_scalar(base_tok, env_ci)
        if addr_v is not None:
            # Try C_<BASE>_<FIELD>_LO/_HI/_BIT/_MASK in constants
            base_up = base_tok.upper()
            candidates = [base_up, f"C_{base_up}"]
            for cand in candidates:
                fup = field_tok.upper()
                if f"{cand}_{fup}_lo".lower() in env_ci and f"{cand}_{fup}_hi".lower() in env_ci:
                    lo = env_ci[f"{cand}_{fup}_lo".lower()]
                    hi = env_ci[f"{cand}_{fup}_hi".lower()]
                    lo, hi = min(lo, hi), max(lo, hi)
                    return {"addr": addr_v, "lo": lo, "hi": hi, "width": hi - lo + 1}
                if f"{cand}_{fup}_bit".lower() in env_ci:
                    b = env_ci[f"{cand}_{fup}_bit".lower()]
                    return {"addr": addr_v, "lo": b, "hi": b, "width": 1}
        raise ValueError(f"unknown register field {loc!r}")

    # 4. Indexed register location: "0x0010[3:1]", "C_CTRL[4]", "C_CTRL[C_CTRL_EN_BIT]"
    im = re.fullmatch(r"([^\[\]]+)\[(.+)\]", raw)
    if im:
        addr_v = _resolve_scalar(im.group(1), env_ci)
        if addr_v is None:
            raise ValueError(f"cannot resolve address in {loc!r}")
        lo, hi = _parse_bit_range(im.group(2), env_ci)
        return {"addr": addr_v, "lo": lo, "hi": hi, "width": hi - lo + 1}

    # 5. Full-register address or constant: "0x0010", "16#10#", "C_CTRL"
    addr_v = _resolve_scalar(raw, env_ci)
    if addr_v is not None:
        return {"addr": addr_v, "lo": 0, "hi": 31, "width": 32}

    raise ValueError(f"unrecognized signal location {loc!r}")


def _parse_inline_enum(raw: Any, enum_lookup: dict[str, dict[int, str]]) -> dict[int, str]:
    if not raw:
        return {}
    if isinstance(raw, dict):
        out: dict[int, str] = {}
        for k, v in raw.items():
            if isinstance(k, int) or (isinstance(k, str) and re.fullmatch(r"(?:0x[0-9a-fA-F]+|\d+)", k.strip())):
                ik = int(k, 0) if isinstance(k, str) else int(k)
                out[ik] = str(v)
            else:
                iv = int(str(v), 0)
                out[iv] = str(k)
        return out
    if isinstance(raw, list):
        return {idx: str(item) for idx, item in enumerate(raw)}
    text = str(raw).strip()
    if not text:
        return {}
    if text.lower() in enum_lookup:
        return dict(enum_lookup[text.lower()])
    out = {}
    for idx, part in enumerate(re.split(r"[;|,]", text)):
        tok = part.strip()
        if not tok:
            continue
        if "=" in tok:
            lhs, rhs = tok.split("=", 1)
            lhs_s, rhs_s = lhs.strip(), rhs.strip()
            if re.fullmatch(r"(?:0x[0-9a-fA-F]+|\d+)", lhs_s):
                out[int(lhs_s, 0)] = rhs_s
            else:
                out[int(rhs_s, 0)] = lhs_s
        else:
            out[idx] = tok
    return out


def _as_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    return s in ("1", "true", "yes", "y", "active_low", "low")


def _normalize_entry(
    raw: dict[str, Any],
    consts: dict[str, int],
    inferred_regs: dict[str, dict[str, Any]],
    enum_lookup: dict[str, dict[int, str]],
) -> dict[str, Any]:
    data = {str(k).strip().lower(): v for k, v in raw.items() if k is not None}
    name = str(data.get("name", "")).strip()
    if not name:
        raise ValueError(f"signal list entry missing 'name': {raw!r}")

    transport = str(
        data.get("transport") or data.get("bus") or data.get("type") or "pin"
    ).strip().lower()
    endpoint = str(data.get("endpoint") or data.get("ep") or "").strip()
    mon_endpoint_raw = data.get("mon_endpoint") or data.get("monitor") or data.get("mon_ep")
    mon_endpoint = str(mon_endpoint_raw).strip() if mon_endpoint_raw not in (None, "") else None
    direction = str(data.get("direction") or data.get("dir") or "inout").strip().lower()

    loc_raw = data.get("loc") or data.get("location")
    if loc_raw in (None, ""):
        addr_p = data.get("addr")
        bits_p = data.get("bits") if data.get("bits") not in (None, "") else data.get("bit")
        if addr_p not in (None, "") and bits_p not in (None, ""):
            bstr = str(bits_p).strip()
            if bstr.startswith("[") and bstr.endswith("]"):
                loc_raw = f"{addr_p}{bstr}"
            else:
                loc_raw = f"{addr_p}[{bstr}]"
        elif addr_p not in (None, ""):
            loc_raw = str(addr_p)
        elif bits_p not in (None, ""):
            bstr = str(bits_p).strip()
            loc_raw = bstr if "[" in bstr or ":" in bstr or "bit" in bstr.lower() else f"bit {bstr}"

    loc_info: dict[str, int] = {}
    if loc_raw not in (None, ""):
        loc_info = parse_loc(str(loc_raw), consts=consts, inferred_regs=inferred_regs)

    addr = loc_info.get("addr")
    lo = int(data["lo"]) if data.get("lo") not in (None, "") else int(loc_info.get("lo", 0))
    hi = int(data["hi"]) if data.get("hi") not in (None, "") else int(loc_info.get("hi", lo))
    if lo > hi:
        lo, hi = hi, lo
    if data.get("width") not in (None, ""):
        width = int(str(data["width"]), 0)
        if "hi" not in data and not loc_info:
            hi = lo + max(1, width) - 1
        elif "hi" not in data and "bits" not in data and loc_raw in (None, ""):
            hi = lo + max(1, width) - 1
    else:
        width = hi - lo + 1

    mask_raw = data.get("mask")
    if mask_raw not in (None, ""):
        mask = int(str(mask_raw), 0)
    elif "mask" in loc_info:
        mask = int(loc_info["mask"])
    else:
        mask = None

    enum_raw = data.get("enum") if data.get("enum") not in (None, "") else data.get("values")
    enum_map = _parse_inline_enum(enum_raw, enum_lookup)

    pol = str(data.get("polarity", "")).strip().lower()
    active_low = _as_bool(data.get("active_low", False)) or pol in ("active_low", "low")

    consumed = {
        "name",
        "transport",
        "bus",
        "type",
        "endpoint",
        "ep",
        "mon_endpoint",
        "monitor",
        "mon_ep",
        "direction",
        "dir",
        "loc",
        "location",
        "addr",
        "bit",
        "bits",
        "lo",
        "hi",
        "width",
        "mask",
        "enum",
        "values",
        "active_low",
        "polarity",
    }
    meta = {k: v for k, v in data.items() if k not in consumed and v not in (None, "")}
    return {
        "name": name,
        "transport": transport,
        "endpoint": endpoint,
        "mon_endpoint": mon_endpoint,
        "direction": direction,
        "addr": addr,
        "lo": lo,
        "hi": hi,
        "width": width,
        "mask": mask,
        "enum": enum_map,
        "active_low": active_low,
        "meta": meta,
    }


def _looks_like_yaml(text: str, suffix: str) -> bool:
    if suffix in (".yaml", ".yml"):
        return True
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return False
    first = lines[0]
    if first.startswith(("-", "---")) or first.startswith("signals:"):
        return True
    # CSV/TSV header typically contains ',' or '\t' without ':'
    if "\t" in first or ("," in first and ":" not in first):
        return False
    return ":" in first


def parse_signal_list(
    path_or_text: str | Path,
    vhdl_pkgs: list[VhdlPackageInfo] | None = None,
) -> list[dict[str, Any]]:
    """Load and normalize a CSV, TSV, or YAML signal list."""
    suffix = Path(path_or_text).suffix.lower() if isinstance(path_or_text, Path) else ""
    if isinstance(path_or_text, str) and "\n" not in path_or_text:
        p = Path(path_or_text)
        if p.is_file():
            suffix = p.suffix.lower()
    text = _as_text(path_or_text)

    consts: dict[str, int] = {}
    inferred_regs: dict[str, dict[str, Any]] = {}
    enum_lookup: dict[str, dict[int, str]] = {}
    for pkg in vhdl_pkgs or []:
        consts.update(pkg.constants)
        inferred_regs.update(pkg.inferred_regs)
        for ename, emap in pkg.enums.items():
            enum_lookup[ename.lower()] = dict(emap)

    raw_rows: list[dict[str, Any]] = []
    if _looks_like_yaml(text, suffix):
        loaded = load_yaml(text)
        if loaded is None:
            return []
        if isinstance(loaded, dict):
            if "signals" in loaded and isinstance(loaded["signals"], list):
                items = loaded["signals"]
            elif "signals" in loaded and isinstance(loaded["signals"], dict):
                items = [
                    {"name": k, **(v if isinstance(v, dict) else {"loc": v})}
                    for k, v in loaded["signals"].items()
                ]
            elif "name" in loaded:
                items = [loaded]
            else:
                items = [
                    {"name": k, **(v if isinstance(v, dict) else {"loc": v})}
                    for k, v in loaded.items()
                ]
        elif isinstance(loaded, list):
            items = loaded
        else:
            raise ValueError("signal list YAML must be a list or mapping")
        for it in items:
            if not isinstance(it, dict):
                raise ValueError(f"signal list YAML entry must be a mapping, got {it!r}")
            raw_rows.append(it)
    else:
        non_comment = [
            ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")
        ]
        if not non_comment:
            return []
        delim = "\t" if "\t" in non_comment[0] else ","
        reader = csv.DictReader(io.StringIO("\n".join(non_comment)), delimiter=delim)
        for row in reader:
            cleaned = {
                (k.strip() if k is not None else ""): (v.strip() if isinstance(v, str) else v)
                for k, v in row.items()
            }
            if not any(cleaned.values()):
                continue
            raw_rows.append(cleaned)

    return [_normalize_entry(r, consts, inferred_regs, enum_lookup) for r in raw_rows]
