"""Parse and enrich VHDL compiler/elaboration diagnostics across NVC, GHDL, Questa, and Forkline."""

from __future__ import annotations

from dataclasses import dataclass, field
import difflib
import functools
import json
from pathlib import Path
import re
from typing import Any

_SIM_PREFIX_RE = re.compile(r"^(?:#\s*)+")


def strip_sim_prefix(line: str) -> str:
    return _SIM_PREFIX_RE.sub("", line)


@dataclass
class CompileDiag:
    stage: str = "analyze"
    severity: str = "error"
    message: str = ""
    code: str | None = None
    file: str | None = None
    line: int | None = None
    col: int | None = None
    span: int = 1
    notes: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    related_decl: list[str] = field(default_factory=list)
    snippet: list[str] = field(default_factory=list)
    is_cascade: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "span": self.span,
            "notes": list(self.notes),
            "hints": list(self.hints),
            "related_decl": list(self.related_decl),
            "snippet": list(self.snippet),
            "is_cascade": self.is_cascade,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CompileDiag":
        return cls(
            stage=str(data.get("stage") or "analyze"),
            severity=str(data.get("severity") or "error"),
            code=str(data["code"]) if data.get("code") is not None else None,
            message=str(data.get("message") or ""),
            file=data.get("file"),
            line=int(data["line"]) if data.get("line") is not None else None,
            col=int(data["col"]) if data.get("col") is not None else None,
            span=max(1, int(data.get("span") or 1)),
            notes=[str(x) for x in (data.get("notes") or [])],
            hints=[str(x) for x in (data.get("hints") or [])],
            related_decl=[str(x) for x in (data.get("related_decl") or [])],
            snippet=[str(x) for x in (data.get("snippet") or [])],
            is_cascade=bool(data.get("is_cascade", False)),
        )


@dataclass
class CompileReport:
    stage: str = "analyze"
    sim: str = ""
    command: str = ""
    diagnostics: list[CompileDiag] = field(default_factory=list)
    total_errors: int = 0
    cascade_count: int = 0
    compile_log: str | None = None

    def primary_errors(self, limit: int = 5) -> list[CompileDiag]:
        primary = [d for d in self.diagnostics if not d.is_cascade]
        if primary:
            return primary[:limit]
        return self.diagnostics[:limit]

    def summary_line(self) -> str:
        chosen = self.primary_errors(1)
        if not chosen:
            return "error: compile/elaboration failed"
        d = chosen[0]
        if d.file and d.line:
            loc = f"{d.file}:{d.line}:{d.col}" if d.col else f"{d.file}:{d.line}"
            kind = "sim_crash" if d.stage == "sim_crash" else "error"
            base = f"{loc}:{kind}: {d.message}"
        elif d.stage == "sim_crash":
            base = f"sim_crash: {d.message}"
        else:
            base = f"{d.stage or self.stage}:error: {d.message}"
        if d.hints:
            with_hint = f"{base} [hint: {d.hints[0]}]"
            if len(with_hint) <= 160:
                return with_hint
        return base

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "sim": self.sim,
            "command": self.command,
            "total_errors": self.total_errors,
            "cascade_count": self.cascade_count,
            "compile_log": self.compile_log,
            "diagnostics": [d.to_dict() for d in self.diagnostics[:20]],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CompileReport":
        diags = [
            CompileDiag.from_dict(item)
            for item in (data.get("diagnostics") or [])
            if isinstance(item, dict)
        ]
        total = int(data.get("total_errors") if data.get("total_errors") is not None else len(diags))
        casc = int(
            data.get("cascade_count")
            if data.get("cascade_count") is not None
            else sum(1 for d in diags if d.is_cascade)
        )
        return cls(
            stage=str(data.get("stage") or "analyze"),
            sim=str(data.get("sim") or ""),
            command=str(data.get("command") or ""),
            diagnostics=diags,
            total_errors=total,
            cascade_count=casc,
            compile_log=data.get("compile_log"),
        )


_CMD_HDR_RE = re.compile(r"^#\s*cmd:\s*(.+)$")
_ELAB_CACHE_HDR_RE = re.compile(r"^tbf elab cache failed \(\d+\):\s*(.+)$")

_QUESTA_LOC_RE = re.compile(
    r"^\*\*\s+(Error|Fatal)(?:\s+\([^)]+\))?:\s*"
    r"((?:[A-Za-z]:[\\/])?[^\n(]+?\.(?:vhdl?|vhd))\((\d+)\):\s*"
    r"(?:\(([^)]+)\)\s*)?(.+)$",
    re.IGNORECASE,
)
_QUESTA_TOOL_RE = re.compile(
    r"^\*\*\s+(Error|Fatal)(?:\s+\([^)]+\))?:\s*\(([a-zA-Z]+-\d+)\)\s*(.+)$",
    re.IGNORECASE,
)
_NVC_START_RE = re.compile(r"^\*\*\s+(Error|Fatal):\s*(.+)$", re.IGNORECASE)
_NVC_LOC_RE = re.compile(r"^\s*>\s+(.+?):(\d+)(?::(\d+))?\s*$")
_NVC_SRC_LINE_RE = re.compile(r"^\s*(\d+)\s*\|\s?(.*)$")
_NVC_PIPE_CARET_RE = re.compile(r"^\s*\|\s?( *)([\^~]+)(.*)$")
_NVC_NOTE_RE = re.compile(r"^\s*=\s*Note:\s*(.+)$", re.IGNORECASE)

_GHDL_LOC_RE = re.compile(
    r"^((?:[A-Za-z]:[\\/])?[^\n:]+?\.(?:vhdl?|vhd)):(\d+):(?:(\d+):)?\s*(error|fatal)\s*:\s*(.+)$",
    re.IGNORECASE,
)
_GHDL_NOTE_RE = re.compile(
    r"^(?:[A-Za-z]:[\\/])?[^\n:]+?\.(?:vhdl?|vhd):\d+:(?:\d+:)?\s*note\s*:\s*(.+)$",
    re.IGNORECASE,
)
_GHDL_TOOL_RE = re.compile(r"^(ghdl|nvc):\s*(error|fatal)\s*:\s*(.+)$", re.IGNORECASE)

