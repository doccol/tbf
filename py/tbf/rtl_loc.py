"""Lightweight VHDL source locator for verification diagnostics and `--format llm` digests."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

__all__ = [
    "compact_path",
    "locate_entity_output_assignment",
    "locate_psl_assertions",
    "locate_signal",
    "read_source_line",
]

_PSL_ASSERT_RE = re.compile(r"--\s*psl\b.*?\bassert\b(.*)$", re.IGNORECASE)


def compact_path(raw: str | Path | None, base_cwd: Path | None = None) -> str:
    """Return a concise path string relative to ``base_cwd`` (or ``parent/name``)."""
    if not raw:
        return ""
    p = Path(str(raw))
    ref = (base_cwd or Path.cwd()).resolve()
    try:
        return p.resolve().relative_to(ref).as_posix()
    except (OSError, ValueError):
        return p.name if not p.parent.name else f"{p.parent.name}/{p.name}"


def read_source_line(path: str | Path | None, line: int | None, *, max_len: int = 120) -> str | None:
    """Read a 1-based line from ``path`` and format it as ``<line> | <stripped>``."""
    if not path or line is None:
        return None
    try:
        lno = int(line)
    except (TypeError, ValueError):
        return None
    if lno < 1:
        return None
    p = Path(str(path))
    if not p.is_file():
        return None
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    if lno > len(lines):
        return None
    formatted = f"{lno} | {lines[lno - 1].strip()}"
    if len(formatted) > max_len:
        return formatted[: max_len - 3] + "..."
    return formatted


def _unique_existing_files(sources: list[str] | None) -> list[Path]:
    out: list[Path] = []
    seen: set[str] = set()
    for raw in sources or []:
        if not raw:
            continue
        p = Path(str(raw))
        if not p.is_file():
            continue
        try:
            rp = str(p.resolve())
        except OSError:
            rp = str(p)
        if rp in seen:
            continue
        seen.add(rp)
        out.append(Path(rp))
    return out


def _strip_comment(line: str) -> str:
    return line.split("--", 1)[0]


def _read_lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _format_snippet(line_no: int, raw_line: str, max_len: int = 120) -> str:
    txt = f"{line_no} | {raw_line.strip()}"
    if len(txt) > max_len:
        return txt[: max_len - 3] + "..."
    return txt


def locate_signal(
    hier_path: str,
    sources: list[str] | None,
    *,
    base_cwd: Path | None = None,
) -> dict[str, Any] | None:
    """Resolve a hierarchical signal/register path (e.g. ``.tb.u.r_arm``) to ``file:line`` + snippet."""
    segs = [s for s in str(hier_path or "").strip().strip(".").split(".") if s]
    if not segs:
        return None
    leaf = segs[-1]
    inst_lbl = segs[-2] if len(segs) >= 2 else None
    parent_ent_hint = segs[0] if len(segs) == 2 else None

    files = _unique_existing_files(sources)
    if not files:
        return None

    file_texts: dict[Path, list[str]] = {p: _read_lines(p) for p in files}
    cleaned_blobs: dict[Path, str] = {
        p: "\n".join(_strip_comment(ln) for ln in lines) for p, lines in file_texts.items()
    }

    target_entity: str | None = parent_ent_hint
    if inst_lbl:
        inst_re = re.compile(
            rf"\b{re.escape(inst_lbl)}\s*:\s*(?:entity\s+\w+\.|component\s+)?([A-Za-z_]\w*)",
            re.IGNORECASE,
        )
        for p in files:
            m = inst_re.search(cleaned_blobs[p])
            if m:
                target_entity = m.group(1)
                break

    def _priority(p: Path) -> tuple[int, int]:
        blob = cleaned_blobs[p]
        if target_entity and re.search(
            rf"\b(?:entity\s+{re.escape(target_entity)}\s+is|architecture\s+\w+\s+of\s+{re.escape(target_entity)}\s+is)\b",
            blob,
            re.IGNORECASE,
        ):
            return (0, 0)
        stem_low = p.stem.lower()
        is_tb = stem_low.startswith("tb_") or stem_low.endswith("_tb")
        return (2 if is_tb else 1, 0)

    ordered = sorted(files, key=_priority)

    decl_re = re.compile(
        rf"\b(?:signal|variable|constant|alias)\s+[^:;]*\b{re.escape(leaf)}\b",
        re.IGNORECASE,
    )
    port_re = re.compile(
        rf"(?:^|[;(])\s*(?:[A-Za-z_]\w*\s*,\s*)*\b{re.escape(leaf)}\b"
        rf"(?:\s*,\s*[A-Za-z_]\w*)*\s*:\s*(?:in|out|inout|buffer|linkage)\b",
        re.IGNORECASE,
    )
    assign_re = re.compile(rf"\b{re.escape(leaf)}\s*<=", re.IGNORECASE)

    # Pass 1: declarations / ports
    for p in ordered:
        for idx, raw_ln in enumerate(file_texts[p], start=1):
            code = _strip_comment(raw_ln)
            if not code.strip():
                continue
            if decl_re.search(code) or port_re.search(code):
                return {
                    "file": str(p),
                    "display_file": compact_path(p, base_cwd),
                    "line": idx,
                    "snippet": _format_snippet(idx, raw_ln),
                }

    # Pass 2: assignments
    for p in ordered:
        for idx, raw_ln in enumerate(file_texts[p], start=1):
            code = _strip_comment(raw_ln)
            if not code.strip():
                continue
            if assign_re.search(code):
                return {
                    "file": str(p),
                    "display_file": compact_path(p, base_cwd),
                    "line": idx,
                    "snippet": _format_snippet(idx, raw_ln),
                }

    return None


def locate_psl_assertions(
    sources: list[str] | None,
    *,
    top: str | None = None,
    base_cwd: Path | None = None,
) -> list[dict[str, Any]]:
    """Find `-- psl ... assert ...` directives across ``sources`` (preferring ``top``)."""
    files = _unique_existing_files(sources)
    if not files:
        return []

    file_texts: dict[Path, list[str]] = {p: _read_lines(p) for p in files}
    if top:
        ent_re = re.compile(
            rf"\b(?:entity\s+{re.escape(top)}\s+is|architecture\s+\w+\s+of\s+{re.escape(top)}\s+is)\b",
            re.IGNORECASE,
        )
        ordered = sorted(
            files,
            key=lambda p: 0 if ent_re.search("\n".join(file_texts[p])) else 1,
        )
    else:
        ordered = files

    hits: list[dict[str, Any]] = []
    for p in ordered:
        for idx, raw_ln in enumerate(file_texts[p], start=1):
            m = _PSL_ASSERT_RE.search(raw_ln)
            if m:
                expr = m.group(1).strip().rstrip(";").strip()
                hits.append(
                    {
                        "file": str(p),
                        "display_file": compact_path(p, base_cwd),
                        "line": idx,
                        "property": expr,
                        "snippet": _format_snippet(idx, raw_ln),
                    }
                )
    return hits


def locate_entity_output_assignment(
    entity: str,
    ports: list[str] | None,
    sources: list[str] | None,
    *,
    base_cwd: Path | None = None,
) -> dict[str, Any] | None:
    """Find an output port's driving assignment (or declaration fallback) inside ``entity``."""
    ent = str(entity or "").strip()
    if not ent:
        return None
    files = _unique_existing_files(sources)
    if not files:
        return None

    arch_start_re = re.compile(rf"\barchitecture\s+\w+\s+of\s+{re.escape(ent)}\s+is\b", re.IGNORECASE)
    arch_end_re = re.compile(r"\bend\s+(?:architecture|rtl|behav|structural|sim)\b", re.IGNORECASE)
    ent_start_re = re.compile(rf"\bentity\s+{re.escape(ent)}\s+is\b", re.IGNORECASE)
    ent_end_re = re.compile(rf"\bend\s+(?:entity\b|{re.escape(ent)}\b)", re.IGNORECASE)

    port_list = [str(x).strip() for x in (ports or []) if str(x).strip()]

    # Search architecture bodies matching <entity>
    for p in files:
        lines = _read_lines(p)
        in_arch = False
        for idx, raw_ln in enumerate(lines, start=1):
            code = _strip_comment(raw_ln)
            if not in_arch:
                m_start = arch_start_re.search(code)
                if m_start is None:
                    continue
                in_arch = True
                scan = code[m_start.end() :]
            else:
                scan = code
            end_positions = [m.start() for rx in (arch_end_re, ent_start_re) if (m := rx.search(scan)) is not None]
            if end_positions:
                scan = scan[: min(end_positions)]
                end_after = True
            else:
                end_after = False
            if scan.strip():
                if port_list:
                    for port in port_list:
                        if re.search(rf"\b{re.escape(port)}\s*<=", scan, re.IGNORECASE):
                            return {
                                "file": str(p),
                                "display_file": compact_path(p, base_cwd),
                                "line": idx,
                                "port": port,
                                "snippet": _format_snippet(idx, raw_ln),
                            }
                else:
                    m_any = re.search(r"\b([A-Za-z_]\w*)\s*<=", scan)
                    if m_any:
                        return {
                            "file": str(p),
                            "display_file": compact_path(p, base_cwd),
                            "line": idx,
                            "port": m_any.group(1),
                            "snippet": _format_snippet(idx, raw_ln),
                        }
            if end_after:
                in_arch = False

    # Fallback: entity port declaration
    for p in files:
        lines = _read_lines(p)
        in_ent = False
        for idx, raw_ln in enumerate(lines, start=1):
            code = _strip_comment(raw_ln)
            if not in_ent:
                m_start = ent_start_re.search(code)
                if m_start is None:
                    continue
                in_ent = True
                scan = code[m_start.end() :]
            else:
                scan = code
            m_end = ent_end_re.search(scan)
            if m_end is not None:
                scan = scan[: m_end.start()]
                end_after = True
            else:
                end_after = False
            if scan.strip():
                for port in port_list:
                    if re.search(rf"\b{re.escape(port)}\b[^:;]*:(?!=)", scan, re.IGNORECASE):
                        return {
                            "file": str(p),
                            "display_file": compact_path(p, base_cwd),
                            "line": idx,
                            "port": port,
                            "snippet": _format_snippet(idx, raw_ln),
                        }
            if end_after:
                in_ent = False

    return None
