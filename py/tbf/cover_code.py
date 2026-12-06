"""NVC/fork code-coverage database merge, Cobertura XML, and HTML report helpers."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Sequence

from tbf_cosim.sims import get_sim

from tbf._common import emit_format, repo_root

__all__ = [
    "cmd_cover_code",
    "discover_cov_dbs",
    "discover_ncdbs",
    "export_cobertura",
    "html_report",
    "merge_ncdb",
    "parse_cobertura_summary",
]

_CODE_COVER_SIMS = frozenset({"nvc", "fork", "forkline"})


def _check_code_cover_sim(sim: str) -> str:
    adapter = get_sim(sim)
    if adapter.name not in _CODE_COVER_SIMS:
        raise ValueError(f"code coverage merge/export is only supported on nvc, fork, and forkline, got {sim!r}")
    if not adapter.available():
        raise RuntimeError(f"simulator {adapter.name} is not available ({adapter.binary})")
    return adapter.binary


def discover_cov_dbs(inputs: Sequence[str | Path], *, sim: str = "nvc") -> list[Path]:
    """Collect ``.ncdb`` (or ``.fcov.json`` on forkline) files from files and directories."""
    glob_pat = "*.fcov.json" if sim == "forkline" else "*.ncdb"
    found: list[Path] = []
    seen: set[Path] = set()
    for raw in inputs:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = (Path.cwd() / p).resolve()
        else:
            p = p.resolve()
        if p.is_file():
            if p not in seen:
                seen.add(p)
                found.append(p)
        elif p.is_dir():
            for child in sorted(c.resolve() for c in p.rglob(glob_pat) if c.is_file()):
                if child not in seen:
                    seen.add(child)
                    found.append(child)
        else:
            raise FileNotFoundError(f"coverage database not found: {raw}")
    return found


def discover_ncdbs(inputs: Sequence[str | Path]) -> list[Path]:
    """Collect NVC ``.ncdb`` files from explicit file paths and directories."""
    return discover_cov_dbs(inputs, sim="nvc")


def _run_cov_cmd(cmd: list[str], cwd: Path) -> None:
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        raise RuntimeError(f"{' '.join(cmd)} failed: {detail}")


def merge_ncdb(
    ncdbs: Sequence[Path],
    out_ncdb: Path,
    *,
    sim: str = "nvc",
    merge_mode: str = "union",
) -> Path:
    """Merge one or more coverage databases (``.ncdb`` or ``.fcov.json``) into ``out_ncdb``."""
    if not ncdbs:
        raise ValueError("at least one coverage database input is required")
    if merge_mode not in ("union", "intersect"):
        raise ValueError(f"unsupported merge_mode {merge_mode!r}")
    binary = _check_code_cover_sim(sim)
    dest = out_ncdb.resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    resolved_inputs = [Path(p).resolve() for p in ncdbs]
    in_place = dest in resolved_inputs
    target = dest.with_name(f".tmp.{os.getpid()}.{dest.name}") if in_place else dest
    if sim == "forkline":
        if merge_mode != "union":
            raise ValueError("forkline cov merge only supports merge_mode='union'")
        cmd = [
            binary,
            "cov",
            "merge",
            *[str(p) for p in resolved_inputs],
            "-o",
            str(target),
        ]
    else:
        cmd = [
            binary,
            "--cover-merge",
            f"--merge-mode={merge_mode}",
            "-o",
            str(target),
            *[str(p) for p in resolved_inputs],
        ]
    try:
        _run_cov_cmd(cmd, dest.parent)
        if in_place:
            os.replace(target, dest)
    except BaseException:
        if in_place and target.exists():
            try:
                target.unlink()
            except OSError:
                pass
        raise
    return dest


def export_cobertura(
    ncdb: Path,
    out_xml: Path,
    *,
    sim: str = "nvc",
    relative: Path | None = None,
) -> Path:
    """Export an NVC ``.ncdb`` or Forkline ``.fcov.json`` database to Cobertura XML."""
    binary = _check_code_cover_sim(sim)
    src = ncdb.resolve()
    if not src.is_file():
        raise FileNotFoundError(f"coverage database not found: {ncdb}")
    dest = out_xml.resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if sim == "forkline":
        cmd = [binary, "cov", "report", str(src), "--cobertura", str(dest)]
    else:
        cmd = [binary, "--cover-export", "--format=cobertura"]
        if relative is not None:
            cmd.append(f"--relative={Path(relative).resolve()}")
        cmd.extend(["-o", str(dest), str(src)])
    _run_cov_cmd(cmd, dest.parent)
    return dest


def html_report(
    ncdb: Path,
    out_dir: Path,
    *,
    sim: str = "nvc",
    exclude_file: Path | None = None,
    per_file: bool = False,
) -> Path:
    """Generate an NVC HTML coverage report directory from ``ncdb``."""
    binary = _check_code_cover_sim(sim)
    if sim == "forkline":
        raise ValueError("HTML coverage reports are only supported on nvc and fork")
    src = ncdb.resolve()
    if not src.is_file():
        raise FileNotFoundError(f"coverage database not found: {ncdb}")
    dest = out_dir.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    cmd = [binary, "--cover-report"]
    if exclude_file is not None:
        cmd.append(f"--exclude-file={Path(exclude_file).resolve()}")
    if per_file:
        cmd.append("--per-file")
    cmd.extend(["-o", str(dest), str(src)])
    _run_cov_cmd(cmd, dest)
    return dest


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def parse_cobertura_summary(xml_path: Path) -> dict[str, Any]:
    """Extract high-level line/branch rates and counts from Cobertura XML."""
    tree = ET.parse(xml_path)
    root = tree.getroot()
    lines_valid = _safe_int(root.attrib.get("lines-valid"))
    lines_covered = _safe_int(root.attrib.get("lines-covered"))
    branches_valid = _safe_int(root.attrib.get("branches-valid"))
    branches_covered = _safe_int(root.attrib.get("branches-covered"))
    if lines_valid == 0:
        line_elems = root.findall(".//class/lines/line")
        if line_elems:
            lines_valid = len(line_elems)
            lines_covered = sum(1 for el in line_elems if _safe_int(el.attrib.get("hits")) > 0)
    line_rate = _safe_float(
        root.attrib.get("line-rate"),
        (lines_covered / lines_valid) if lines_valid > 0 else 1.0,
    )
    branch_rate = _safe_float(
        root.attrib.get("branch-rate"),
        (branches_covered / branches_valid) if branches_valid > 0 else 1.0,
    )
    files = {
        el.attrib.get("filename") or el.attrib.get("name") or f"class_{idx}"
        for idx, el in enumerate(root.findall(".//class"))
    }
    return {
        "line_rate": round(line_rate, 6),
        "branch_rate": round(branch_rate, 6),
        "line_pct": round(line_rate * 100.0, 2),
        "branch_pct": round(branch_rate * 100.0, 2),
        "lines_covered": lines_covered,
        "lines_valid": lines_valid,
        "branches_covered": branches_covered,
        "branches_valid": branches_valid,
        "files": len(files),
    }


def _resolve_cover_sim(args: argparse.Namespace) -> str:
    explicit = getattr(args, "_sim_explicit", None)
    requested = str(explicit or getattr(args, "sim", "") or "")
    if explicit:
        return requested
    if requested in _CODE_COVER_SIMS:
        return requested
    for cand in ("nvc", "fork", "forkline"):
        try:
            if get_sim(cand).available():
                return cand
        except KeyError:
            continue
    return requested or "nvc"


def cmd_cover_code(args: argparse.Namespace) -> int:
    """Handle ``tbf verify cover --merge/--cobertura/--html`` operations."""
    inputs: list[str] = []
    raw_merge = getattr(args, "merge", None) or []
    raw_ncdb = getattr(args, "ncdb", None) or []
    inputs.extend(str(x) for x in raw_merge if x)
    inputs.extend(str(x) for x in raw_ncdb if x)
    if not inputs:
        print("tbf: cover: pass --merge <path...> or --ncdb <path>", file=sys.stderr)
        return 2

    sim_name = _resolve_cover_sim(args)
    try:
        _check_code_cover_sim(sim_name)
    except (ValueError, RuntimeError) as exc:
        print(f"tbf: cover: {exc}", file=sys.stderr)
        return 2
    try:
        dbs = discover_cov_dbs(inputs, sim=sim_name)
    except FileNotFoundError as exc:
        print(f"tbf: cover: {exc}", file=sys.stderr)
        return 2
    if not dbs:
        ext = ".fcov.json" if sim_name == "forkline" else ".ncdb"
        print(f"tbf: cover: no {ext} coverage databases found", file=sys.stderr)
        return 2

    merge_mode = str(getattr(args, "merge_mode", None) or "union")
    out_raw = getattr(args, "out", None) or getattr(args, "out_ncdb", None)
    cobertura_raw = getattr(args, "cobertura", None)
    html_raw = getattr(args, "html", None)
    exclude_raw = getattr(args, "exclude_file", None)
    relative_raw = getattr(args, "relative", None)
    per_file = bool(getattr(args, "per_file", False))
    default_ext = "fcov.json" if sim_name == "forkline" else "ncdb"

    try:
        _check_code_cover_sim(sim_name)
        if raw_merge or len(dbs) > 1 or out_raw:
            dest_db = (
                Path(out_raw)
                if out_raw
                else repo_root() / "build" / "tbf-cover" / sim_name / f"merged.{default_ext}"
            )
            active_db = merge_ncdb(dbs, dest_db, sim=sim_name, merge_mode=merge_mode)
        else:
            active_db = dbs[0]

        payload: dict[str, Any] = {
            "sim": sim_name,
            "inputs": [str(p) for p in dbs],
            "input_count": len(dbs),
            "merge_mode": merge_mode,
            "ncdb": str(active_db),
        }
        lines = [
            f"tbf: cover {len(dbs)} db -> {active_db} (sim={sim_name}, mode={merge_mode})"
        ]

        if cobertura_raw:
            xml_path = export_cobertura(
                active_db,
                Path(cobertura_raw),
                sim=sim_name,
                relative=Path(relative_raw) if relative_raw else None,
            )
            summary = parse_cobertura_summary(xml_path)
            payload["cobertura"] = str(xml_path)
            payload["summary"] = summary
            lines.append(
                f"cobertura={xml_path} lines={summary['lines_covered']}/{summary['lines_valid']} "
                f"({summary['line_pct']}%) branches={summary['branches_covered']}/{summary['branches_valid']} "
                f"({summary['branch_pct']}%) files={summary['files']}"
            )

        if html_raw:
            html_dir = html_report(
                active_db,
                Path(html_raw),
                sim=sim_name,
                exclude_file=Path(exclude_raw) if exclude_raw else None,
                per_file=per_file,
            )
            payload["html"] = str(html_dir)
            lines.append(f"html={html_dir}")
    except (ValueError, RuntimeError, FileNotFoundError, OSError, ET.ParseError) as exc:
        print(f"tbf: cover: {exc}", file=sys.stderr)
        return 2

    emit_format(getattr(args, "format", "human"), lines, payload)
    return 0
