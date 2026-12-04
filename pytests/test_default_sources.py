"""default_tbf_sources lists every lib/tbf/src package, dependencies first."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import re
from pathlib import Path

from tbf_cosim.sims import default_tbf_sources, tbf_lib_dir, _HAL_BODIES

_REPO = repo_root()
_USE_TBF = re.compile(r"^\s*use\s+(?:tbf|work)\.(\w+)\.all\s*;", re.IGNORECASE | re.MULTILINE)


def test_default_sources_cover_every_src_package(monkeypatch):
    monkeypatch.chdir(_REPO)
    lib = tbf_lib_dir()
    src_dir = lib / "src"
    bodies = {Path(rel).name for rel in _HAL_BODIES.values()}
    names = [Path(p).name for p in default_tbf_sources(lib, hal="portable")]
    on_disk = sorted(p.name for p in src_dir.glob("*.vhd") if p.name not in (bodies - {"tbf_hal_portable_body.vhd"}))
    assert on_disk == sorted(names)
    assert "tbf_hal_portable_body.vhd" in names
    assert "tbf_hal_nvc_body.vhd" not in names
    nvc_names = [Path(p).name for p in default_tbf_sources(lib, hal="nvc")]
    assert "tbf_hal_nvc_body.vhd" in nvc_names
    assert "tbf_hal_portable_body.vhd" not in nvc_names
    src_pkgs = {p.stem for p in src_dir.glob("*.vhd")}
    index = {name: i for i, name in enumerate(names)}
    for name in names:
        text = (src_dir / name).read_text(encoding="utf-8", errors="replace")
        for dep in _USE_TBF.findall(text):
            dep_file = f"{dep}.vhd"
            if dep in src_pkgs and dep_file in index:
                assert index[dep_file] < index[name]


def test_hal_body_after_spec_and_mem():
    names = [Path(p).name for p in default_tbf_sources(hal="portable")]
    assert names.index("tbf_hal_pkg.vhd") < names.index("tbf_hal_mem_pkg.vhd")
    assert names.index("tbf_hal_mem_pkg.vhd") < names.index("tbf_hal_portable_body.vhd")
    assert names.index("tbf_hal_portable_body.vhd") < names.index("tbf_blob_pkg.vhd")
