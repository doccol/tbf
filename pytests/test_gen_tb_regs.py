"""``tbf gen tb --regs`` writes a reset_defaults block from a regs YAML map.

The fixture checks do not need a simulator. One extra test compiles and runs
the generated bench on NVC or GHDL when one of those is installed. Questa is
not required.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf
from tbf.meta import MetaError, load_regs
from tbf.scaffold import parse_entity, render_tb

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "pytests" / "data" / "gen_tb_regs"
DUT = FIXTURE / "regs_slave.vhd"
YAML = FIXTURE / "regs_slave.regs.yaml"
DEMO = ROOT / "examples" / "regs" / "demo.regs.yaml"

_AXIL = """
library ieee;
use ieee.std_logic_1164.all;
entity axil_regs is
  port (
    s_axi_aclk    : in  std_logic;
    s_axi_aresetn : in  std_logic;
    s_axi_awaddr  : in  std_logic_vector(7 downto 0);
    s_axi_awvalid : in  std_logic;
    s_axi_awready : out std_logic;
    s_axi_wdata   : in  std_logic_vector(31 downto 0);
    s_axi_wvalid  : in  std_logic;
    s_axi_wready  : out std_logic;
    s_axi_bvalid  : out std_logic;
    s_axi_bready  : in  std_logic;
    s_axi_araddr  : in  std_logic_vector(7 downto 0);
    s_axi_arvalid : in  std_logic;
    s_axi_arready : out std_logic;
    s_axi_rdata   : out std_logic_vector(31 downto 0);
    s_axi_rvalid  : out std_logic;
    s_axi_rready  : in  std_logic
  );
end entity axil_regs;
architecture rtl of axil_regs is
begin
end architecture rtl;
"""

_PLAIN = """
library ieee;
use ieee.std_logic_1164.all;
entity plain_pin is
  port (
    clk : in  std_logic;
    rst : in  std_logic;
    q   : out std_logic
  );
end entity plain_pin;
architecture rtl of plain_pin is
begin
  q <= '0';
