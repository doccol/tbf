"""Optional OSVVM library discovery and compile-order helpers."""

from __future__ import annotations

import importlib.util
import os
import re
from pathlib import Path
from typing import Any, Sequence

from tbf_cosim.sims import repo_root

__all__ = [
    "OSVVM_CORE_ORDER",
    "OSVVM_EXT_ORDER",
    "find_osvvm_dir",
    "osvvm_sources",
    "uses_osvvm",
]

OSVVM_CORE_ORDER: tuple[str, ...] = (
    "NamePkg.vhd",
    "OsvvmGlobalPkg.vhd",
    "TranscriptPkg.vhd",
    "TextUtilPkg.vhd",
    "VendorCovApiPkg.vhd",
    "ResolutionPkg.vhd",
    "MessageListPkg.vhd",
    "AlertLogPkg.vhd",
    "NameStorePkg.vhd",
    "SortListPkg_int.vhd",
    "RandomBasePkg.vhd",
    "RandomProcedurePkg.vhd",
    "RandomPkg.vhd",
    "CoveragePkg.vhd",
)

OSVVM_EXT_ORDER: tuple[str, ...] = (
    "ScoreboardGenericPkg.vhd",
    "ScoreboardPkg_slv.vhd",
    "ScoreboardPkg_int.vhd",
    "MemoryGenericPkg.vhd",
    "MemoryPkg.vhd",
    "ResizePkg.vhd",
    "IfElsePkg.vhd",
    "TbUtilPkg.vhd",
    "OsvvmContext.vhd",
)

_LIB_OSVVM_RE = re.compile(r"\blibrary\s+[^;]*\bosvvm\b[^;]*;", re.IGNORECASE)


def _has_vhdl(folder: Path) -> bool:
    if not folder.is_dir():
        return False
    return any(p.is_file() and p.suffix.lower() in (".vhd", ".vhdl") for p in folder.iterdir())


def _find_vunit_osvvm() -> Path | None:
    for pkg_name in ("vunit", "vunit_hdl"):
        try:
            spec = importlib.util.find_spec(pkg_name)
        except (ImportError, ValueError, AttributeError):
            spec = None
        if spec is None or not spec.origin:
            continue
        pkg_dir = Path(spec.origin).resolve().parent
        cand = pkg_dir / "vhdl" / "osvvm"
        if _has_vhdl(cand):
            return cand
    return None


def find_osvvm_dir(ws_cfg: Any | None = None, *, start_cwd: Path | None = None) -> Path | None:
    """Locate an installed OSVVM VHDL source directory if present.

    Search order:
    1. ``TBF_OSVVM_DIR`` environment variable
    2. ``ws_cfg.osvvm_dir`` from ``.tbf.yaml`` (``osvvm:`` / ``osvvm_dir:``)
    3. Bundled OSVVM shipped inside an installed ``vunit`` / ``vunit_hdl`` package
    4. Common sibling/vendor paths (``third_party/osvvm``, ``vendor/osvvm``, ``../osvvm``)
    """
    candidates: list[Path] = []
    env_dir = os.environ.get("TBF_OSVVM_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir).expanduser())

    ws_root = getattr(ws_cfg, "root", None) if ws_cfg is not None else None
    ws_root_path = Path(ws_root).resolve() if ws_root is not None else (start_cwd or Path.cwd()).resolve()

    cfg_osvvm = getattr(ws_cfg, "osvvm_dir", None) if ws_cfg is not None else None
    if cfg_osvvm:
        p = Path(str(cfg_osvvm)).expanduser()
        if not p.is_absolute():
            p = ws_root_path / p
        candidates.append(p)

    vu_osvvm = _find_vunit_osvvm()
    if vu_osvvm is not None:
        candidates.append(vu_osvvm)

    candidates.extend(
        [
            ws_root_path / "third_party" / "osvvm",
            ws_root_path / "vendor" / "osvvm",
            ws_root_path / "osvvm",
            ws_root_path.parent / "osvvm",
            repo_root().parent / "osvvm",
        ]
    )

    seen: set[Path] = set()
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            resolved = cand
        if resolved in seen:
            continue
        seen.add(resolved)
        if _has_vhdl(resolved):
            return resolved
        src_sub = resolved / "src"
        if _has_vhdl(src_sub):
            return src_sub
    return None


def osvvm_sources(osvvm_dir: Path) -> list[Path]:
    """Return OSVVM ``.vhd`` files sorted in compile-dependency order."""
    if not osvvm_dir.is_dir():
        return []
    raw_files = sorted(
        p.resolve()
        for p in osvvm_dir.iterdir()
        if p.is_file() and p.suffix.lower() in (".vhd", ".vhdl")
    )
    if not raw_files:
        return []

    by_lower: dict[str, Path] = {p.name.lower(): p for p in raw_files}
    has_vendor_default = "vendorcovapipkg.vhd" in by_lower

    filtered: list[Path] = []
    for p in raw_files:
        low = p.name.lower()
        if low.startswith("tb_") or low.endswith("_tb.vhd") or low.endswith("_tb.vhdl"):
            continue
        if "2019" in low or low == "alertlogpkg_body_bvul.vhd":
            continue
        if has_vendor_default and low.startswith("vendorcovapipkg_") and low != "vendorcovapipkg.vhd":
            continue
        filtered.append(p)

    order_rank = {name.lower(): idx for idx, name in enumerate((*OSVVM_CORE_ORDER, *OSVVM_EXT_ORDER))}
    ctx_rank = len(order_rank) + 100

    def _key(path: Path) -> tuple[int, str]:
        low = path.name.lower()
        if low in order_rank:
            # Keep OsvvmContext last so all extension packages precede it
            if low == "osvvmcontext.vhd":
                return (ctx_rank, low)
            return (order_rank[low], low)
        return (len(order_rank), low)

    return sorted(filtered, key=_key)


def uses_osvvm(sources: Sequence[str | Path]) -> bool:
    """True when any source declares ``library osvvm;`` outside comments."""
    for item in sources:
        path = Path(item)
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        cleaned = re.sub(r"--[^\n]*", "", text)
        if _LIB_OSVVM_RE.search(cleaned):
            return True
    return False