_FORKLINE_INLINE_RE = re.compile(
    r"^((?:[A-Za-z]:[\\/])?[^\n:]+?\.(?:vhdl?|vhd)):(\d+):(?:(\d+):)?\s*(error|fatal)\[([^\]]+)\]\s*:\s*(.+)$",
    re.IGNORECASE,
)
_FORKLINE_ERR_RE = re.compile(r"^error(?:\[([^\]]+)\])?:\s*(.+)$", re.IGNORECASE)
_FORKLINE_LOC_RE = re.compile(r"^\s*-->\s+(.+?):(\d+):(\d+)\s*$")

_RUST_PANIC_RE = re.compile(
    r"^thread\s+'[^']+'\s+(?:\([^)]+\)\s+)?panicked\s+at\s+((?:[A-Za-z]:[\\/])?[^:\s]+):(\d+):(\d+):?\s*(.*)$"
)
_RUST_PANIC_OLD_RE = re.compile(
    r"^thread\s+'[^']+'\s+(?:\([^)]+\)\s+)?panicked\s+at\s+'([^']+)',\s+((?:[A-Za-z]:[\\/])?[^:\s]+):(\d+):(\d+)\s*$"
)
_SIM_CRASH_RE = re.compile(
    r"(?:^(?:fatal\s+)?internal\s+error\b|segmentation\s+fault|\bSIGSEGV\b|\bSIGABRT\b|Assertion\s+`[^']+'\s+failed)",
    re.IGNORECASE,
)
_IGNORE_FALLBACK_RE = re.compile(
    r"^note:\s*run\s+with\s+`?(?:RUST_BACKTRACE|RUST_LIB_BACKTRACE)=",
    re.IGNORECASE,
)


def is_sim_crash_output(raw_log: str | None) -> bool:
    """True when simulator output shows a host panic, assertion abort, or internal crash."""
    for raw in (raw_log or "").splitlines():
        s = strip_sim_prefix(raw.strip())
        if not s:
            continue
        if _RUST_PANIC_RE.match(s) or _RUST_PANIC_OLD_RE.match(s) or _SIM_CRASH_RE.search(s):
            return True
    return False


_CARET_ONLY_RE = re.compile(r"^\s*\|?\s*[\^~]+\s*$")
_CASCADE_RE = re.compile(
    r"(?:was analysed with errors|"
    r"was not analysed|"
    r"depends on .+ which was analysed with errors|"
    r"contains errors|"
    r"failed to analy[sz]e|"
    r"is obsolete|"
    r"previous errors|"
    r"earlier errors|"
    r"cannot continue|"
    r"vhdl compiler exiting)",
    re.IGNORECASE,
)

_SKIP_SCAN_DIRS = frozenset({".git", "build", ".tbf", "dist", "__pycache__", "node_modules", ".venv", "venv"})

_IEEE_IDENT_HINTS: dict[str, str] = {
    "unsigned": "add 'use ieee.numeric_std.all;'",
    "signed": "add 'use ieee.numeric_std.all;'",
    "to_unsigned": "add 'use ieee.numeric_std.all;'",
    "to_signed": "add 'use ieee.numeric_std.all;'",
    "to_integer": "add 'use ieee.numeric_std.all;'",
    "resize": "add 'use ieee.numeric_std.all;'",
    "shift_left": "add 'use ieee.numeric_std.all;'",
    "shift_right": "add 'use ieee.numeric_std.all;'",
    "rotate_left": "add 'use ieee.numeric_std.all;'",
    "rotate_right": "add 'use ieee.numeric_std.all;'",
    "std_logic": "add 'library ieee; use ieee.std_logic_1164.all;'",
    "std_ulogic": "add 'library ieee; use ieee.std_logic_1164.all;'",
    "std_logic_vector": "add 'library ieee; use ieee.std_logic_1164.all;'",
    "std_ulogic_vector": "add 'library ieee; use ieee.std_logic_1164.all;'",
    "rising_edge": "add 'library ieee; use ieee.std_logic_1164.all;'",
    "falling_edge": "add 'library ieee; use ieee.std_logic_1164.all;'",
    "to_stdlogicvector": "add 'library ieee; use ieee.std_logic_1164.all;'",
    "to_bitvector": "add 'library ieee; use ieee.std_logic_1164.all;'",
    "to_x01": "add 'library ieee; use ieee.std_logic_1164.all;'",
    "is_x": "add 'library ieee; use ieee.std_logic_1164.all;'",
    "finish": "add 'use std.env.all;' (VHDL-2008)",
    "stop": "add 'use std.env.all;' (VHDL-2008)",
    "resolution_limit": "add 'use std.env.all;' (VHDL-2008)",
    "line": "add 'use std.textio.all;'",
    "text": "add 'use std.textio.all;'",
    "writeline": "add 'use std.textio.all;'",
    "readline": "add 'use std.textio.all;'",
    "file_open": "add 'use std.textio.all;'",
    "file_close": "add 'use std.textio.all;'",
    "swrite": "add 'use std.textio.all;' (VHDL-2008)",
    "hwrite": "add 'use std.textio.all;' (VHDL-2008)",
    "hread": "add 'use std.textio.all;' (VHDL-2008)",
    "uniform": "add 'use ieee.math_real.all;'",
    "sin": "add 'use ieee.math_real.all;'",
    "cos": "add 'use ieee.math_real.all;'",
    "sqrt": "add 'use ieee.math_real.all;'",
    "ceil": "add 'use ieee.math_real.all;'",
    "floor": "add 'use ieee.math_real.all;'",
    "log2": "add 'use ieee.math_real.all;'",
    "realmax": "add 'use ieee.math_real.all;'",
    "realmin": "add 'use ieee.math_real.all;'",
}

_VENDOR_LIBS = frozenset({
    "altera_mf",
    "altera",
    "lpm",
    "cyclonev",
    "cycloneiv",
    "cyclone10lp",
    "max10",
    "stratixv",
    "unisim",
    "unimacro",
    "xpm",
    "xilinxcorelib",
})

_VHDL_KEYWORDS = frozenset({
    "abs", "access", "after", "alias", "all", "and", "architecture", "array", "assert",
    "attribute", "begin", "block", "body", "buffer", "bus", "case", "component",
    "configuration", "constant", "context", "default", "disconnect", "downto", "else",
    "elsif", "end", "entity", "exit", "file", "for", "force", "function", "generate",
    "generic", "group", "guarded", "if", "impure", "in", "inertial", "inout", "is",
    "label", "library", "linkage", "literal", "loop", "map", "mod", "nand", "new",
    "next", "nor", "not", "null", "of", "on", "open", "or", "others", "out",
    "package", "parameter", "port", "postponed", "procedure", "process", "property",
    "protected", "pure", "range", "record", "register", "reject", "release", "rem",
    "report", "return", "rol", "ror", "select", "sequence", "severity", "signal",
    "shared", "sla", "sll", "sra", "srl", "subtype", "then", "to", "transport",
    "type", "unaffected", "units", "until", "use", "variable", "vunit", "wait",
    "when", "while", "with", "xnor", "xor", "work", "std", "ieee", "tbf",
})

