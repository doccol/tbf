"""Optional OSVVM and VUnit adapters. Core src must not name those libraries."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _tbf_cli_util import sim_home

ROOT = Path(__file__).resolve().parents[1]


def _find_osvvm() -> Path:
    env = os.environ.get("TBF_OSVVM_DIR")
    if env:
        return Path(env)
    try:
        import vunit
    except ImportError:
        return Path("/nonexistent-osvvm")
    return Path(vunit.__file__).resolve().parent / "vhdl" / "osvvm"


OSVVM = _find_osvvm()

OSVVM_ORDER = [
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
]

TBF_CORE = [
    ROOT / "src" / "tbf_ctrl_pkg.vhd",
    ROOT / "src" / "tbf_pkg.vhd",
    ROOT / "src" / "tbf_rand_pkg.vhd",
]


def _osvvm_ready() -> bool:
    return OSVVM.is_dir() and all((OSVVM / name).is_file() for name in OSVVM_ORDER)


def _vunit_ready() -> bool:
    for name in ("vunit", "vunit_hdl"):
        try:
            __import__(name)
        except ImportError:
            continue
        else:
            return True
    return False


def _nvc_ready() -> bool:
    return shutil.which("nvc") is not None or (Path.home() / ".local" / "bin" / "nvc").is_file()


def _run_vunit(cwd: Path, output: Path, *patterns: str) -> subprocess.CompletedProcess:
    cwd.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["HOME"] = sim_home()
    env["VUNIT_SIMULATOR"] = "nvc"
    cmd = [
        sys.executable,
        str(ROOT / "adapters" / "run_vunit.py"),
        "--output-path",
        str(output),
        *patterns,
    ]
    return subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True)


def _summary_files(*roots: Path) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        if not root.exists():
            continue
        candidates = root.rglob("tbf_summary.json") if root.is_dir() else [root]
        for path in candidates:
            if not path.is_file():
                continue
            key = path.resolve()
            if key in seen:
                continue
            seen.add(key)
            found.append(path)
    return found


def _is_failing_summary(data: dict) -> bool:
    totals = data.get("totals")
    failures = totals.get("failures") if isinstance(totals, dict) else None
    listed = data.get("failures")
    nonempty = isinstance(listed, list) and len(listed) > 0
    return (isinstance(failures, int) and failures >= 1) or nonempty


def _is_passing_summary(data: dict) -> bool:
    totals = data.get("totals")
    failures = totals.get("failures") if isinstance(totals, dict) else None
    listed = data.get("failures")
    nonempty = isinstance(listed, list) and len(listed) > 0
    return failures == 0 and not nonempty


def _run(cmd: list[str], cwd: Path, env: dict | None = None) -> subprocess.CompletedProcess:
    merged = os.environ.copy()
    merged["HOME"] = sim_home()
    if env:
        merged.update(env)
    return subprocess.run(cmd, cwd=cwd, env=merged, text=True, capture_output=True)


def _nvc() -> str:
    path = shutil.which("nvc")
    if path:
        return path
    fallback = str(Path.home() / ".local" / "bin" / "nvc")
    if Path(fallback).is_file():
        return fallback
    return "nvc"


def _compile_osvvm(sim: str, work: Path) -> None:
    nvc = _nvc()
    for name in OSVVM_ORDER:
        src = str(OSVVM / name)
        if sim == "nvc":
            cmd = [nvc, "--std=2008", "--map=osvvm:osvvm", "--map=tbf:tbf", "--work=osvvm:osvvm", "-a", src]
        else:
            cmd = ["ghdl", "-a", "--std=08", "--work=osvvm", src]
        proc = _run(cmd, work)
        assert proc.returncode == 0, proc.stdout + proc.stderr
    units = TBF_CORE + [
        ROOT / "adapters" / "tbf_osvvm_pkg.vhd",
        ROOT / "adapters" / "examples" / "tb_tbf_osvvm.vhd",
    ]
    for src in units:
        lib = "work" if src.name.startswith("tb_") else "tbf"
        if sim == "nvc":
            cmd = [nvc, "--std=2008", "--map=osvvm:osvvm", "--map=tbf:tbf", f"--work={lib}:{lib}", "-a", str(src)]
        else:
            cmd = ["ghdl", "-a", "--std=08", f"--work={lib}", "-P.", str(src)]
        proc = _run(cmd, work)
        assert proc.returncode == 0, f"{src.name}\n" + proc.stdout + proc.stderr


def _elab_run(sim: str, work: Path, generic: str) -> subprocess.CompletedProcess:
    nvc = _nvc()
    if sim == "nvc":
        elab = _run(
            [nvc, "--std=2008", "--map=osvvm:osvvm", "--map=tbf:tbf", "--work=work:work",
             "-e", "tb_tbf_osvvm", "-g", generic],
            work,
        )
        assert elab.returncode == 0, elab.stdout + elab.stderr
        return _run(
            [nvc, "--map=osvvm:osvvm", "--map=tbf:tbf", "--work=work:work", "-r", "tb_tbf_osvvm"],
            work,
        )
    elab = _run(["ghdl", "-e", "--std=08", "-P.", "tb_tbf_osvvm"], work)
    assert elab.returncode == 0, elab.stdout + elab.stderr
    return _run(["ghdl", "-r", "--std=08", "-g" + generic, "tb_tbf_osvvm"], work)


def test_src_has_no_osvvm_or_vunit():
    src = ROOT / "src"
    for path in src.glob("*.vhd"):
        text = path.read_text(errors="replace").lower()
        assert "library osvvm" not in text, path.name
        assert "use osvvm." not in text, path.name
        assert "vunit_lib" not in text, path.name


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_osvvm_adapter(sim, tmp_path):
    if not _osvvm_ready():
        pytest.skip("OSVVM sources are not installed")
    if sim == "ghdl" and shutil.which("ghdl") is None:
        pytest.skip("ghdl is not on PATH")
    if sim == "nvc" and shutil.which("nvc") is None and not (Path.home() / ".local" / "bin" / "nvc").is_file():
        pytest.skip("nvc is not on PATH")
    _compile_osvvm(sim, tmp_path)
    passed = _elab_run(sim, tmp_path, "g_FAIL=0")
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert "TBF FAIL" not in passed.stdout
    summary = (tmp_path / "tbf_summary.json").read_text()
    assert "osvvm_point" in summary
    failed = _elab_run(sim, tmp_path, "g_FAIL=1")
    assert failed.returncode != 0, failed.stdout + failed.stderr
    blob = failed.stdout + failed.stderr
    assert "TBF FAIL" in blob
    assert "osvvm_alerts" in blob


def test_vunit_adapter(tmp_path):
    if not _vunit_ready():
        pytest.skip("VUnit (vunit/vunit_hdl) is not importable")
    if not _nvc_ready():
        pytest.skip("nvc is not on PATH (the VUnit script runs on NVC)")
    cwd = tmp_path / "vunit_cwd"
    output = tmp_path / "vu"
    proc = _run_vunit(cwd, output)
    blob = proc.stdout + proc.stderr
    plain = re.sub(r"\x1b\[[0-9;]*m", "", blob)
    assert "pass 1 of 2" in plain, plain
    assert "fail 1 of 2" in plain, plain
    assert proc.returncode != 0, plain

    # tbf_write_summary opens tbf_summary.json in the simulator cwd. VUnit's
    # NVC interface does not chdir into test_output, so a combined run keeps
    # only the later case. Search that tree, then re-run a missing case alone.
    loaded = [json.loads(path.read_text(encoding="utf-8")) for path in _summary_files(output, cwd)]
    for case, want_fail in (("pass", False), ("fail", True)):
        if want_fail and any(_is_failing_summary(data) for data in loaded):
            continue
        if not want_fail and any(_is_passing_summary(data) for data in loaded):
            continue
        case_cwd = tmp_path / f"cwd_{case}"
        case_out = tmp_path / f"vu_{case}"
        case_proc = _run_vunit(case_cwd, case_out, f"*.{case}")
        case_blob = case_proc.stdout + case_proc.stderr
        case_loaded = [json.loads(path.read_text(encoding="utf-8")) for path in _summary_files(case_out, case_cwd)]
        assert case_loaded, f"no tbf_summary.json for {case}\n" + case_blob
        loaded.extend(case_loaded)
        if want_fail:
            assert case_proc.returncode != 0, case_blob
            assert any(_is_failing_summary(data) for data in case_loaded), case_loaded
        else:
            assert case_proc.returncode == 0, case_blob
            assert any(_is_passing_summary(data) for data in case_loaded), case_loaded

    for data in loaded:
        assert data.get("schema_version") == 2, data
    assert any(_is_passing_summary(data) for data in loaded), loaded
    assert any(_is_failing_summary(data) for data in loaded), loaded
