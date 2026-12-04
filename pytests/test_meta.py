"""L4.4: regs.yaml round-trip into VHDL and Python, then nvc analyse."""

from __future__ import annotations

import argparse
import runpy
import shutil
import subprocess
from pathlib import Path

import pytest

from tbf.meta import cmd_meta, generate_python, generate_vhdl, load_regs, parse_python_addrs, parse_vhdl_addrs

ROOT = Path(__file__).resolve().parents[1]
YAML = ROOT / "examples" / "regs" / "demo.regs.yaml"
EXPECT = {"CTRL": 0x00, "STATUS": 0x04, "DATA": 0x08}


def test_demo_yaml_round_trip() -> None:
    rmap = load_regs(YAML)
    assert rmap.name == "demo_regs"
    assert rmap.width == 32
    assert {reg.name: reg.addr for reg in rmap.registers} == EXPECT
    vhdl = generate_vhdl(rmap)
    python = generate_python(rmap)
    assert parse_vhdl_addrs(vhdl) == EXPECT
    assert parse_python_addrs(python) == EXPECT
    locs_start = python.index("LOCS = ")
    locs = {}
    for reg in rmap.registers:
        if reg.name not in EXPECT:
            continue
        assert reg.line > 0
        needle = f'"{reg.name}": ("{YAML.name}", {reg.line})'
        assert needle in python[locs_start:]
        locs[reg.name] = (YAML.name, reg.line)
        assert f"{YAML.name}:{reg.line}" in vhdl
    assert set(locs) == set(EXPECT)


@pytest.mark.skipif(shutil.which("nvc") is None, reason="nvc is missing")
def test_generated_vhdl_analyses(tmp_path: Path) -> None:
    rmap = load_regs(YAML)
    vhdl = tmp_path / "demo_regs_pkg.vhd"
    vhdl.write_text(generate_vhdl(rmap), encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    result = subprocess.run(
        ["nvc", "--std=2008", "-a", str(vhdl)],
        cwd=work,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_cli_writes_both(tmp_path: Path) -> None:
    args = argparse.Namespace(yaml=str(YAML), vhdl=None, python=None, outdir=str(tmp_path))
    assert cmd_meta(args) == 0
    vhdl = tmp_path / "demo_regs_regs_pkg.vhd"
    python = tmp_path / "demo_regs_regs.py"
    assert vhdl.is_file()
    assert python.is_file()
    module = runpy.run_path(str(python))
    assert module["CTRL"] == 0
    assert module["LOCS"]["CTRL"][0] == YAML.name
    assert module["REGS"]["STATUS"]["addr"] == 0x04