_MISSING_IDENT_RES = (
    re.compile(r"no visible declaration for\s+([A-Za-z_]\w*)", re.IGNORECASE),
    re.compile(r'no declaration for\s+["\']([A-Za-z_]\w*)["\']', re.IGNORECASE),
    re.compile(r'unknown identifier\s+["\']([A-Za-z_]\w*)["\']', re.IGNORECASE),
    re.compile(r'identifier\s+["\']([A-Za-z_]\w*)["\']\s+is not declared', re.IGNORECASE),
    re.compile(r'object\s+["\']([A-Za-z_]\w*)["\']\s+is used but not declared', re.IGNORECASE),
    re.compile(
        r"(?:undeclared|undefined)\s+(?:identifier|signal|name|type|subprogram|entity)\s+[`'\"]([A-Za-z_]\w*)[`'\"]",
        re.IGNORECASE,
    ),
)

_MISSING_UNIT_RES = (
    re.compile(r"design unit\s+([A-Za-z_]\w*)\s+not found in library\s+([A-Za-z_]\w*)", re.IGNORECASE),
    re.compile(r"cannot find(?:\s+design)?\s+unit\s+['\"]?([A-Za-z_]\w*)['\"]?\s+in library\s+['\"]?([A-Za-z_]\w*)['\"]?", re.IGNORECASE),
    re.compile(r'(?:primary\s+)?unit\s+["\']([A-Za-z_]\w*)["\']\s+not found in library\s+["\']([A-Za-z_]\w*)["\']', re.IGNORECASE),
    re.compile(r"could not find\s+['\"]?([A-Za-z_]\w*)\.([A-Za-z_]\w*)['\"]?", re.IGNORECASE),
)

_MISSING_LIB_RES = (
    re.compile(r"cannot find(?:\s+resource)?\s+library\s+['\"]?([A-Za-z_]\w*)['\"]?", re.IGNORECASE),
    re.compile(r"library\s+['\"]?([A-Za-z_]\w*)['\"]?\s+not found", re.IGNORECASE),
)


def _infer_stage(command: str, raw_log: str) -> str:
    cmd = f" {command.lower()} "
    if any(tok in cmd for tok in (" -e ", " vopt ", " --elab")):
        return "elaborate"
    if any(tok in cmd for tok in (" -a ", " vcom ")):
        return "analyze"
    low = raw_log.lower()
    if "(init):" in low or "elaborat" in low or "(vopt-" in low:
        return "elaborate"
    return "analyze"


def _stage_for_msg(default_stage: str, msg: str, severity: str) -> str:
    low = msg.lower()
    if (
        "(init):" in low
        or "actual length" in low
        or "mismatching vector length" in low
        or "cannot elaborate" in low
        or "elaborat" in low
        or "(vopt-" in low
    ):
        return "elaborate"
    if severity == "fatal" and default_stage == "elaborate":
        return "elaborate"
    return default_stage


def _rel_display(path_str: str | None, root: Path | None) -> str:
    if not path_str:
        return ""
    if root is None:
        return path_str.replace("\\", "/")
    try:
        return Path(path_str).resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path_str.replace("\\", "/")


def _strip_comments(text: str) -> str:
    return re.sub(r"--[^\n]*", "", text)


@functools.lru_cache(maxsize=1)
def _tbf_symbol_index() -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    """Return ``({pkg_lower: pkg_name}, {sym_lower: (pkg_name, sym_orig)})`` for built-in tbf packages."""
    pkgs: dict[str, str] = {}
    syms: dict[str, tuple[str, str]] = {}
    try:
        from tbf_cosim.sims import tbf_lib_dir

        src_dir = tbf_lib_dir() / "src"
    except Exception:
        return pkgs, syms
    if not src_dir.is_dir():
        return pkgs, syms
    decl_re = re.compile(
        r"\b(?:procedure|function|constant|type|subtype|signal)\s+([A-Za-z_]\w*)",
        re.IGNORECASE,
    )
    for p in sorted(src_dir.glob("tbf*_pkg.vhd")):
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        spec = re.split(r"\bpackage\s+body\b", raw, maxsplit=1, flags=re.IGNORECASE)[0]
        cleaned = _strip_comments(spec)
        pkg_m = re.search(r"\bpackage\s+([A-Za-z_]\w*)\s+is\b", cleaned, re.IGNORECASE)
        pkg_name = pkg_m.group(1) if pkg_m else p.stem
        pkgs[pkg_name.lower()] = pkg_name
        for dm in decl_re.finditer(cleaned):
            sym = dm.group(1)
            sl = sym.lower()
            if sl not in _VHDL_KEYWORDS and sl != pkg_name.lower() and sl not in syms:
                syms[sl] = (pkg_name, sym)
    return pkgs, syms


