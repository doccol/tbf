"""``tbf gen shadow`` writes an external-name sidecar and can simulate it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from _tbf_cli_util import REPO, have, run_tbf

DUT = """
library ieee;
use ieee.std_logic_1164.all;

entity toy_irq is
  port (
    clk   : in  std_logic;
    o_irq : out std_logic
  );
end entity toy_irq;

architecture rtl of toy_irq is
begin
  o_irq <= '0';
end architecture rtl;
""".lstrip()

LEGACY = """
library ieee;
use ieee.std_logic_1164.all;

entity tb_legacy is
end entity tb_legacy;

architecture sim of tb_legacy is
  signal clk : std_logic := '0';
  signal irq : std_logic;
begin
  clk <= not clk after 5 ns;
  u_dut : entity work.toy_irq
    port map (
      clk   => clk,
      o_irq => irq
    );
  process
  begin
    wait;
  end process;
end architecture sim;
""".lstrip()

CLK_EXT = "<< signal .tb_shadow.u_legacy.clk : std_logic >>"
IRQ_EXT = "<< signal .tb_shadow.u_legacy.u_dut.o_irq : std_logic >>"


def _write_fixture(directory: Path) -> tuple[Path, Path]:
    dut = directory / "toy_irq.vhd"
    legacy = directory / "tb_legacy.vhd"
    dut.write_text(DUT, encoding="utf-8")
    legacy.write_text(LEGACY, encoding="utf-8")
    return dut, legacy


def test_gen_shadow_help() -> None:
    shadow = run_tbf(["gen", "shadow", "--help"])
    assert shadow.returncode == 0, shadow.stderr
    text = shadow.stdout
    assert "tbf gen shadow" in text
    assert "legacy_tb.vhd" in text
    assert "--mon" in text
    assert "-o" in text
    assert "external name" in text.lower() or "<<" in text
    gen = run_tbf(["gen", "--help"])
    assert gen.returncode == 0, gen.stderr
    assert "shadow" in gen.stdout


def test_gen_shadow_external_name_sidecar(tmp_path: Path) -> None:
    _dut, legacy = _write_fixture(tmp_path)
    dest = tmp_path / "tb_shadow.vhd"
    proc = run_tbf(
        [
            "gen",
            "shadow",
            str(legacy),
            "-o",
            str(dest),
            "--mon",
            "forbid:no_irq:clk:u_dut.o_irq",
            "--hold",
            "100ns",
        ]
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert dest.is_file()
    assert REPO / "src" not in dest.resolve().parents
    text = dest.read_text(encoding="utf-8")
    assert "u_legacy : entity work.tb_legacy;" in text
    assert "wait for 100 ns;" in text
    assert CLK_EXT in text
    assert IRQ_EXT in text
    assert 'tbf_mon_forbid("no_irq"' in text
    assert "b_mon : block" in text
    assert ".tb_shadow.tb_shadow" not in text
    assert ".u_legacy.u_legacy" not in text

    absolute = run_tbf(
        [
            "gen",
            "shadow",
            str(legacy),
            "-o",
            str(tmp_path / "tb_abs.vhd"),
            "--mon",
            "forbid:irq_never:.tb_shadow.u_legacy.clk:.tb_shadow.u_legacy.u_dut.o_irq",
            "--top",
            "tb_shadow",
            "--force",
        ]
    )
    assert absolute.returncode == 0, absolute.stdout + absolute.stderr
    abs_text = (tmp_path / "tb_abs.vhd").read_text(encoding="utf-8")
    assert abs_text.count(IRQ_EXT) == 1
    assert ".tb_shadow.u_legacy.tb_shadow" not in abs_text


def test_gen_shadow_refuses_src_and_ports(tmp_path: Path) -> None:
    _dut, legacy = _write_fixture(tmp_path)
    banned = REPO / "src" / "tb_shadow_should_not_exist.vhd"
    assert not banned.exists()
    refused = run_tbf(
        [
            "gen",
            "shadow",
            str(legacy),
            "-o",
            str(banned),
            "--mon",
            "forbid:no_irq:clk:u_dut.o_irq",
        ]
    )
    assert refused.returncode != 0
    assert not banned.exists()
    assert "src/" in refused.stderr

    ported = tmp_path / "with_port.vhd"
    ported.write_text(
        "entity tb_ported is port (clk : in bit); end entity tb_ported;\n",
        encoding="utf-8",
    )
    bad = run_tbf(["gen", "shadow", str(ported), "-o", str(tmp_path / "nope.vhd")])
    assert bad.returncode != 0
    assert not (tmp_path / "nope.vhd").exists()
    assert "ports" in bad.stderr

    once = run_tbf(["gen", "shadow", str(legacy), "-o", str(tmp_path / "tb_shadow.vhd")])
    assert once.returncode == 0, once.stdout + once.stderr
    again = run_tbf(["gen", "shadow", str(legacy), "-o", str(tmp_path / "tb_shadow.vhd")])
    assert again.returncode != 0
    assert "overwrite" in again.stderr
    bare = (tmp_path / "tb_shadow.vhd").read_text(encoding="utf-8")
    assert "<<" not in bare
    assert "u_legacy : entity work.tb_legacy;" in bare


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_gen_shadow_simulates_one_monitor(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    dut, legacy = _write_fixture(tmp_path)
    shadow = tmp_path / "tb_shadow.vhd"
    gen = run_tbf(
        [
            "gen",
            "shadow",
            str(legacy),
            "-o",
            str(shadow),
            "--mon",
            "forbid:no_irq:clk:u_dut.o_irq",
            "--hold",
            "100 ns",
        ]
    )
    assert gen.returncode == 0, gen.stdout + gen.stderr
    assert IRQ_EXT in shadow.read_text(encoding="utf-8")
    work = tmp_path / f"w_{sim}"
    proc = run_tbf(
        [
            "run",
            "tb_shadow",
            "--sim",
            sim,
            "--workdir",
            str(work),
            "--src",
            str(dut),
            "--src",
            str(legacy),
            "--src",
            str(shadow),
        ]
    )
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0, output
    summary = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert summary["totals"]["failures"] == 0
    assert summary["totals"]["checks"] >= 1
    assert "name=no_irq" in output
    assert "trips=0" in output
