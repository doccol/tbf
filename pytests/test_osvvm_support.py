"""Tests for optional OSVVM library discovery, cached build, and auto-injection."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tbf.osvvm import find_osvvm_dir, osvvm_sources, uses_osvvm
from tbf.workspace import WorkspaceConfig

REPO = Path(__file__).resolve().parents[1]


def _have(sim: str) -> bool:
    return shutil.which(sim) is not None


def _write_mock_osvvm(osvvm_dir: Path) -> None:
    osvvm_dir.mkdir(parents=True, exist_ok=True)
    (osvvm_dir / "NamePkg.vhd").write_text(
        "package NamePkg is\n"
        "  constant c_OSVVM_MAGIC : integer := 42;\n"
        "end package NamePkg;\n",
        encoding="utf-8",
    )
    (osvvm_dir / "OsvvmGlobalPkg.vhd").write_text(
        "use work.NamePkg.all;\n"
        "package OsvvmGlobalPkg is\n"
        "  constant c_OSVVM_SUM : integer := c_OSVVM_MAGIC + 1;\n"
        "end package OsvvmGlobalPkg;\n",
        encoding="utf-8",
    )
    # Vendor stub that must be skipped when VendorCovApiPkg.vhd is present
    (osvvm_dir / "VendorCovApiPkg.vhd").write_text(
        "package VendorCovApiPkg is\n"
        "  constant c_VENDOR_API : integer := 1;\n"
        "end package VendorCovApiPkg;\n",
        encoding="utf-8",
    )
    (osvvm_dir / "VendorCovApiPkg_Aldec.vhd").write_text("INVALID_SYNTAX;\n", encoding="utf-8")
    (osvvm_dir / "tb_ignore.vhd").write_text("INVALID_TB_SYNTAX;\n", encoding="utf-8")


def test_osvvm_discovery_ordering_and_detection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ov_dir = tmp_path / "custom_osvvm"
    _write_mock_osvvm(ov_dir)
    monkeypatch.setenv("TBF_OSVVM_DIR", str(ov_dir))
    assert find_osvvm_dir() == ov_dir.resolve()

    ordered = [p.name for p in osvvm_sources(ov_dir)]
    assert ordered == ["NamePkg.vhd", "OsvvmGlobalPkg.vhd", "VendorCovApiPkg.vhd"]

    monkeypatch.delenv("TBF_OSVVM_DIR", raising=False)
    ws_cfg = WorkspaceConfig(root=tmp_path, osvvm_dir="custom_osvvm")
    assert find_osvvm_dir(ws_cfg) == ov_dir.resolve()

    tb = tmp_path / "tb_ex.vhd"
    tb.write_text("-- library osvvm;\nlibrary ieee;\n", encoding="utf-8")
    assert uses_osvvm([tb]) is False
    tb.write_text("library osvvm;\nuse osvvm.NamePkg.all;\n", encoding="utf-8")
    assert uses_osvvm([tb]) is True


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_osvvm_auto_compile_cache_and_missing_hint(sim: str, tmp_path: Path) -> None:
    if not _have(sim):
        pytest.skip(f"{sim} not available")

    ov_dir = tmp_path / "mock_osvvm"
    _write_mock_osvvm(ov_dir)

    tb = tmp_path / "tb_osvvm_mock.vhd"
    tb.write_text(
        "library ieee;\n"
        "use ieee.std_logic_1164.all;\n"
        "library tbf;\n"
        "use tbf.tbf_pkg.all;\n"
        "library osvvm;\n"
        "use osvvm.OsvvmGlobalPkg.all;\n"
        "entity tb_osvvm_mock is end entity;\n"
        "architecture sim of tb_osvvm_mock is\n"
        "begin\n"
        "  process begin\n"
        "    tbf_init(\"tb_osvvm_mock\");\n"
        "    tbf_test(\"osvvm_const\");\n"
        "    check_eq(c_OSVVM_SUM, 43, \"osvvm package visible\");\n"
        "    tbf_finish;\n"
        "    wait;\n"
        "  end process;\n"
        "end architecture;\n",
        encoding="utf-8",
    )

    base_env = dict(os.environ)
    base_env["PYTHONPATH"] = str(REPO / "py")
    base_env["TBF_PROJECT_ROOT"] = str(tmp_path)
    base_env.pop("TBF_OSVVM_DIR", None)
    base_env.pop("TBF_CONFIG_FILE", None)

    # Without OSVVM configured, failure surfaces TBF_OSVVM_DIR hint
    miss_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "tbf",
            "run",
            "tb_osvvm_mock",
            "--sim",
            sim,
            "--src",
            str(tb),
            "--workdir",
            str(tmp_path / "wd_miss"),
            "--format",
            "card",
        ],
        cwd=str(tmp_path),
        env=base_env,
        capture_output=True,
        text=True,
    )
    assert miss_proc.returncode == 2
    assert "TBF_OSVVM_DIR" in (miss_proc.stdout + miss_proc.stderr)

    # With TBF_OSVVM_DIR, first run caches library osvvm and second run reuses it cleanly
    ok_env = {**base_env, "TBF_OSVVM_DIR": str(ov_dir)}
    first = subprocess.run(
        [
            sys.executable,
            "-m",
            "tbf",
            "run",
            "tb_osvvm_mock",
            "--sim",
            sim,
            "--src",
            str(tb),
            "--workdir",
            str(tmp_path / "wd_hit1"),
        ],
        cwd=str(tmp_path),
        env=ok_env,
        capture_output=True,
        text=True,
    )
    assert first.returncode == 0, first.stdout + first.stderr
    assert "RESULT=PASS" in first.stdout
    cache_dirs = list((tmp_path / "build" / "tbf-cache" / sim).glob("osvvm-*"))
    assert len(cache_dirs) == 1 and (cache_dirs[0] / ".ok").is_file()

    second = subprocess.run(
        [
            sys.executable,
            "-m",
            "tbf",
            "run",
            "tb_osvvm_mock",
            "--sim",
            sim,
            "--src",
            str(tb),
            "--workdir",
            str(tmp_path / "wd_hit2"),
        ],
        cwd=str(tmp_path),
        env=ok_env,
        capture_output=True,
        text=True,
    )
    assert second.returncode == 0, second.stdout + second.stderr
    assert "cache=hit" in second.stdout


def test_osvvm_hardening_2019_multilib_doctor_and_cache_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from tbf.cache import CompileCacheError, ensure_ext_lib, ext_lib_key
    from tbf.cli import main

    ov_dir = tmp_path / "full_osvvm"
    _write_mock_osvvm(ov_dir)
    (ov_dir / "AlertLogPkg_body_2019.vhd").write_text("-- 2019\n", encoding="utf-8")
    (ov_dir / "AlertLogPkg_body_BVUL.vhd").write_text("-- BVUL\n", encoding="utf-8")

    ordered = [p.name for p in osvvm_sources(ov_dir)]
    assert "AlertLogPkg_body_2019.vhd" not in ordered
    assert "AlertLogPkg_body_BVUL.vhd" not in ordered

    multi_tb = tmp_path / "tb_multi.vhd"
    multi_tb.write_text("library ieee, osvvm;\nuse osvvm.NamePkg.all;\n", encoding="utf-8")
    assert uses_osvvm([multi_tb]) is True

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / ".tbf.yaml").write_text(f"osvvm_dir: {ov_dir}\n", encoding="utf-8")
    monkeypatch.delenv("TBF_OSVVM_DIR", raising=False)
    monkeypatch.chdir(proj)
    env_doc = subprocess.run(
        [sys.executable, "-m", "tbf", "env", "doctor", "--format", "json"],
        cwd=str(proj),
        env={**os.environ, "PYTHONPATH": str(REPO / "py")},
        capture_output=True,
        text=True,
    )
    assert env_doc.returncode == 0, env_doc.stderr
    doc = json.loads(env_doc.stdout)
    assert doc["osvvm"]["available"] is True
    assert Path(doc["osvvm"]["path"]).resolve() == ov_dir.resolve()

    if not _have("nvc"):
        return

    monkeypatch.setattr("tbf.cache.sim_version", lambda _s: "nvc-mock")
    ov_srcs = [str(p) for p in osvvm_sources(ov_dir)]
    key = ext_lib_key("nvc", "osvvm", ov_srcs)
    cache_root = tmp_path / "cache_root"
    dest = cache_root / "build" / "tbf-cache" / "nvc" / f"osvvm-{key[:16]}"
    (dest / "stale_junk").mkdir(parents=True)

    # 1. Incomplete dest must be moved aside cleanly and rebuilt
    out_dir = ensure_ext_lib("nvc", cache_root, "osvvm", ov_srcs)
    assert out_dir == dest
    assert (dest / ".ok").is_file()
    assert (dest / "osvvm" / "_NVC_LIB").is_file()

    # 2. Failed compile must clean up temporary build dir and leave no .tmp leak
    bad_src = tmp_path / "bad_pkg.vhd"
    bad_src.write_text("invalid vhdl syntax here;\n", encoding="utf-8")
    nvc_cache_parent = cache_root / "build" / "tbf-cache" / "nvc"
    with pytest.raises(CompileCacheError):
        ensure_ext_lib("nvc", cache_root, "badlib", [str(bad_src)])
    leaked_tmp = [p for p in nvc_cache_parent.iterdir() if p.name.endswith(".tmp")]
    assert leaked_tmp == []