end architecture rtl;
"""


def _block(text: str) -> str:
    head, _, rest = text.partition('tbf_run("reset_defaults")')
    assert rest, head
    body, _, _tail = rest.partition('tbf_run("sample")')
    return body


def _linux_sim() -> str | None:
    if have("nvc"):
        return "nvc"
    if have("ghdl"):
        return "ghdl"
    return None


def test_gen_tb_regs_emits_reset_defaults(tmp_path: Path) -> None:
    rmap = load_regs(YAML)
    assert {reg.name: reg.reset for reg in rmap.registers} == {
        "CTRL": 0x11,
        "STATUS": 0xA5,
        "DATA": 0x100,
        "SCRATCH": 0x5,
        "FLAGS": 0x80000000,
        "COUNT": 0,
    }
    proc = run_tbf(["gen", "tb", str(DUT), "--regs", str(YAML), "--out", str(tmp_path)])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    text = (tmp_path / "tb_regs_slave.vhd").read_text(encoding="utf-8")
    assert text.index('tbf_run("reset_defaults")') < text.index('tbf_run("sample")')
    block = _block(text)
    assert "tbf_reset(w_rst, w_clk, 4, '1');" in block
    assert 'tbf_wb_expect(w_clk, w_M2s, w_S2m, 16#00#, 17, what => "CTRL");' in block
    assert 'tbf_wb_expect(w_clk, w_M2s, w_S2m, 16#04#, 165, what => "STATUS");' in block
    assert 'tbf_wb_expect(w_clk, w_M2s, w_S2m, 16#08#, 256, what => "DATA");' in block
    assert 'tbf_wb_expect(w_clk, w_M2s, w_S2m, 16#10#, x"80000000", what => "FLAGS");' in block
    assert 'tbf_wb_expect(w_clk, w_M2s, w_S2m, 16#14#, 0, what => "COUNT");' in block
    assert 'what => "SCRATCH"' not in text
    assert "SCRATCH is write-only" in block
    assert 'tbf_run("sample")' in text


def test_gen_tb_regs_demo_yaml_expects_zero(tmp_path: Path) -> None:
    """The existing map has no reset keys, so every readable register expects 0."""
    rmap = load_regs(DEMO)
    assert [reg.reset for reg in rmap.registers] == [0, 0, 0]
    proc = run_tbf(["gen", "tb", str(DUT), "--regs", str(DEMO), "--out", str(tmp_path)])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    block = _block((tmp_path / "tb_regs_slave.vhd").read_text(encoding="utf-8"))
    assert 'tbf_wb_expect(w_clk, w_M2s, w_S2m, 16#00#, 0, what => "CTRL");' in block
    assert 'tbf_wb_expect(w_clk, w_M2s, w_S2m, 16#04#, 0, what => "STATUS");' in block
    assert 'tbf_wb_expect(w_clk, w_M2s, w_S2m, 16#08#, 0, what => "DATA");' in block


def test_gen_tb_without_regs_omits_reset_defaults(tmp_path: Path) -> None:
    proc = run_tbf(["gen", "tb", str(DUT), "--out", str(tmp_path)])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    text = (tmp_path / "tb_regs_slave.vhd").read_text(encoding="utf-8")
    assert "reset_defaults" not in text
    assert 'tbf_run("sample")' in text


def test_gen_tb_regs_axil_expects(tmp_path: Path) -> None:
    dut = tmp_path / "axil_regs.vhd"
    dut.write_text(_AXIL, encoding="utf-8")
    yaml = tmp_path / "axil_regs.regs.yaml"
    yaml.write_text(
        "name: axil_regs\nwidth: 32\nbus: axi4lite\nregisters:\n"
        "  - name: CTRL\n    addr: 0x00\n    access: rw\n    reset: 3\n"
        "  - name: WO\n    addr: 0x04\n    access: wo\n    reset: 1\n",
        encoding="utf-8",
    )
    out = tmp_path / "out"
    proc = run_tbf(["gen", "tb", str(dut), "--regs", str(yaml), "--out", str(out)])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    block = _block((out / "tb_axil_regs.vhd").read_text(encoding="utf-8"))
    assert "tbf_reset(w_s_axi_aresetn, w_s_axi_aclk, 4, '0');" in block
    assert 'tbf_axil_expect(w_s_axi_aclk, w_AxilM2s, w_AxilS2m, 16#00#, 3, what => "CTRL");' in block
    assert 'what => "WO"' not in block


def test_gen_tb_regs_rejects_a_dut_with_no_bus(tmp_path: Path) -> None:
    dut = tmp_path / "plain_pin.vhd"
    dut.write_text(_PLAIN, encoding="utf-8")
    proc = run_tbf(["gen", "tb", str(dut), "--regs", str(YAML), "--out", str(tmp_path)])
    assert proc.returncode == 2
    assert "Wishbone or AXI4-Lite" in proc.stderr
    assert not (tmp_path / "tb_plain_pin.vhd").is_file()


def test_gen_tb_regs_rejects_a_reset_that_does_not_fit(tmp_path: Path) -> None:
    yaml = tmp_path / "wide.regs.yaml"
    yaml.write_text(
        "name: wide\nwidth: 8\nregisters:\n"
        "  - name: CTRL\n    addr: 0\n    access: rw\n    reset: 256\n",
        encoding="utf-8",
    )
    with pytest.raises(MetaError, match="does not fit"):
        load_regs(yaml)
    proc = run_tbf(["gen", "tb", str(DUT), "--regs", str(yaml), "--out", str(tmp_path)])
    assert proc.returncode == 1
    assert "does not fit" in proc.stderr
    assert not (tmp_path / "tb_regs_slave.vhd").is_file()


def test_render_tb_matches_the_cli_on_the_fixture() -> None:
    entity = parse_entity(DUT.read_text(encoding="utf-8"))
    text = render_tb(entity, load_regs(YAML))
    assert 'tbf_run("reset_defaults")' in text
    assert 'what => "FLAGS"' in text


def test_gen_tb_regs_sim(tmp_path: Path) -> None:
    sim = _linux_sim()
    if sim is None:
        pytest.skip("nvc and ghdl are missing")
    proc = run_tbf(["gen", "tb", str(DUT), "--regs", str(YAML), "--out", str(tmp_path)])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    tb = tmp_path / "tb_regs_slave.vhd"
    work = tmp_path / "run"
    ran = run_tbf(
        [
            "run",
            "tb_regs_slave",
            "--sim",
            sim,
            "--workdir",
            str(work),
            "--src",
            str(DUT),
            "--src",
            str(tb),
        ]
    )
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert "tbf: PASS" in ran.stdout
