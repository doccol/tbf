"""Validation tests for root pyproject.toml and wheel/share fallback in tbf_lib_dir()."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

from tbf_cosim import sims

ROOT = Path(__file__).resolve().parents[1]


def test_root_pyproject_metadata_and_data_files() -> None:
    pyproject = ROOT / "pyproject.toml"
    assert pyproject.is_file()
    doc = tomllib.loads(pyproject.read_text(encoding="utf-8"))

    import tbf
    import tbf_cosim

    proj = doc["project"]
    assert proj["name"] == "tbf-vhdl"
    assert proj["version"] == "1.4.0"
    py_doc = tomllib.loads((ROOT / "py" / "pyproject.toml").read_text(encoding="utf-8"))
    assert py_doc["project"]["version"] == proj["version"]
    assert tbf.__version__ == proj["version"]
    assert tbf_cosim.__version__ == proj["version"]
    assert proj["scripts"]["tbf"] == "tbf._entry:main"
    assert proj["scripts"]["tbf-flow"] == "tbf_flow.cli:main"
    assert proj["scripts"]["tbf-mcp"] == "tbf.mcp_server:main"
    assert proj["entry-points"]["pytest11"]["tbf_cosim"] == "tbf_cosim.pytest_plugin"

    ts = doc["tool"]["setuptools"]
    assert ts["package-dir"] == {"": "py"}
    assert "tbf_vec" in ts["py-modules"]

    data_files = ts["data-files"]
    src_listed = set(data_files["share/tbf/src"])
    compat_listed = set(data_files["share/tbf/adapters/vunit_compat"])
    adapters_listed = set(data_files["share/tbf/adapters"])
    data_listed = set(data_files["share/tbf/data"])

    for rel in (*src_listed, *compat_listed, *adapters_listed, *data_listed):
        assert (ROOT / rel).is_file(), f"missing packaged data file: {rel}"

    disk_src = {f"src/{p.name}" for p in (ROOT / "src").glob("*.vhd")} | {"src/manifest.txt"}
    assert disk_src <= src_listed

    disk_compat = {f"adapters/vunit_compat/{p.name}" for p in (ROOT / "adapters" / "vunit_compat").glob("*.vhd")}
    assert disk_compat <= compat_listed

    disk_adapters = {f"adapters/{p.name}" for p in (ROOT / "adapters").glob("*.vhd")}
    assert disk_adapters <= adapters_listed

    disk_data = {f"data/{p.name}" for p in (ROOT / "data").iterdir() if p.is_file()}
    assert disk_data <= data_listed


def test_tbf_lib_dir_resolution_order(tmp_path: Path, monkeypatch) -> None:
    # 1. Explicit TBF_LIB_DIR takes precedence when valid
    env_lib = tmp_path / "env_lib"
    (env_lib / "src").mkdir(parents=True)
    (env_lib / "src" / "manifest.txt").write_text("src/tbf_pkg.vhd\n", encoding="utf-8")
    monkeypatch.setenv("TBF_LIB_DIR", str(env_lib))
    assert sims.tbf_lib_dir() == env_lib.resolve()

    # 2. Wheel data fallback (`sys.prefix/share/tbf`) when checkout has no src/manifest.txt
    monkeypatch.delenv("TBF_LIB_DIR", raising=False)
    fake_pkg_file = tmp_path / "site-packages" / "tbf_cosim" / "sims.py"
    fake_pkg_file.parent.mkdir(parents=True)
    fake_pkg_file.write_text("# stub\n", encoding="utf-8")
    monkeypatch.setattr(sims, "__file__", str(fake_pkg_file))

    share_lib = tmp_path / "venv" / "share" / "tbf"
    (share_lib / "src").mkdir(parents=True)
    (share_lib / "src" / "manifest.txt").write_text("src/tbf_pkg.vhd\n", encoding="utf-8")
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "venv"))
    assert sims.tbf_lib_dir() == share_lib.resolve()
