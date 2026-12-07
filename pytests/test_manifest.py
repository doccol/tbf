"""All compile-order consumers read lib/tbf/src/manifest.txt."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import re
import subprocess
import tomllib
from pathlib import Path

from _tbf_cli_util import bash_posix, find_bash

from tbf_cosim.sims import (
    HAL_PLACEHOLDER,
    _HAL_BODIES,
    default_tbf_sources,
    read_manifest,
    tbf_lib_dir,
)

_LIB = Path(__file__).resolve().parents[1]
_MANIFEST = _LIB / "src" / "manifest.txt"
_READER = _LIB / "src" / "read_manifest.sh"
_RUN_SH = (_LIB / "run.sh").read_text(encoding="utf-8")
_RUN_ALL = (_LIB / "run_all.sh").read_text(encoding="utf-8")
_BAT = (_LIB / "questa" / "Run-TbfQuesta.bat").read_text(encoding="utf-8")
_PYPROJECT = _LIB / "py" / "pyproject.toml"
_LONG_SRC = re.compile(r"(?:src/tbf_\w+\.vhd\s*){8,}")
_LONG_BAT = re.compile(r"for %%F in \(tbf_ctrl_pkg tbf_pkg")



def test_manifest_lists_every_src_package_with_one_hal_body():
    text = _MANIFEST.read_text(encoding="utf-8")
    slots = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    assert slots.count(HAL_PLACEHOLDER) == 1
    rels = read_manifest(_LIB, hal="portable")
    assert HAL_PLACEHOLDER not in rels
    bodies = {Path(p).name for p in _HAL_BODIES.values()}
    on_disk = sorted(
        p.name for p in (_LIB / "src").glob("*.vhd") if p.name not in (bodies - {"tbf_hal_portable_body.vhd"})
    )
    assert on_disk == sorted(Path(r).name for r in rels)
    assert Path(rels[rels.index("src/tbf_hal_mem_pkg.vhd") + 1]).name == "tbf_hal_portable_body.vhd"
    nvc = read_manifest(_LIB, hal="nvc")
    assert "src/tbf_hal_nvc_body.vhd" in nvc
    assert "src/tbf_hal_portable_body.vhd" not in nvc


def test_default_tbf_sources_follow_the_manifest():
    expected = [str(_LIB / rel) for rel in read_manifest(_LIB, hal="portable") if (_LIB / rel).is_file()]
    assert default_tbf_sources(_LIB, hal="portable") == expected
    nvc_expected = [str(_LIB / rel) for rel in read_manifest(_LIB, hal="nvc") if (_LIB / rel).is_file()]
    assert default_tbf_sources(_LIB, hal="nvc") == nvc_expected


def test_manifest_consumers_agree():
    """sims.py, run.sh, run_all.sh and Run-TbfQuesta.bat all use the manifest."""
    assert 'read_manifest.sh' in _RUN_SH
    assert "tbf_read_manifest" in _RUN_SH
    assert _LONG_SRC.search(_RUN_SH) is None
    assert "TBF_MANIFEST_SRCS" in _RUN_SH

    assert "src/read_manifest.sh" in _RUN_ALL or "src/manifest.txt" in _RUN_ALL
    assert "tbf_read_manifest" in _RUN_ALL
    assert _LONG_SRC.search(_RUN_ALL) is None

    assert "manifest.txt" in _BAT
    assert "@HAL_BODY@" in _BAT
    assert "tbf_hal_portable_body" in _BAT
    assert _LONG_BAT.search(_BAT) is None
    # The bat iterates the manifest rather than a hardcoded name list.
    assert re.search(r"for /f .*manifest\.txt", _BAT, re.IGNORECASE)

    portable = read_manifest(_LIB, hal="portable")
    bash = find_bash()
    if bash:
        reader = bash_posix(_READER, bash)
        lib = bash_posix(_LIB, bash)
        script = (
            f'. "{reader}"\n'
            f'tbf_read_manifest "{lib}" "src/tbf_hal_portable_body.vhd" || exit 2\n'
            'printf "%s\\n" "${TBF_MANIFEST_SRCS[@]}"\n'
        )
        proc = subprocess.run([bash, "-c", script], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        got = [ln.strip().replace("\\", "/") for ln in proc.stdout.splitlines() if ln.strip()]
        assert got == portable, (got, portable)


def test_public_exports():
    # These facade names overlap submodule names (tbf.riggen, tbf.meta, ...).
    # A fresh interpreter is the documented ``from tbf import riggen`` path;
    # earlier tests in this process may already have bound the submodules.
    code = "\n".join([
        "from tbf import run, RunResult, riggen, meta, shrink, fuzz, fault, metamorphic",
        "from tbf_flow import flow, run_flows, run_board_flows, UdpPeer, FakePeer, FlowResult, to_llm, to_html",
        "assert callable(run) and callable(riggen) and callable(meta)",
        "assert callable(shrink) and callable(fuzz) and callable(fault) and callable(metamorphic)",
        "assert isinstance(RunResult, type) and isinstance(FlowResult, type)",
        "assert callable(flow) and callable(run_flows) and callable(run_board_flows)",
        "assert callable(to_llm) and callable(to_html)",
        "import tbf, tbf_flow",
        "assert 'run' in tbf.__all__ and 'flow' in tbf_flow.__all__",
    ])
    proc = subprocess.run(
        [__import__("sys").executable, "-c", code],
        cwd=str(repo_root()),
        capture_output=True,
        text=True,
        env={**__import__("os").environ, "PYTHONPATH": str(_LIB / "py")},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_pyproject_exposes_tbf_script_and_packages():
    data = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))
    scripts = data["project"]["scripts"]
    assert scripts["tbf"] == "tbf._entry:main"
    assert scripts["tbf-flow"] == "tbf_flow.cli:main"
    assert scripts["tbf-mcp"] == "tbf.mcp_server:main"
    include = data["tool"]["setuptools"]["packages"]["find"]["include"]
    joined = " ".join(include)
    assert "tbf" in joined and "tbf_cosim" in joined and "tbf_flow" in joined
    # Zero-install path stays documented and importable without a wheel.
    assert (tbf_lib_dir() / "py" / "tbf" / "cli.py").is_file()
