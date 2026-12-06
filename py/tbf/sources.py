"""Testbench extras taken from the ``case`` block in ``run.sh`` of the tbf directory.

Library packages come from ``src/manifest.txt``; this module returns only
the DUT and bench files listed as ``EXTRAS`` (or ``SOURCES``).
"""

from __future__ import annotations

import re
from pathlib import Path

from tbf_cosim.sims import repo_root, tbf_lib_dir

from .workspace import DagResolution, load_workspace_config, resolve_dag, scan_unit_file

__all__ = ["tb_dag", "tb_sources"]


def _case_body(text: str) -> str:
    match = re.search(r'case "\$TB" in\n(.*?)\nesac\n', text, re.DOTALL)
    if not match:
        return ""
    return match.group(1)


def _arm_sources(arm: str, tb: str) -> list[str]:
    rels: list[str] = []
    for raw in arm.splitlines()[1:]:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("SOURCES") or line.startswith("EXTRAS"):
            continue
        if line[0] in "\"'":
            line = line[1:]
            if line and line[-1] in "\"'":
                line = line[:-1]
        line = line.replace("${TB}", tb).replace("$TB", tb)
        if line.startswith("src/") or ".vhd" not in line:
            continue
        rels.append(line)
    return rels


def _named_arms(body: str) -> list[tuple[set[str], str]]:
    arms: list[tuple[str, str]] = []  # type: ignore[assignment]
    out: list[tuple[set[str], str]] = []
    for chunk in re.split(r"\n\s*;;\n", body):
        header_match = re.match(r"\s*([^)\n]+)\)\s*\n?(.*)\Z", chunk, re.DOTALL)
        if not header_match:
            continue
        header = header_match.group(1).strip()
        if header == "*":
            continue
        names = {part.strip().strip("\"'") for part in header.split("|")}
        out.append((names, chunk))
    return out


def _resolve_rel(root: Path, rel: str) -> Path:
    """``../tbf/x`` is inside the tbf dir, ``../<mod>/x`` is ``<project root>/lib/<mod>/x``."""
    if rel.startswith("../tbf/"):
        return (root / rel[len("../tbf/"):]).resolve()
    if rel.startswith("../"):
        return (repo_root() / "lib" / rel[3:]).resolve()
    return (root / rel).resolve()


def _run_sh_sources(tb: str, root: Path) -> list[str] | None:
    run_sh = root / "run.sh"
    if not run_sh.is_file():
        return None
    text = run_sh.read_text(encoding="utf-8")
    for names, arm in _named_arms(_case_body(text)):
        if tb in names:
            return [str(_resolve_rel(root, rel)) for rel in _arm_sources(arm, tb)]
    return None


def tb_dag(tb: str, *, start_cwd: Path | None = None, lib: Path | None = None) -> DagResolution:
    """Resolve ``tb`` (entity name or ``.vhd`` path) including custom libraries in ``.tbf.yaml``."""
    root = lib or tbf_lib_dir()
    ws = load_workspace_config(start_cwd)
    bc = ws.bench_config(tb)
    if ws.has_custom_sources or (bc is not None and (bc.sources or bc.exclude)):
        dag = resolve_dag(tb, start_cwd=start_cwd, cfg=ws)
        if dag.found:
            return dag
    if lib is None and not (tb.lower().endswith((".vhd", ".vhdl")) or "/" in tb or "\\" in tb):
        from_sh = _run_sh_sources(tb, root)
        if from_sh is not None:
            return DagResolution(top=tb, work_sources=from_sh, lib_sources=[], found=True)
        if not ws.has_custom_sources and not (bc is not None and (bc.sources or bc.exclude)) and ws.root.resolve() == root.resolve():
            ex = (root / "examples" / f"{tb}.vhd").resolve()
            if ex.is_file():
                uf = scan_unit_file(ex)
                tb_low = tb.lower()
                if tb_low in uf.entities and tb_low in uf.architectures_of and not uf.deps and not uf.comp_refs:
                    return DagResolution(top=tb, work_sources=[str(ex)], lib_sources=[], found=True)
    dag = resolve_dag(tb, start_cwd=start_cwd, cfg=ws)
    if dag.found:
        return dag
    fallback = str(_resolve_rel(root, f"examples/{tb}.vhd"))
    return DagResolution(top=tb, work_sources=[fallback], lib_sources=[], found=Path(fallback).is_file())


def tb_sources(tb: str, lib: Path | None = None) -> list[str]:
    """Non-``src/`` files for ``tb``, resolved via ``.tbf.yaml``, ``run.sh``, or auto-DAG.

    Unknown names fall back to ``examples/<tb>.vhd``. Library packages
    are not listed here; they come from ``src/manifest.txt``.
    """
    if lib is not None:
        from_sh = _run_sh_sources(tb, lib)
        if from_sh is not None:
            return from_sh
        return [str(_resolve_rel(lib, f"examples/{tb}.vhd"))]
    return tb_dag(tb).work_sources
