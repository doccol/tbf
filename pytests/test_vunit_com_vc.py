"""End-to-end tests for VUnit compliance Phases A, B (com_pkg), and C (VC shims)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf

ROOT = Path(__file__).resolve().parents[1]
SHIM = ROOT / "adapters" / "vunit_compat"


def _src_args() -> list[str]:
    args: list[str] = []
    for p in sorted(SHIM.glob("*.vhd")):
        args.extend(["--src", str(p)])
    return args


_PHASE_A_TB = """\
library ieee;
use ieee.std_logic_1164.all;

library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_phase_a is
  generic (runner_cfg : string := runner_cfg_default);
end entity tb_vunit_phase_a;

architecture sim of tb_vunit_phase_a is
begin
  main : process
    constant lg : logger_t := get_logger("phase_a");
  begin
    test_runner_setup(runner, runner_cfg);
    info(lg, "path=" & output_path(runner_cfg));
    check_passed("explicit pass");
    check_implication(true, true, "imp tt");
    check_implication(false, false, "imp ff");
    check_not_unknown('1', "bit known");
    check_not_unknown(std_logic_vector'(x"A5"), "slv known");
    check_equal(3.14, 3.1401, "real near", max_diff => 0.001);
    check_equal('A', 'A', "char eq");
    check_equal(bit'('1'), bit'('1'), "bit eq");
    check_equal(bit_vector'("1010"), bit_vector'("1010"), "bv eq");
    check_equal(active_python_runner(runner_cfg), false, "no py runner");
    test_runner_cleanup(runner);
    wait;
  end process main;
end architecture sim;
"""

_COM_AND_VC_TB = """\
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_axil_pkg.all;
use tbf.tbf_mem_pkg.all;
use tbf.tbf_axil_slave_pkg.all;

library vunit_lib;
context vunit_lib.vunit_context;
context vunit_lib.vunit_vc_context;

entity tb_vunit_com_vc is
  generic (runner_cfg : string := runner_cfg_default);
end entity tb_vunit_com_vc;

architecture sim of tb_vunit_com_vc is
  signal clk    : std_logic := '0';
  signal rst    : std_logic := '1';

  -- AXI-Stream loopback
  signal s_tvalid : std_logic;
  signal s_tready : std_logic;
  signal s_tdata  : std_logic_vector(15 downto 0);
  signal s_tlast  : std_logic;

  constant c_axis_m : axi_stream_master_t := new_axi_stream_master(16, "axis_m");
  constant c_axis_s : axi_stream_slave_t  := new_axi_stream_slave(16, "axis_s");

  -- AXI4-Lite bus_master -> tbf_axil_mem_slave
  signal w_m2s : t_tbf_axil_m2s := c_tbf_axil_idle;
  signal w_s2m : t_tbf_axil_s2m;
  constant c_bus : bus_master_t := new_bus_master(32, 32, "axil_m");
  shared variable v_mem : t_tbf_mem;
begin
  clk <= not clk after 5 ns;

  run_axi_stream_master(net, c_axis_m, clk, s_tvalid, s_tready, s_tdata, s_tlast);
  run_axi_stream_slave(net, c_axis_s, clk, s_tvalid, s_tready, s_tdata, s_tlast);

  run_axi_lite_master(net, c_bus, clk, w_m2s, w_s2m);
  tbf_axil_mem_slave(clk, rst, w_m2s, w_s2m, v_mem);

  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    v_mem.clear;
    v_mem.set_span(4096);
    v_mem.init_fill(x"00");

    rst <= '1';
    wait until rising_edge(clk);
    wait until rising_edge(clk);
    rst <= '0';
    wait until rising_edge(clk);

    while test_suite loop
      if run("axis_vc_loopback") then
        push_axi_stream(net, c_axis_m, x"1234", '0');
        push_axi_stream(net, c_axis_m, x"CAFE", '1');
        check_axi_stream(net, c_axis_s, x"1234", "beat0");
        check_axi_stream(net, c_axis_s, x"CAFE", "beat1");

      elsif run("bus_master_axil_vc") then
        write_bus(net, c_bus, 16#0010#, x"DEADBEEF");
        check_bus(net, c_bus, 16#0010#, x"DEADBEEF", "axil_vc_rd");
      end if;
    end loop;

    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 1 ms);
end architecture sim;
"""


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_phase_a_extras(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    tb = tmp_path / "tb_vunit_phase_a.vhd"
    tb.write_text(_PHASE_A_TB, encoding="utf-8")
    work = tmp_path / "work"
    proc = run_tbf(
        ["run", "tb_vunit_phase_a", "--sim", sim, "--workdir", str(work), *_src_args(), "--src", str(tb)]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    data = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] == 10


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_com_and_vc_end_to_end(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    tb = tmp_path / "tb_vunit_com_vc.vhd"
    tb.write_text(_COM_AND_VC_TB, encoding="utf-8")
    work = tmp_path / "work"
    proc = run_tbf(
        ["run", "tb_vunit_com_vc", "--sim", sim, "--workdir", str(work), *_src_args(), "--src", str(tb)]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    data = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] == 3


_ENTITY_VC_AND_MEM_TB = """\
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_axil_pkg.all;
use tbf.tbf_mem_pkg.all;
use tbf.tbf_axil_slave_pkg.all;

library vunit_lib;
context vunit_lib.vunit_context;
context vunit_lib.vunit_vc_context;
context vunit_lib.data_types_context;

entity tb_vunit_entity_vc_mem is
  generic (
    runner_cfg : string := runner_cfg_default;
    g_MISS_EXP : natural := 0
  );
end entity tb_vunit_entity_vc_mem;

architecture sim of tb_vunit_entity_vc_mem is
  signal clk      : std_logic := '0';
  signal rst      : std_logic := '1';
  signal s_tvalid : std_logic;
  signal s_tready : std_logic;
  signal s_tdata  : std_logic_vector(15 downto 0);
  signal s_tlast  : std_logic;

  constant c_axis_m : axi_stream_master_t := new_axi_stream_master(16, "ent_axis_m");
  constant c_axis_s : axi_stream_slave_t  := new_axi_stream_slave(16, "ent_axis_s");

  signal awaddr  : std_logic_vector(31 downto 0);
  signal awvalid : std_logic;
  signal awready : std_logic;
  signal wdata   : std_logic_vector(31 downto 0);
  signal wstrb   : std_logic_vector(3 downto 0);
  signal wvalid  : std_logic;
  signal wready  : std_logic;
  signal bresp   : std_logic_vector(1 downto 0);
  signal bvalid  : std_logic;
  signal bready  : std_logic;
  signal araddr  : std_logic_vector(31 downto 0);
  signal arvalid : std_logic;
  signal arready : std_logic;
  signal rdata   : std_logic_vector(31 downto 0);
  signal rresp   : std_logic_vector(1 downto 0);
  signal rvalid  : std_logic;
  signal rready  : std_logic;

  signal w_m2s : t_tbf_axil_m2s := c_tbf_axil_idle;
  signal w_s2m : t_tbf_axil_s2m;
  constant c_bus : bus_master_t := new_bus_master(32, 32, "ent_axil_m");
  shared variable v_mem : t_tbf_mem;
begin
  clk <= not clk after 5 ns;

  u_axis_m : entity vunit_lib.axi_stream_master
    generic map (master => c_axis_m)
    port map (aclk => clk, tvalid => s_tvalid, tready => s_tready, tdata => s_tdata, tlast => s_tlast);

  u_axis_s : entity vunit_lib.axi_stream_slave
    generic map (slave => c_axis_s)
    port map (aclk => clk, tvalid => s_tvalid, tready => s_tready, tdata => s_tdata, tlast => s_tlast);

  u_axil_m : entity vunit_lib.axi_lite_master
    generic map (bus_handle => c_bus)
    port map (
      aclk => clk,
      awaddr => awaddr, awvalid => awvalid, awready => awready,
      wdata => wdata, wstrb => wstrb, wvalid => wvalid, wready => wready,
      bresp => bresp, bvalid => bvalid, bready => bready,
      araddr => araddr, arvalid => arvalid, arready => arready,
      rdata => rdata, rresp => rresp, rvalid => rvalid, rready => rready
    );

  w_m2s.awaddr  <= awaddr;
  w_m2s.awvalid <= awvalid;
  w_m2s.wdata   <= wdata;
  w_m2s.wstrb   <= wstrb;
  w_m2s.wvalid  <= wvalid;
  w_m2s.bready  <= bready;
  w_m2s.araddr  <= araddr;
  w_m2s.arvalid <= arvalid;
  w_m2s.rready  <= rready;
  awready <= w_s2m.awready;
  wready  <= w_s2m.wready;
  bresp   <= w_s2m.bresp;
  bvalid  <= w_s2m.bvalid;
  arready <= w_s2m.arready;
  rdata   <= w_s2m.rdata;
  rresp   <= w_s2m.rresp;
  rvalid  <= w_s2m.rvalid;

  tbf_axil_mem_slave(clk, rst, w_m2s, w_s2m, v_mem);

  main : process
    constant mem : memory_t := new_memory;
    variable buf : buffer_t;
    constant q   : queue_t := new_queue;
  begin
    test_runner_setup(runner, runner_cfg);
    v_mem.clear;
    v_mem.set_span(4096);
    v_mem.init_fill(x"00");

    rst <= '1';
    wait until rising_edge(clk);
    wait until rising_edge(clk);
    rst <= '0';
    wait until rising_edge(clk);

    while test_suite loop
      if run("entity_vcs_and_memory_pkg") then
        push(q, 123);
        check_equal(pop_integer(q), 123, "data_types_context queue");
        check_true(true, "check_true ok");
        check_false(false, "check_false ok");

        push_axi_stream(net, c_axis_m, x"BEEF", '1');
        check_axi_stream(net, c_axis_s, x"BEEF", "entity axis");

        write_bus(net, c_bus, 16#0040#, x"A5A55A5A");
        check_bus(net, c_bus, 16#0040#, x"A5A55A5A", "entity axil");

        buf := allocate(mem, 16, "buf0", alignment => 4);
        set_permissions(mem, base_address(buf), num_bytes(buf), read_and_write);
        set_expected_word(mem, base_address(buf), x"11223344");
        if g_MISS_EXP = 0 then
          write_word(mem, base_address(buf), x"11223344");
          check_equal(read_word(mem, base_address(buf), 4), std_logic_vector'(x"11223344"), "mem rd");
        end if;
        check_expected_was_written(mem);
      end if;
    end loop;

    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 1 ms);
end architecture sim;
"""


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_entity_vcs_and_memory_pkg(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    tb = tmp_path / "tb_vunit_entity_vc_mem.vhd"
    tb.write_text(_ENTITY_VC_AND_MEM_TB, encoding="utf-8")
    work = tmp_path / "work"
    proc = run_tbf(
        ["run", "tb_vunit_entity_vc_mem", "--sim", sim, "--workdir", str(work), "--src", str(tb)]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    data = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] >= 7


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_memory_pkg_missing_expected_write_fails(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    tb = tmp_path / "tb_vunit_entity_vc_mem.vhd"
    tb.write_text(_ENTITY_VC_AND_MEM_TB, encoding="utf-8")
    work = tmp_path / "work"
    proc = run_tbf(
        ["run", "tb_vunit_entity_vc_mem", "--sim", sim, "--workdir", str(work), "--src", str(tb), "-g", "g_MISS_EXP=1"]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode != 0, blob
    assert "was never written" in blob


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_vunit_runner_cfg_without_default(sim: str, tmp_path: Path) -> None:
    """A VUnit bench declaring `generic (runner_cfg : string)` runs without explicit -grunner_cfg=."""
    if not have(sim):
        pytest.skip(f"{sim} not available")
    tb = tmp_path / "tb_vunit_no_default_cfg.vhd"
    tb.write_text(
        "library ieee;\n"
        "use ieee.std_logic_1164.all;\n"
        "library vunit_lib;\n"
        "context vunit_lib.vunit_context;\n"
        "entity tb_vunit_no_default_cfg is\n"
        "  generic (runner_cfg : string);\n"
        "end entity tb_vunit_no_default_cfg;\n"
        "architecture sim of tb_vunit_no_default_cfg is\n"
        "begin\n"
        "  main : process\n"
        "  begin\n"
        "    test_runner_setup(runner, runner_cfg);\n"
        '    check_true(true, "auto runner_cfg");\n'
        "    test_runner_cleanup(runner);\n"
        "    wait;\n"
        "  end process main;\n"
        "end architecture sim;\n",
        encoding="utf-8",
    )
    work = tmp_path / "work"
    proc = run_tbf(
        ["run", "tb_vunit_no_default_cfg", "--sim", sim, "--workdir", str(work), "--src", str(tb)]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    data = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] == 1