def _discover_workspace_vhdl(root: Path, limit: int = 500) -> list[Path]:
    out: list[Path] = []
    if not root.is_dir():
        return out
    stack = [root]
    while stack and len(out) < limit:
        cur = stack.pop()
        try:
            entries = sorted(cur.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        subdirs: list[Path] = []
        for ent in entries:
            if ent.is_dir():
                if ent.name not in _SKIP_SCAN_DIRS and not ent.name.startswith("."):
                    subdirs.append(ent)
            elif ent.suffix.lower() in (".vhd", ".vhdl"):
                out.append(ent)
                if len(out) >= limit:
                    break
        for sub in reversed(subdirs):
            stack.append(sub)
    return out


def _scan_unit_safe(path: Path):
    try:
        from .workspace import scan_unit_file

        return scan_unit_file(path)
    except Exception:
        return None


def _extract_entity_decl(
    entity_name: str,
    candidate_files: list[Path],
    search_root: Path | None,
) -> tuple[Path, int, list[str], list[str]] | None:
    """Locate ``entity <entity_name> is ... end`` and return (path, start_line, lines, formals)."""
    ent_low = entity_name.lower()
    start_re = re.compile(rf"^\s*entity\s+{re.escape(entity_name)}\s+is\b", re.IGNORECASE)
    end_inline_re = re.compile(rf"\bend\s+(?:entity\b\s*)?(?:{re.escape(entity_name)}\b)?\s*;", re.IGNORECASE)
    end_re = re.compile(rf"^\s*end\s+(?:entity\b\s*)?(?:{re.escape(entity_name)}\b)?\s*;", re.IGNORECASE)
    formal_re = re.compile(r"^\s*([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*:")
    clause_re = re.compile(r"\b(?:generic|port)\s*\(", re.IGNORECASE)

    for fpath in candidate_files:
        try:
            text = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if ent_low not in text.lower():
            continue
        raw_lines = text.splitlines()
        start_idx = None
        for i, ln in enumerate(raw_lines):
            stripped = ln.split("--", 1)[0]
            if start_re.match(stripped):
                start_idx = i
                break
        if start_idx is None:
            continue
        collected: list[str] = []
        for j in range(start_idx, min(len(raw_lines), start_idx + 80)):
            ln = raw_lines[j]
            code_part = ln.split("--", 1)[0].strip()
            collected.append(ln.rstrip())
            if j == start_idx:
                after_is = re.sub(start_re, "", code_part, count=1)
                if end_inline_re.search(after_is):
                    break
            elif end_re.match(code_part):
                break
        body = " ".join(ln.split("--", 1)[0] for ln in collected)
        formals: list[str] = []
        pos = 0
        while True:
            cm = clause_re.search(body, pos)
            if not cm:
                break
            depth = 1
            cur = cm.end()
            while cur < len(body) and depth > 0:
                ch = body[cur]
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                cur += 1
            inner = body[cm.end() : cur - 1] if depth == 0 else body[cm.end() :]
            for seg in inner.split(";"):
                fm = formal_re.match(seg)
                if fm:
                    for nm in fm.group(1).split(","):
                        tok = nm.strip()
                        if tok and tok.lower() not in _VHDL_KEYWORDS and tok.lower() not in formals:
                            formals.append(tok.lower())
            pos = cur
        shown = collected[:12]
        if len(collected) > 12:
            shown = collected[:11] + ["  ..."]
        return fpath, start_idx + 1, shown, formals
    return None


def _local_identifiers(path: Path) -> list[str]:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    cleaned = _strip_comments(raw)
    out: list[str] = []
    seen: set[str] = set()
    decl_re = re.compile(
        r"\b(?:signal|variable|constant|alias|type|subtype|procedure|function)\s+([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)",
        re.IGNORECASE,
    )
    port_re = re.compile(r"(?:^|[;(])\s*([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*:(?!=)", re.M)
    for rx in (decl_re, port_re):
        for m in rx.finditer(cleaned):
            for nm in m.group(1).split(","):
                tok = nm.strip().lower()
                if tok and tok not in _VHDL_KEYWORDS and tok not in seen:
                    seen.add(tok)
                    out.append(tok)
    return out


def _append_hint(diag: CompileDiag, hint: str) -> None:
    if hint and hint not in diag.hints:
        diag.hints.append(hint)


def enrich_diagnostics(
    report: CompileReport,
    *,
    sources: list[str] | None = None,
    search_root: Path | None = None,
) -> CompileReport:
    """Attach project-aware hints, compile-order checks, and entity declarations."""
    root = search_root if search_root is not None else Path.cwd()
    src_paths = [Path(s) for s in (sources or [])]
    src_resolved: list[tuple[int, Path]] = []
    unit_in_sources: dict[str, list[tuple[int, Path]]] = {}

    for idx, p in enumerate(src_paths):
        try:
            rp = p.resolve()
        except OSError:
            rp = p
        src_resolved.append((idx, rp))
        if rp.is_file():
            uf = _scan_unit_safe(rp)
            if uf is not None:
                for u in (*uf.entities, *uf.packages, *uf.contexts):
                    unit_in_sources.setdefault(u.lower(), []).append((idx, rp))

    ws_files_cache: list[Path] | None = None
    ws_unit_cache: dict[str, list[Path]] | None = None
    local_idents_cache: dict[str, list[str]] = {}
    tbf_pkgs: dict[str, str] | None = None
    tbf_syms: dict[str, tuple[str, str]] | None = None

    def get_tbf_index() -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
        nonlocal tbf_pkgs, tbf_syms
        if tbf_pkgs is None or tbf_syms is None:
            tbf_pkgs, tbf_syms = _tbf_symbol_index()
        return tbf_pkgs, tbf_syms

    def get_ws_files() -> list[Path]:
        nonlocal ws_files_cache
        if ws_files_cache is None:
            ws_files_cache = _discover_workspace_vhdl(root)
        return ws_files_cache

    def get_ws_units() -> dict[str, list[Path]]:
        nonlocal ws_unit_cache
        if ws_unit_cache is not None:
            return ws_unit_cache
        ws_unit_cache = {}
        for p in get_ws_files():
            uf = _scan_unit_safe(p)
            if uf is not None:
                for u in (*uf.entities, *uf.packages, *uf.contexts):
                    ws_unit_cache.setdefault(u.lower(), []).append(p)
            ws_unit_cache.setdefault(p.stem.lower(), []).append(p)
        return ws_unit_cache

    def source_index_of(fpath: str | None) -> int | None:
        if not fpath:
            return None
        try:
            target = Path(fpath).resolve()
        except OSError:
            target = Path(fpath)
        for idx, rp in src_resolved:
            if rp == target:
                return idx
        return None

    for diag in report.diagnostics:
        if diag.is_cascade or diag.stage == "sim_crash":
            continue
        msg = diag.message
        low = msg.lower()
        src_line_text = ""
        file_lines: list[str] = []
        resolved_diag_file: Path | None = None
        if diag.file:
            p_diag = Path(diag.file)
            if p_diag.is_file():
                resolved_diag_file = p_diag
            elif not p_diag.is_absolute() and (root / p_diag).is_file():
                resolved_diag_file = root / p_diag
        if diag.line and resolved_diag_file is not None:
            try:
                file_lines = resolved_diag_file.read_text(encoding="utf-8", errors="replace").splitlines()
                if 1 <= diag.line <= len(file_lines):
                    src_line_text = file_lines[diag.line - 1]
                    if not diag.snippet:
                        snip: list[str] = []
                        if diag.line > 1:
                            s_prev = f"{diag.line - 1:4d} | {file_lines[diag.line - 2]}".rstrip("\r\n")
                            snip.append(s_prev if len(s_prev) <= 140 else s_prev[:137] + "...")
                        s_cur = f"{diag.line:4d} | {src_line_text}".rstrip("\r\n")
                        snip.append(s_cur if len(s_cur) <= 140 else s_cur[:137] + "...")
                        if diag.col is not None and diag.col >= 1:
                            caret = "^" * max(1, min(diag.span, 32))
                            s_caret = f"     | {' ' * (diag.col - 1)}{caret}"
                            snip.append(s_caret if len(s_caret) <= 140 else s_caret[:137] + "...")
                        if diag.line < len(file_lines):
                            s_next = f"{diag.line + 1:4d} | {file_lines[diag.line]}".rstrip("\r\n")
                            snip.append(s_next if len(s_next) <= 140 else s_next[:137] + "...")
                        diag.snippet = snip
            except OSError:
                file_lines = []

        # 1. Port / generic / elaboration mismatch -> entity declaration lookup
        is_port_or_elab = (
            "has no port named" in low
            or "has no generic named" in low
            or "actual length" in low
            or "mismatching vector length" in low
            or "unconnected" in low
            or "no formal" in low
            or "port map" in low
            or "generic map" in low
            or (diag.code or "").upper() in ("E_UNKNOWN_PORT", "E_PORT_MISMATCH")
            or (
                ("no declaration for" in low or "unknown identifier" in low or "undeclared identifier" in low)
                and any(tok in src_line_text.lower() for tok in ("port map", "generic map"))
            )
        )
        if is_port_or_elab:
            ent_name: str | None = None
            m_ent = re.search(r"\b(?:[A-Za-z_]\w*\.)?([A-Za-z_]\w+)\s+has no\s+(?:port|generic)", msg, re.IGNORECASE)
            if m_ent:
                ent_name = m_ent.group(1)
            elif file_lines and diag.line:
                ctx_before = "\n".join(file_lines[max(0, diag.line - 8) : min(len(file_lines), diag.line)])
                for snippet in (src_line_text, ctx_before):
                    direct = [
                        m.group(1)
                        for m in re.finditer(
                            r"\bentity\s+(?:[A-Za-z_]\w*\.)?([A-Za-z_]\w+)(?!\s+is\b)",
                            snippet,
                            re.IGNORECASE,
                        )
                        if not re.search(r"\bend\s+$", snippet[:m.start()], re.IGNORECASE)
                    ]
                    if direct:
                        ent_name = direct[-1]
                        break
                    comp = [
                        m.group(1)
                        for m in re.finditer(
                            r":\s*([A-Za-z_]\w+)\s+(?:generic|port)\s+map\b",
                            snippet,
                            re.IGNORECASE,
                        )
                    ]
                    if comp:
                        ent_name = comp[-1]
                        break
            if ent_name:
                cands: list[Path] = []
                if resolved_diag_file is not None:
                    cands.append(resolved_diag_file)
                for _i, p in unit_in_sources.get(ent_name.lower(), []):
                    if p not in cands:
                        cands.append(p)
                for _i, p in src_resolved:
                    if p not in cands:
                        cands.append(p)
                if not src_resolved:
                    for p in get_ws_units().get(ent_name.lower(), []):
                        if p not in cands:
                            cands.append(p)
                    for p in get_ws_files():
                        if p not in cands:
                            cands.append(p)
                decl = _extract_entity_decl(ent_name, cands, root)
                if decl is not None:
                    dpath, dline, dlines, formals = decl
                    rel = _rel_display(str(dpath), root)
                    diag.related_decl = [f"entity {ent_name.lower()} ({rel}:{dline}):", *dlines]
                    m_bad_port = re.search(
                        r"has no (?:port|generic) named\s+['\"]?([A-Za-z_]\w*)['\"]?"
                        r'|no declaration for\s+["\']([A-Za-z_]\w*)["\']'
                        r'|no visible declaration for\s+([A-Za-z_]\w*)'
                        r"|undeclared\s+(?:identifier|port|generic)\s+[`'\"]([A-Za-z_]\w*)[`'\"]",
                        msg,
                        re.IGNORECASE,
                    )
                    if m_bad_port and formals:
                        bad = next((g for g in m_bad_port.groups() if g), "")
                        if bad:
                            close = difflib.get_close_matches(bad.lower(), formals, n=2, cutoff=0.45)
                            if close:
                                _append_hint(
                                    diag,
                                    f"did you mean '{close[0]}' on entity '{ent_name.lower()}'?",
                                )
                            elif len(formals) <= 8:
                                _append_hint(
                                    diag,
                                    f"available formals on '{ent_name.lower()}': {', '.join(formals)}",
                                )

        # 2. Missing identifier -> IEEE/std imports, tbf symbols, local fuzzy match
        missing_ident: str | None = None
        for rx in _MISSING_IDENT_RES:
            mm = rx.search(msg)
            if mm:
                missing_ident = mm.group(1)
                break
        if missing_ident and not diag.related_decl:
            ident_low = missing_ident.lower()
            if ident_low in _IEEE_IDENT_HINTS:
                _append_hint(diag, _IEEE_IDENT_HINTS[ident_low])
            else:
                pkgs, syms = get_tbf_index()
                if ident_low in syms:
                    pkg_name, sym_orig = syms[ident_low]
                    _append_hint(
                        diag,
                        f"'{sym_orig}' is defined in tbf.{pkg_name} — add 'library tbf; use tbf.{pkg_name}.all;'",
                    )
                else:
                    file_text_low = "\n".join(file_lines).lower() if file_lines else ""
                    if (
                        "tbf" in file_text_low
                        or ident_low.startswith(("tbf_", "check_", "await_", "wait_until"))
                    ) and syms:
                        tbf_close = difflib.get_close_matches(ident_low, list(syms.keys()), n=2, cutoff=0.72)
                        if tbf_close:
                            pkg_name, sym_orig = syms[tbf_close[0]]
                            _append_hint(diag, f"did you mean '{sym_orig}' (from tbf.{pkg_name})?")
                    if resolved_diag_file is not None:
                        key = str(resolved_diag_file)
                        if key not in local_idents_cache:
                            local_idents_cache[key] = _local_identifiers(resolved_diag_file)
                        local_cands = [c for c in local_idents_cache[key] if c != ident_low]
                        close_loc = difflib.get_close_matches(ident_low, local_cands, n=2, cutoff=0.72)
                        if close_loc:
                            _append_hint(diag, f"did you mean '{close_loc[0]}'?")

        # 3. Missing design unit / library -> tbf, vendor libs, compile order, workspace search
        found_unit: tuple[str | None, str] | None = None
        for rx in _MISSING_UNIT_RES:
            mu = rx.search(msg)
            if mu:
                if "could not find" in mu.group(0).lower():
                    found_unit = (mu.group(1), mu.group(2))
                else:
                    found_unit = (mu.group(2), mu.group(1))
                break
        if found_unit is None:
            for rx in _MISSING_LIB_RES:
                ml = rx.search(msg)
                if ml:
                    lib_name = ml.group(1).lower()
                    if lib_name in _VENDOR_LIBS:
                        _append_hint(
                            diag,
                            f"vendor library '{lib_name}' — map it via --lib {lib_name}=<path> or 'libraries:' in .tbf.yaml",
                        )
                    elif lib_name == "tbf":
                        _append_hint(diag, "ensure the built-in tbf library is compiled (run without skipping tbf)")
                    elif lib_name == "osvvm":
                        _append_hint(
                            diag,
                            "install OSVVM and set TBF_OSVVM_DIR=/path/to/osvvm or 'osvvm:' in .tbf.yaml",
                        )
                    else:
                        _append_hint(
                            diag,
                            f"library '{lib_name}' not mapped — configure 'libraries: {{{lib_name}: ...}}' in .tbf.yaml",
                        )
                    break
        else:
            lib_raw, unit_raw = found_unit
            lib_low = (lib_raw or "").lower()
            unit_low = unit_raw.lower()
            if lib_low in _VENDOR_LIBS:
                _append_hint(
                    diag,
                    f"vendor unit '{lib_low}.{unit_low}' — map library via --lib {lib_low}=<path> or 'libraries:' in .tbf.yaml",
                )
            elif lib_low == "osvvm":
                _append_hint(
                    diag,
                    "install OSVVM and set TBF_OSVVM_DIR=/path/to/osvvm or 'osvvm:' in .tbf.yaml",
                )
            elif unit_low.startswith("tbf_"):
                pkgs, _syms = get_tbf_index()
                pkg_name = pkgs.get(unit_low, unit_low)
                _append_hint(diag, f"built-in tbf package — use 'library tbf; use tbf.{pkg_name}.all;'")
            elif unit_low not in ("work", "std", "ieee", "tbf", "vunit_lib"):
                fail_idx = source_index_of(diag.file)
                matches_in_srcs = unit_in_sources.get(unit_low, [])
                ordered_hint = False
                if fail_idx is not None and matches_in_srcs:
                    for def_idx, def_path in matches_in_srcs:
                        if def_idx > fail_idx:
                            rel_def = _rel_display(str(def_path), root)
                            rel_fail = _rel_display(diag.file, root)
                            _append_hint(
                                diag,
                                f"compile-order error: '{unit_low}' is defined in {rel_def}, compiled AFTER {rel_fail} — list {rel_def} before {rel_fail} (or use .tbf.yaml DAG ordering)",
                            )
                            ordered_hint = True
                            break
                if not ordered_hint and not matches_in_srcs:
                    ws_hits = get_ws_units().get(unit_low, [])
                    for p in ws_hits:
                        rel = _rel_display(str(p), root)
                        _append_hint(diag, f"found '{unit_low}' in {rel} — pass --src {rel} or add it to .tbf.yaml")
                        break

        # 4. VHDL type-mismatch conversion hints
        if (
            ("universal_integer" in low or "integer literal" in low or re.search(r"\binteger\b", low))
            and ("std_logic_vector" in low or "std_ulogic_vector" in low)
        ):
            # Distinguish target=integer vs target=vector when message says so cleanly
            if re.search(r"target\s+integer|expected.*?\binteger\b", low):
                _append_hint(
                    diag,
                    "convert vector to integer: to_integer(unsigned(<expr>))  or  to_integer(signed(<expr>))  (requires 'use ieee.numeric_std.all;')",
                )
            else:
                _append_hint(
                    diag,
                    "convert integer to vector: std_logic_vector(to_unsigned(<val>, <target>'length))  (requires 'use ieee.numeric_std.all;')",
                )
        elif (
            ("unsigned" in low or re.search(r"\bsigned\b", low))
            and ("std_logic_vector" in low or "std_ulogic_vector" in low)
        ):
            _append_hint(
                diag,
                "explicit conversion required: std_logic_vector(<expr>)  or  unsigned(<expr>) / signed(<expr>)",
            )
        elif ("std_logic" in low or "std_ulogic" in low) and "boolean" in low:
            _append_hint(diag, "compare explicitly for boolean: '<sig> = ''1''' (or '<sig> = ''0''')")
        elif "std_logic_arith" in low or "std_logic_unsigned" in low:
            _append_hint(
                diag,
                "avoid mixing ieee.std_logic_arith/std_logic_unsigned with ieee.numeric_std (or use -frelaxed)",
            )
        if (
            (diag.code or "").upper() == "E_WIDTH_MISMATCH"
            or "width mismatch" in low
            or re.search(r"length of value \d+ does not match length of target \d+", low)
        ):
            _append_hint(
                diag,
                "match vector widths using resize(unsigned(<expr>), <width>) or an explicit slice/concatenation",
            )
        if ((diag.code or "").upper() == "E_PARSE_EXPECT" and "expected semi" in low) or "';' expected" in low:
            _append_hint(diag, "missing ';' at the end of the statement above")

    return report


def _expand_json_diagnostics(raw_log: str) -> list[str]:
    stripped_all = (raw_log or "").strip()
    if stripped_all.startswith("{") and stripped_all.endswith("}"):
        try:
            obj = json.loads(stripped_all)
        except ValueError:
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get("diagnostics"), list) and obj.get("diagnostics"):
            out: list[str] = []
            for item in obj["diagnostics"]:
                if not isinstance(item, dict):
                    continue
                msg_txt = str(item.get("msg") or "").strip()
                if msg_txt:
                    out.append(msg_txt)
                elif item.get("message"):
                    sev_txt = str(item.get("severity") or "error")
                    code_txt = f"[{item['code']}]" if item.get("code") else ""
                    fpath_txt = item.get("file")
                    line_txt = item.get("line")
                    col_txt = item.get("col")
                    if fpath_txt and line_txt:
                        loc = f"{fpath_txt}:{line_txt}:{col_txt}" if col_txt else f"{fpath_txt}:{line_txt}"
                        out.append(f"{loc}: {sev_txt}{code_txt}: {item['message']}")
                    else:
                        out.append(f"{sev_txt}{code_txt}: {item['message']}")
            return out
    expanded: list[str] = []
    for raw in (raw_log or "").splitlines():
        s = raw.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                obj = json.loads(s)
            except ValueError:
                obj = None
            if isinstance(obj, dict) and isinstance(obj.get("diagnostics"), list) and obj.get("diagnostics"):
                expanded.extend(_expand_json_diagnostics(s))
                continue
        expanded.append(raw)
    return expanded


