"""Run-TbfQuesta.bat stays in step with the tbf sources and run_all.sh."""

from __future__ import annotations

import re
from pathlib import Path

_LIB = Path(__file__).resolve().parents[1]
_BAT = (_LIB / "questa" / "Run-TbfQuesta.bat").read_text(encoding="utf-8")
_RUN_ALL = (_LIB / "run_all.sh").read_text(encoding="utf-8")
_USE = re.compile(r"^\s*use\s+(?:tbf|work)\.(\w+)\.all\s*;", re.IGNORECASE | re.MULTILINE)


def _bat_tbf_pkgs() -> list[str]:
    assert "manifest.txt" in _BAT
    assert "@HAL_BODY@" in _BAT
    assert "tbf_hal_portable_body" in _BAT
    assert "for %%F in (tbf_ctrl_pkg tbf_pkg" not in _BAT
    from tbf_cosim.sims import read_manifest, tbf_lib_dir
    return [Path(rel).stem for rel in read_manifest(tbf_lib_dir(), hal="portable")]


def _bat_work_files() -> list[str]:
    m = re.search(r"for %%F in \(([^)]*)\) do \(\s*\r?\n\s*echo === vcom -2008 -work work", _BAT)
    assert m, "work file loop not found"
    return [Path(p.replace("\\", "/")).stem for p in m.group(1).split()]


def _run_all_lists() -> tuple[list[str], list[tuple[str, str]]]:
    passes = re.search(r"^PASS=\(([^)]*)\)", _RUN_ALL, re.MULTILINE).group(1).split()
    fails_block = re.search(r"^FAILS=\((.*?)\)\s*$", _RUN_ALL, re.MULTILINE | re.DOTALL).group(1)
    fails = [tuple(s.split(":")[:2]) for s in re.findall(r'"([^"]+)"', fails_block)]
    m = re.search(r"^PASSG=\(([^)]*)\)", _RUN_ALL, re.MULTILINE)
    passg = [tuple(s.split(":")[:2]) for s in re.findall(r'"([^"]+)"', m.group(1))] if m else []
    return passes, fails, passg


def test_bat_compiles_every_tbf_package_in_dependency_order():
    pkgs = _bat_tbf_pkgs()
    # Questa always compiles the portable HAL body. The NVC VHPIDIRECT body
    # is selected only by the CLI / run.sh for fork NVC.
    on_disk = sorted(
        p.stem for p in (_LIB / "src").glob("*.vhd") if p.stem != "tbf_hal_nvc_body"
    )
    assert sorted(pkgs) == on_disk
    assert "tbf_hal_portable_body" in pkgs
    assert "tbf_hal_nvc_body" not in pkgs
    index = {name: i for i, name in enumerate(pkgs)}
    assert index["tbf_hal_pkg"] < index["tbf_hal_mem_pkg"] < index["tbf_hal_portable_body"]
    assert index["tbf_hal_portable_body"] < index["tbf_blob_pkg"]
    for name in pkgs:
        text = (_LIB / "src" / f"{name}.vhd").read_text(encoding="utf-8", errors="replace")
        for dep in _USE.findall(text):
            if dep in index:
                assert index[dep] < index[name], f"{dep} must come before {name}"


def test_bat_runs_every_run_all_case():
    passes, fails, passg = _run_all_lists()
    compiled = set(_bat_work_files())
    runs = re.findall(r"^call :RUN \S+ (\S+) (pass|fail)(.*)$", _BAT, re.MULTILINE)
    pass_runs = {tb for tb, kind, _ in runs if kind == "pass"}
    fail_runs = {(tb, g.strip()) for tb, kind, g in runs if kind == "fail"}
    for tb in passes:
        assert tb in compiled, f"{tb} not compiled by the bat"
        assert tb in pass_runs, f"{tb} has no pass run in the bat"
    pass_gen_runs = {(tb, g.strip()) for tb, kind, g in runs if kind == "pass"}
    for tb, gen in passg:
        assert any(t == tb and f'"-g{gen}"' in g for t, g in pass_gen_runs), f"{tb} {gen} has no pass run"
    for tb, gen in fails:
        assert any(t == tb and f'"-g{gen}"' in g for t, g in fail_runs), f"{tb} {gen} has no fail run"


def test_bat_runs_raw_assert_as_a_fail_case():
    # Judged by the Python runner in run_all.sh (CLI extras), not the FAILS list.
    compiled = set(_bat_work_files())
    assert "tb_tbf_raw_assert" in compiled
    runs = re.findall(r"^call :RUN \S+ (\S+) (pass|fail)(.*)$", _BAT, re.MULTILINE)
    assert any(tb == "tb_tbf_raw_assert" and kind == "fail" for tb, kind, _ in runs)
    assert "tb_tbf_raw_assert --allow-assert" in _RUN_ALL
    assert "foreign_assert" in _RUN_ALL


def test_bat_maps_a_local_ini_before_vlib():
    vmap_c = _BAT.find('vmap.exe" -c')
    vlib = _BAT.find('vlib.exe" tbf')
    assert 0 <= vmap_c < vlib
    assert "-modelsimini" not in _BAT.replace("Do not pass -modelsimini", "")


def test_bat_wires_osvvm_adapter():
    assert "tbf_osvvm_pkg.vhd" in _BAT and "tb_tbf_osvvm.vhd" in _BAT
    assert "TBF_OSVVM_DIR" in _BAT
    assert re.search(r"^\s*call :RUN tb_tbf_osvvm_pass tb_tbf_osvvm pass", _BAT, re.MULTILINE)
    assert re.search(r'call :RUN tb_tbf_osvvm_fail tb_tbf_osvvm fail "-gg_FAIL=1"', _BAT)
    assert "adapters=skipped" in _BAT and "skipped (" not in _BAT  # no ')' inside a block


def test_run_all_wires_adapters():
    assert "test_adapters.py" in _RUN_ALL


def test_run_retries_busy_node_locked_license():
    """A busy single-session license (another vsim on the machine) is retried, not judged."""
    run = _BAT[_BAT.index(":RUN\r\n") if ":RUN\r\n" in _BAT else _BAT.index(":RUN\n"):]
    assert ":RUN_TRY" in run
    assert 'findstr /C:"License checkout has been disallowed"' in run
    assert run.index(":RUN_TRY") < run.index("vsim.exe") < run.index("goto :RUN_TRY") < run.index('"%MATRIX%"')