def parse_compile_output(
    raw_log: str,
    *,
    sim: str = "",
    command: str = "",
    sources: list[str] | None = None,
    search_root: Path | None = None,
    compile_log: str | None = None,
    enrich: bool = True,
) -> CompileReport:
    """Parse NVC, GHDL, Questa, or Forkline compiler/elaboration diagnostics from ``raw_log``."""
    lines = _expand_json_diagnostics(raw_log or "")
    cmd = command
    if not cmd:
        for raw in lines[:10]:
            s = raw.strip()
            mh = _CMD_HDR_RE.match(s)
            if mh:
                cmd = mh.group(1).strip()
                break
            me = _ELAB_CACHE_HDR_RE.match(s)
            if me:
                cmd = me.group(1).strip()
                break

    default_stage = _infer_stage(cmd, raw_log or "")
    diagnostics: list[CompileDiag] = []

    i = 0
    n = len(lines)
    while i < n:
        raw = lines[i]
        stripped = strip_sim_prefix(raw.strip())
        if not stripped:
            i += 1
            continue

        # 1. Questa file-based error: `** Error: file.vhd(line): [(vcom-123)] msg`
        mq = _QUESTA_LOC_RE.match(stripped)
        if mq:
            sev = mq.group(1).lower()
            fpath = mq.group(2).strip()
            lineno = int(mq.group(3))
            code = mq.group(4)
            msg = mq.group(5).strip()
            if code:
                msg = f"({code}) {msg}"
            diagnostics.append(
                CompileDiag(
                    stage=_stage_for_msg(default_stage, msg, sev),
                    severity=sev,
                    code=code.strip() if code else None,
                    message=msg,
                    file=fpath,
                    line=lineno,
                    is_cascade=bool(_CASCADE_RE.search(msg)),
                )
            )
            i += 1
            continue

        # 2. Questa tool error: `** Error: (vopt-1941) ...`
        mqt = _QUESTA_TOOL_RE.match(stripped)
        if mqt:
            sev = mqt.group(1).lower()
            code = mqt.group(2).strip()
            msg = f"({code}) {mqt.group(3).strip()}"
            diagnostics.append(
                CompileDiag(
                    stage=_stage_for_msg(default_stage, msg, sev),
                    severity=sev,
                    code=code,
                    message=msg,
                    is_cascade=bool(_CASCADE_RE.search(msg)),
                )
            )
            i += 1
            continue

        # 3. NVC multi-line error/fatal block: `** Error: msg` / `** Fatal: msg`
        mn = _NVC_START_RE.match(stripped)
        if mn:
            sev = mn.group(1).lower()
            msg = mn.group(2).strip()
            diag = CompileDiag(
                stage=_stage_for_msg(default_stage, msg, sev),
                severity=sev,
                message=msg,
                is_cascade=bool(_CASCADE_RE.search(msg)),
            )
            j = i + 1
            last_src_num: int | None = None
            while j < n:
                nxt_raw = lines[j]
                nxt = strip_sim_prefix(nxt_raw.strip())
                if not nxt:
                    break
                if _NVC_START_RE.match(nxt) or _GHDL_LOC_RE.match(nxt) or _QUESTA_LOC_RE.match(nxt):
                    break
                ml = _NVC_LOC_RE.match(nxt)
                if ml:
                    diag.file = ml.group(1).strip()
                    diag.line = int(ml.group(2))
                    if ml.group(3):
                        diag.col = int(ml.group(3))
                    j += 1
                    continue
                ms = _NVC_SRC_LINE_RE.match(nxt_raw)
                if ms:
                    last_src_num = int(ms.group(1))
                    j += 1
                    continue
                mc = _NVC_PIPE_CARET_RE.match(nxt_raw)
                if mc:
                    spaces, carets, trailing = mc.group(1), mc.group(2), mc.group(3).strip()
                    if diag.line is not None and last_src_num == diag.line:
                        if diag.col is None:
                            diag.col = len(spaces) + 1
                        diag.span = max(diag.span, len(carets))
                        if trailing and trailing.lower() != "error occurred here":
                            if trailing not in diag.notes:
                                diag.notes.append(trailing)
                    elif trailing and trailing not in diag.notes:
                        diag.notes.append(trailing)
                    j += 1
                    continue
                mnote = _NVC_NOTE_RE.match(nxt)
                if mnote:
                    note_txt = mnote.group(1).strip()
                    if note_txt and note_txt not in diag.notes:
                        diag.notes.append(note_txt)
                    j += 1
                    continue
                if nxt.startswith("|"):
                    trailing = nxt[1:].strip()
                    if (
                        trailing
                        and trailing.lower() != "error occurred here"
                        and not _CARET_ONLY_RE.match(trailing)
                        and trailing not in diag.notes
                    ):
                        diag.notes.append(trailing)
                    j += 1
                    continue
                if nxt == "...":
                    j += 1
                    continue
                break
            diagnostics.append(diag)
            i = j
            continue

        # 4. Forkline inline diagnostic: `file.vhd:line[:col]: error[E_...]: msg`
        mfi = _FORKLINE_INLINE_RE.match(stripped)
        if mfi:
            fpath = mfi.group(1).strip()
            lineno = int(mfi.group(2))
            col = int(mfi.group(3)) if mfi.group(3) else None
            sev = mfi.group(4).lower()
            code = mfi.group(5).strip()
            msg = mfi.group(6).strip()
            diagnostics.append(
                CompileDiag(
                    stage=_stage_for_msg(default_stage, msg, sev),
                    severity=sev,
                    code=code,
                    message=msg,
                    file=fpath,
                    line=lineno,
                    col=col,
                    is_cascade=bool(_CASCADE_RE.search(msg)),
                )
            )
            i += 1
            continue

        # 5. GHDL diagnostic: `file.vhd:line[:col]:error: msg`
        mg = _GHDL_LOC_RE.match(stripped)
        if mg:
            fpath = mg.group(1).strip()
            lineno = int(mg.group(2))
            col = int(mg.group(3)) if mg.group(3) else None
            sev = mg.group(4).lower()
            msg = mg.group(5).strip()
            diag = CompileDiag(
                stage=_stage_for_msg(default_stage, msg, sev),
                severity=sev,
                message=msg,
                file=fpath,
                line=lineno,
                col=col,
                is_cascade=bool(_CASCADE_RE.search(msg)),
            )
            j = i + 1
            while j < n:
                nxt = strip_sim_prefix(lines[j].strip())
                if not nxt:
                    break
                if _FORKLINE_INLINE_RE.match(nxt) or _GHDL_LOC_RE.match(nxt) or _NVC_START_RE.match(nxt):
                    break
                mgn = _GHDL_NOTE_RE.match(nxt)
                if mgn:
                    note_txt = mgn.group(1).strip()
                    if note_txt and note_txt not in diag.notes:
                        diag.notes.append(note_txt)
                    j += 1
                    continue
                if j <= i + 2 and (j == i + 1 or _CARET_ONLY_RE.match(nxt)):
                    if _CARET_ONLY_RE.match(nxt):
                        diag.span = max(diag.span, len(nxt.strip()))
                    j += 1
                    continue
                break
            diagnostics.append(diag)
            i = j
            continue

        # 6. GHDL/NVC fileless tool error
        mgt = _GHDL_TOOL_RE.match(stripped)
        if mgt:
            sev = mgt.group(2).lower()
            msg = mgt.group(3).strip()
            diagnostics.append(
                CompileDiag(
                    stage=_stage_for_msg(default_stage, msg, sev),
                    severity=sev,
                    message=msg,
                    is_cascade=bool(_CASCADE_RE.search(msg)),
                )
            )
            i += 1
            continue

        # 7. Forkline error: `error[E_...]: msg` + optional `--> file:line:col`
        mf = _FORKLINE_ERR_RE.match(stripped)
        if mf:
            code = mf.group(1)
            msg = f"[{code}] {mf.group(2).strip()}" if code else mf.group(2).strip()
            diag = CompileDiag(
                stage=_stage_for_msg(default_stage, msg, "error"),
                severity="error",
                code=code.strip() if code else None,
                message=msg,
                is_cascade=bool(_CASCADE_RE.search(msg)),
            )
            if i + 1 < n:
                mloc = _FORKLINE_LOC_RE.match(lines[i + 1].strip())
                if mloc:
                    diag.file = mloc.group(1).strip()
                    diag.line = int(mloc.group(2))
                    diag.col = int(mloc.group(3))
                    i += 1
            diagnostics.append(diag)
            i += 1
            continue

        # 7. Simulator panic / internal crash (Forkline Rust panic, abort, segfault)
        mrp = _RUST_PANIC_RE.match(stripped)
        if mrp:
            fpath, lineno, colno, tail_msg = mrp.group(1), int(mrp.group(2)), int(mrp.group(3)), mrp.group(4).strip()
            if not tail_msg:
                k = i + 1
                while k < n:
                    nxt = strip_sim_prefix(lines[k].strip())
                    if not nxt:
                        k += 1
                        continue
                    if not _IGNORE_FALLBACK_RE.match(nxt) and not _RUST_PANIC_RE.match(nxt):
                        tail_msg = nxt
                        i = k
                    break
            pmsg = f"simulator panic: {tail_msg}" if tail_msg else "simulator panic"
            diagnostics.append(
                CompileDiag(
                    stage="sim_crash",
                    severity="fatal",
                    message=pmsg,
                    file=fpath,
                    line=lineno,
                    col=colno,
                    notes=["simulator internal crash (not a VHDL error)"],
                )
            )
            i += 1
            continue

        mrpo = _RUST_PANIC_OLD_RE.match(stripped)
        if mrpo:
            tail_msg, fpath, lineno, colno = mrpo.group(1).strip(), mrpo.group(2), int(mrpo.group(3)), int(mrpo.group(4))
            diagnostics.append(
                CompileDiag(
                    stage="sim_crash",
                    severity="fatal",
                    message=f"simulator panic: {tail_msg}" if tail_msg else "simulator panic",
                    file=fpath,
                    line=lineno,
                    col=colno,
                    notes=["simulator internal crash (not a VHDL error)"],
                )
            )
            i += 1
            continue

        if _SIM_CRASH_RE.search(stripped):
            diagnostics.append(
                CompileDiag(
                    stage="sim_crash",
                    severity="fatal",
                    message=stripped,
                    notes=["simulator internal crash (not a VHDL error)"],
                )
            )
            i += 1
            continue

        i += 1

    # Fallback when raw_log contains tool failure text but no standard compiler diagnostic matched.
    if not diagnostics and (raw_log or "").strip():
        fallback_line = ""
        for raw in reversed(lines):
            s = strip_sim_prefix(raw.strip())
            if not s or _CARET_ONLY_RE.match(s) or _CMD_HDR_RE.match(s):
                continue
            if _ELAB_CACHE_HDR_RE.match(s) or _IGNORE_FALLBACK_RE.match(s):
                continue
            fallback_line = s
            break
        if not fallback_line:
            for raw in lines:
                s = strip_sim_prefix(raw.strip())
                if s and not _CARET_ONLY_RE.match(s) and not _IGNORE_FALLBACK_RE.match(s):
                    fallback_line = s
                    break
        if fallback_line:
            diagnostics.append(
                CompileDiag(
                    stage="tool" if default_stage == "tool" else default_stage,
                    severity="error",
                    message=fallback_line,
                )
            )

    # Deduplicate while preserving order
    deduped: list[CompileDiag] = []
    seen_keys: set[tuple[Any, ...]] = set()
    for d in diagnostics:
        key = (d.stage, (d.file or "").lower(), d.line, d.col, d.message)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        deduped.append(d)

    # Compute overall report stage from primary error if available
    rep_stage = default_stage
    primary_list = [d for d in deduped if not d.is_cascade] or deduped
    if primary_list:
        rep_stage = primary_list[0].stage

    report = CompileReport(
        stage=rep_stage,
        sim=sim,
        command=cmd,
        diagnostics=deduped,
        total_errors=len(deduped),
        cascade_count=sum(1 for d in deduped if d.is_cascade),
        compile_log=compile_log,
    )
    if enrich and report.diagnostics:
        enrich_diagnostics(report, sources=sources, search_root=search_root)
    return report
