"""Tests for Tier-0 legacy runner, lazy auto-init, flat-pin Wishbone, AXI4-Lite BFM,
``tbf gen tb`` protocol samples, .tbf.yaml workspace DAG discovery, and
tbf_run.cfg sub-test filtering/isolation.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import first_sim, have, run_summary, run_tbf, sim_params
from tbf.legacy import is_legacy_bench, parse_legacy_transcript
from tbf.scaffold import parse_entity, render_tb
from tbf_cosim.sims import tbf_lib_dir


# ---------------------------------------------------------------------------
# 1. Transcript parser unit tests (GHDL, NVC, Questa, VHDL-93 stop banners)
# ---------------------------------------------------------------------------


def test_parse_legacy_transcript_ghdl_error_and_warning() -> None:
    transcript = (
        "tb_alu.vhd:18:5:@20ns:(assertion note): reset released\n"
        "tb_alu.vhd:24:5:@40ns:(assertion warning): slow ready\n"
        "tb_alu.vhd:31:5:@65ns:(assertion error): sum mismatch got 7 exp 8\n"
    )
    rc, res = parse_legacy_transcript(transcript, rc=1, tb="tb_alu")
    assert rc == 1
    assert res["warnings"] == 1
    assert len(res["failures"]) == 1
    fail = res["failures"][0]
    assert fail["t_ns"] == 65
    assert fail["what"] == "tb_alu.vhd:31"
    assert "sum mismatch got 7 exp 8" in fail["actual"]


def test_parse_legacy_transcript_nvc_and_questa_formats() -> None:
    nvc_txt = (
        "** Warning: minor glitch\n"
        "   15 ns+0, Process :tb_nvc:p_stim, File /tmp/tb_nvc.vhd, Line 19\n"
        "** Error: fifo underflow\n"
        "   120 ns+1, Process :tb_nvc:p_chk, File /tmp/tb_nvc.vhd, Line 44\n"
    )
    rc_nvc, res_nvc = parse_legacy_transcript(nvc_txt, rc=1, tb="tb_nvc")
    assert rc_nvc == 1
    assert res_nvc["warnings"] == 1
    assert len(res_nvc["failures"]) == 1
    assert res_nvc["failures"][0]["t_ns"] == 120
    assert res_nvc["failures"][0]["what"] == "tb_nvc.vhd:44"
    assert "fifo underflow" in res_nvc["failures"][0]["actual"]

    questa_txt = (
        "# ** Error: crc mismatch\n"
        "#    Time: 2500 ns  Iteration: 0  Instance: /tb_q File: tb_q.vhd Line: 88\n"
    )
    rc_q, res_q = parse_legacy_transcript(questa_txt, rc=1, tb="tb_q")
    assert rc_q == 1
    assert len(res_q["failures"]) == 1
    assert res_q["failures"][0]["t_ns"] == 2500
    assert res_q["failures"][0]["what"] == "tb_q.vhd:88"
    assert "crc mismatch" in res_q["failures"][0]["actual"]


def test_parse_legacy_transcript_vhdl93_benign_stop_banner() -> None:
    vhdl93_txt = (
        "tb_old.vhd:55:5:@500ns:(assertion failure): End of simulation\n"
        "ghdl:error: assertion failed\n"
    )
    rc, res = parse_legacy_transcript(vhdl93_txt, rc=1, tb="tb_old")
    assert rc == 0
    assert res["failures"] == []


# Whole-message banners. A longer report that only contains one of these
# phrases must stay a failure.
_BENIGN_FINISH_BANNERS = (
    "End of simulation",
    "End of simulation.",
    "end of sim",
    "simulation finished",
    "Simulation completed",
    "sim done",
    "sim ended",
    "test completed",
    "test finished",
    "testbench passed",
    "all tests passed",
    "all test passed",
)

_EMBEDDED_FINISH_FAILURES = (
    "crc check failed after test completed",
    "expected 5 got 3; previous test passed",
    "mismatch after all tests passed",
    "status error once test finished",
    "did not reach end of simulation",
    "simulation finished with errors",
)


def _severity_failure_transcript(style: str, message: str) -> str:
    """GHDL, NVC, and Questa transcripts for one severity-failure report."""
    if style == "ghdl":
        return (
            f"tb_old.vhd:55:5:@500ns:(assertion failure): {message}\n"
            "ghdl:error: assertion failed\n"
            "ghdl:error: simulation failed\n"
        )
    if style == "nvc":
        return (
            f"** Failure: 500ns+0: {message}\n"
            "   Process :tb_old:_p0 at /tmp/tb_old.vhd:55\n"
        )
    if style == "questa":
        return (
            f"# ** Failure: {message}\n"
            "#    Time: 500 ns  Iteration: 0  Instance: /tb_old File: tb_old.vhd Line: 55\n"
        )
    raise AssertionError(style)


@pytest.mark.parametrize("style", ["ghdl", "nvc", "questa"])
@pytest.mark.parametrize("message", _EMBEDDED_FINISH_FAILURES)
def test_parse_legacy_transcript_embedded_finish_words_are_not_benign(style: str, message: str) -> None:
    rc, res = parse_legacy_transcript(_severity_failure_transcript(style, message), rc=1, tb="tb_old")
    assert rc != 0
    assert res["failures"]
    blob = " ".join((f.get("actual", "") + " " + f.get("msg", "")) for f in res["failures"])
    assert message in blob


@pytest.mark.parametrize("style", ["ghdl", "nvc", "questa"])
@pytest.mark.parametrize("message", _BENIGN_FINISH_BANNERS)
def test_parse_legacy_transcript_vhdl93_benign_banners_still_pass(style: str, message: str) -> None:
    rc, res = parse_legacy_transcript(_severity_failure_transcript(style, message), rc=1, tb="tb_old")
    assert rc == 0, (style, message, res["failures"])
    assert res["failures"] == []


# ---------------------------------------------------------------------------
# 2. End-to-end Tier-0 legacy plain VHDL testbenches
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("sim", sim_params())
def test_tier0_legacy_plain_vhdl_pass_fail_vhdl93_stoptime_and_memo(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")

    # (a) Passing VHDL-2008 plain bench with zero tbf imports
    tb_pass = tmp_path / "tb_plain_pass.vhd"
    tb_pass.write_text(
        """
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity tb_plain_pass is
end entity;

architecture sim of tb_plain_pass is
  signal a, b, y : unsigned(7 downto 0) := (others => '0');
begin
  y <= a + b;
  process
  begin
    a <= to_unsigned(12, 8);
    b <= to_unsigned(30, 8);
    wait for 10 ns;
    assert y = to_unsigned(42, 8) report "adder broken" severity error;
    finish;
    wait;
  end process;
end architecture;
""".lstrip(),
        encoding="utf-8",
    )
    assert is_legacy_bench([str(tb_pass)]) is True
    w_pass = tmp_path / "w_pass"
    proc = run_tbf(["run", "tb_plain_pass", "--sim", sim, "--src", str(tb_pass), "--workdir", str(w_pass), "--memo"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    summary = json.loads((w_pass / "tbf_summary.json").read_text(encoding="utf-8"))
    assert summary["legacy"] is True
    assert summary["totals"]["failures"] == 0

    # Memo hit on second run of the legacy bench
    w_pass2 = tmp_path / "w_pass2"
    proc_hit = run_tbf(["run", "tb_plain_pass", "--sim", sim, "--src", str(tb_pass), "--workdir", str(w_pass2), "--memo"])
    assert proc_hit.returncode == 0, proc_hit.stdout + proc_hit.stderr
    summary2 = json.loads((w_pass2 / "tbf_summary.json").read_text(encoding="utf-8"))
    assert summary2.get("cache") == "memo" or "cache=memo" in (proc_hit.stdout + proc_hit.stderr)

    # (b) Legacy VHDL-93 bench stopping with `assert false report "End of simulation" severity failure;`
    tb_v93 = tmp_path / "tb_plain_v93.vhd"
    tb_v93.write_text(
        """
library ieee;
use ieee.std_logic_1164.all;

entity tb_plain_v93 is
end entity;

architecture sim of tb_plain_v93 is
  signal s : std_logic := '0';
begin
  process
  begin
    s <= '1';
    wait for 20 ns;
    assert s = '1' report "bad bit" severity error;
    assert false report "End of simulation" severity failure;
    wait;
  end process;
end architecture;
""".lstrip(),
        encoding="utf-8",
    )
    w_v93 = tmp_path / "w_v93"
    proc_v93 = run_tbf(["run", "tb_plain_v93", "--sim", sim, "--src", str(tb_v93), "--workdir", str(w_v93)])
    assert proc_v93.returncode == 0, proc_v93.stdout + proc_v93.stderr
    sum_v93 = json.loads((w_v93 / "tbf_summary.json").read_text(encoding="utf-8"))
    assert sum_v93["totals"]["failures"] == 0

    # (c) Failing plain bench captures file, line, timestamp, and message
    tb_fail = tmp_path / "tb_plain_fail.vhd"
    tb_fail.write_text(
        """
library ieee;
use ieee.std_logic_1164.all;
use std.env.all;

entity tb_plain_fail is
end entity;

architecture sim of tb_plain_fail is
begin
  process
  begin
    wait for 35 ns;
    assert false report "bad_alu_sum" severity error;
    finish;
    wait;
  end process;
end architecture;
""".lstrip(),
        encoding="utf-8",
    )
    w_fail = tmp_path / "w_fail"
    proc_fail = run_tbf(
        ["run", "tb_plain_fail", "--sim", sim, "--src", str(tb_fail), "--workdir", str(w_fail), "--format", "llm"]
    )
    assert proc_fail.returncode != 0
    assert "bad_alu_sum" in proc_fail.stdout
    sum_fail = json.loads((w_fail / "tbf_summary.json").read_text(encoding="utf-8"))
    assert sum_fail["totals"]["failures"] >= 1
    assert any("bad_alu_sum" in (f.get("actual", "") + f.get("msg", "")) for f in sum_fail["failures"])

    # (d) Free-running clock legacy bench bounded by --stop-time
    tb_free = tmp_path / "tb_plain_free.vhd"
    tb_free.write_text(
        """
library ieee;
use ieee.std_logic_1164.all;

entity tb_plain_free is
end entity;

architecture sim of tb_plain_free is
  signal clk : std_logic := '0';
begin
  clk <= not clk after 5 ns;
end architecture;
""".lstrip(),
        encoding="utf-8",
    )
    w_free = tmp_path / "w_free"
    proc_free = run_tbf(
        ["run", "tb_plain_free", "--sim", sim, "--src", str(tb_free), "--workdir", str(w_free), "--stop-time", "50ns"]
    )
    assert proc_free.returncode == 0, proc_free.stdout + proc_free.stderr


# ---------------------------------------------------------------------------
# 3. Tier-1 Lazy Auto-Initialization + VUnit adapter summary hook
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("sim", sim_params())
def test_lazy_auto_init_without_tbf_init(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")

    tb = tmp_path / "tb_lazy_init.vhd"
    tb.write_text(
        """
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;

entity tb_lazy_init is
end entity;

architecture sim of tb_lazy_init is
  signal s : std_logic_vector(7 downto 0) := x"A5";
begin
  process
  begin
    wait for 10 ns;
    check_eq(s, std_logic_vector'(x"A5"), "byte check");
    check_true(true, "sanity");
    tbf_finish;
  end process;
end architecture;
""".lstrip(),
        encoding="utf-8",
    )
    w = tmp_path / "w_lazy"
    proc = run_tbf(["run", "tb_lazy_init", "--sim", sim, "--src", str(tb), "--workdir", str(w)])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    summary = json.loads((w / "tbf_summary.json").read_text(encoding="utf-8"))
    assert summary["suite"] == "tb_lazy_init"
    assert summary["totals"]["checks"] == 2
    assert summary["totals"]["failures"] == 0


# ---------------------------------------------------------------------------
# 4. Flat-pin Wishbone overloads & AXI4-Lite BFM + `tbf gen tb`
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("sim", sim_params())
def test_flat_pin_wishbone_overloads(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")

    tb = tmp_path / "tb_wb_flat.vhd"
    tb.write_text(
        """
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_wb_pkg.all;

entity tb_wb_flat is
end entity;

architecture sim of tb_wb_flat is
  signal clk   : std_logic := '0';
  signal cyc   : std_logic := '0';
  signal stb   : std_logic := '0';
  signal we    : std_logic := '0';
  signal sel   : std_logic_vector(3 downto 0) := "1111";
  signal addr  : std_logic_vector(7 downto 0) := (others => '0');
  signal wdata : std_logic_vector(31 downto 0) := (others => '0');
  signal rdata : std_logic_vector(31 downto 0) := (others => '0');
  signal ack   : std_logic := '0';
  signal reg0  : std_logic_vector(31 downto 0) := (others => '0');
begin
  clk <= not clk after 5 ns;
  tbf_watchdog(50 us);

  process (clk)
  begin
    if rising_edge(clk) then
      ack <= '0';
      if cyc = '1' and stb = '1' and ack = '0' then
        if we = '1' then
          for b in 0 to 3 loop
            if sel(b) = '1' then
              reg0(8 * b + 7 downto 8 * b) <= wdata(8 * b + 7 downto 8 * b);
            end if;
          end loop;
        end if;
        rdata <= reg0;
        ack   <= '1';
      end if;
    end if;
  end process;

  process
    variable v_rd : std_logic_vector(31 downto 0);
  begin
    await_cycles(clk, 2);
    -- Overload without sel
    tbf_wb_write(clk, cyc, stb, we, addr, wdata, ack, 16#00#, x"12345678");
    tbf_wb_expect(clk, cyc, stb, we, addr, rdata, ack, 16#00#, x"12345678", what => "no_sel");
    -- Overload with sel
    tbf_wb_write(clk, cyc, stb, we, sel, addr, wdata, ack, 16#00#, x"0000AA00", byte_sel => "0010");
    tbf_wb_read(clk, cyc, stb, we, sel, addr, rdata, ack, 16#00#, v_rd);
    check_eq(v_rd, std_logic_vector'(x"1234AA78"), "with_sel");
    tbf_finish;
  end process;
end architecture;
""".lstrip(),
        encoding="utf-8",
    )
    w = tmp_path / "w_wb_flat"
    proc = run_tbf(["run", "tb_wb_flat", "--sim", sim, "--src", str(tb), "--workdir", str(w)])
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.parametrize("sim", sim_params())
def test_axil_bfm_and_gen_tb_scaffold(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")

    # Passing tb_tbf_axil
    s_ok = run_summary(sim, "tb_tbf_axil", tmp_path / "axil_ok")
    assert s_ok["_returncode"] == 0
    assert s_ok["totals"]["tests"] == 3
    assert s_ok["totals"]["failures"] == 0

    # Deliberate failures on tb_tbf_axil
    for fail_mode in (1, 2, 3):
        s_bad = run_summary(sim, "tb_tbf_axil", tmp_path / f"axil_f{fail_mode}", [f"g_FAIL={fail_mode}"])
        assert s_bad["_returncode"] != 0
        assert s_bad["totals"]["failures"] >= 1

    # Scaffold `tbf gen tb` against an AXI4-Lite slave DUT and run it
    dut = tmp_path / "axil_reg_s.vhd"
    dut.write_text(
        """
library ieee;
use ieee.std_logic_1164.all;

entity axil_reg_s is
  port (
    s_axi_aclk    : in  std_logic;
    s_axi_aresetn : in  std_logic;
    s_axi_awaddr  : in  std_logic_vector(7 downto 0);
    s_axi_awvalid : in  std_logic;
    s_axi_awready : out std_logic;
    s_axi_wdata   : in  std_logic_vector(31 downto 0);
    s_axi_wstrb   : in  std_logic_vector(3 downto 0);
    s_axi_wvalid  : in  std_logic;
    s_axi_wready  : out std_logic;
    s_axi_bresp   : out std_logic_vector(1 downto 0);
    s_axi_bvalid  : out std_logic;
    s_axi_bready  : in  std_logic;
    s_axi_araddr  : in  std_logic_vector(7 downto 0);
    s_axi_arvalid : in  std_logic;
    s_axi_arready : out std_logic;
    s_axi_rdata   : out std_logic_vector(31 downto 0);
    s_axi_rresp   : out std_logic_vector(1 downto 0);
    s_axi_rvalid  : out std_logic;
    s_axi_rready  : in  std_logic
  );
end entity;

architecture rtl of axil_reg_s is
  signal r_reg : std_logic_vector(31 downto 0) := (others => '0');
  signal r_bv  : std_logic := '0';
  signal r_rv  : std_logic := '0';
begin
  s_axi_bresp <= "00";
  s_axi_rresp <= "00";
  s_axi_bvalid <= r_bv;
  s_axi_rvalid <= r_rv;
  process (s_axi_aclk)
  begin
    if rising_edge(s_axi_aclk) then
      s_axi_awready <= '0';
      s_axi_wready  <= '0';
      s_axi_arready <= '0';
      if s_axi_aresetn = '0' then
        r_reg <= (others => '0');
        r_bv  <= '0';
        r_rv  <= '0';
      else
        if r_bv = '1' and s_axi_bready = '1' then r_bv <= '0'; end if;
        if r_rv = '1' and s_axi_rready = '1' then r_rv <= '0'; end if;
        if s_axi_awvalid = '1' and s_axi_wvalid = '1' and r_bv = '0' then
          r_reg <= s_axi_wdata;
          s_axi_awready <= '1';
          s_axi_wready  <= '1';
          r_bv <= '1';
        end if;
        if s_axi_arvalid = '1' and r_rv = '0' then
          s_axi_rdata <= r_reg;
          s_axi_arready <= '1';
          r_rv <= '1';
        end if;
      end if;
    end if;
  end process;
end architecture;
""".lstrip(),
        encoding="utf-8",
    )
    gen_proc = run_tbf(["gen", "tb", str(dut), "-o", str(tmp_path)])
    assert gen_proc.returncode == 0, gen_proc.stdout + gen_proc.stderr
    gen_tb = tmp_path / "tb_axil_reg_s.vhd"
    assert gen_tb.is_file()
    tb_text = gen_tb.read_text(encoding="utf-8")
    assert "tbf_axil_pkg" in tb_text
    assert 'if tbf_run("sample") then' in tb_text

    run_proc = run_tbf(
        [
            "run",
            "tb_axil_reg_s",
            "--sim",
            sim,
            "--src",
            str(dut),
            "--src",
            str(gen_tb),
            "--workdir",
            str(tmp_path / "w_scaf"),
        ]
    )
    assert run_proc.returncode == 0, run_proc.stdout + run_proc.stderr


# ---------------------------------------------------------------------------
# 4b. `tbf gen tb` recognises APB, SPI, UART, I2C and a dual-clock FIFO
# ---------------------------------------------------------------------------

_REPO = Path(__file__).resolve().parents[1]


def _entity(body: str) -> str:
    return f"library ieee;\nuse ieee.std_logic_1164.all;\nentity probe is\n  port (\n{body}\n  );\nend entity;\n"


def test_gen_tb_recognises_apb_spi_uart_i2c_fifo(monkeypatch) -> None:
    apb = parse_entity(
        _entity(
            """
            pclk : in std_logic;
            presetn : in std_logic;
            s_apb_paddr : in std_logic_vector(7 downto 0);
            s_apb_psel : in std_logic;
            s_apb_penable : in std_logic;
            s_apb_pwrite : in std_logic;
            s_apb_pwdata : in std_logic_vector(31 downto 0);
            s_apb_pready : out std_logic;
            s_apb_prdata : out std_logic_vector(31 downto 0)
            """
        )
    )
    assert apb.clocks == ["pclk"]
    assert apb.resets == [("presetn", True)]
    assert apb.apb["paddr"] == "s_apb_paddr"
    assert apb.apb["psel"] == "s_apb_psel"
    apb_tb = render_tb(apb)
    assert "use tbf.tbf_apb_pkg.all;" in apb_tb
    assert 'tbf_apb_write(w_pclk, w_ApbM2s, w_ApbS2m, 16#00#, x"00000001");' in apb_tb
    assert 'tbf_apb_expect(w_pclk, w_ApbM2s, w_ApbS2m, 16#00#, x"00000001", what => "sample_reg");' in apb_tb

    partial = parse_entity(_entity("pclk : in std_logic;\n    psel : in std_logic"))
    assert partial.apb == {}

    spi = parse_entity(
        _entity(
            """
            i_Clk : in std_logic;
            i_Rst : in std_logic;
            sclk : in std_logic;
            mosi : in std_logic;
            miso : out std_logic;
            cs_n : in std_logic
            """
        )
    )
    assert spi.spi == {"sclk": "sclk", "mosi": "mosi", "miso": "miso", "cs": "cs_n"}
    spi_tb = render_tb(spi)
    assert "tbf_spi_master(w_i_Clk, w_sclk, w_mosi, w_miso, w_cs_n, '0', '0', x\"A5\", v_SpiRx, 4);" in spi_tb
    assert 'check_true(true, "sample_spi");' in spi_tb
    assert "tbf_clk_gen(w_sclk," not in spi_tb

    house_spi = parse_entity((_REPO / "lib/spi/rtl/spi_master.vhd").read_text(encoding="utf-8"))
    assert house_spi.wishbone["cyc"] == "i_Cyc"
    assert house_spi.spi["sclk"] == "o_SPI_Clk"
    assert house_spi.spi["cs"] == "o_SPI_CS_n"
    house_spi_tb = render_tb(house_spi)
    assert "tbf_wb_write" in house_spi_tb
    assert "tbf_spi_" not in house_spi_tb

    slave_spi = parse_entity(
        _entity(
            """
            i_Clk : in std_logic;
            o_SPI_Clk : out std_logic;
            o_SPI_MOSI : out std_logic;
            i_SPI_MISO : in std_logic;
            o_SPI_CS_n : out std_logic_vector(3 downto 0)
            """
        )
    )
    slave_tb = render_tb(slave_spi)
    assert "tbf_spi_expect_mosi(w_i_Clk, w_o_SPI_Clk, w_o_SPI_CS_n(0), w_o_SPI_MOSI, w_i_SPI_MISO," in slave_tb

    uart_rx = parse_entity((_REPO / "lib/uart/rtl/uart_rx.vhd").read_text(encoding="utf-8"))
    assert uart_rx.uart["rx"] == "i_RX_Serial"
    uart_rx_tb = render_tb(uart_rx)
    assert 'tbf_uart_send(w_i_RX_Serial, x"5A", 100 ns);' in uart_rx_tb
    assert 'check_true(true, "sample_uart");' in uart_rx_tb

    uart_tx = parse_entity((_REPO / "lib/uart/rtl/uart_tx.vhd").read_text(encoding="utf-8"))
    assert uart_tx.uart["tx"] == "o_TX_Serial"
    assert 'tbf_uart_expect(w_o_TX_Serial, x"5A", 100 ns, 500 us, what => "sample_uart");' in render_tb(uart_tx)

    i2c = parse_entity(
        _entity(
            """
            i_Clk : in std_logic;
            scl : inout std_logic;
            sda : inout std_logic
            """
        )
    )
    assert i2c.i2c == {"scl": "scl", "sda": "sda"}
    i2c_tb = render_tb(i2c)
    assert "tbf_i2c_target(w_scl, w_sda, 16#50#, sv_I2c, w_I2cDone);" in i2c_tb
    assert 'tbf_i2c_expect_write(w_I2cDone, sv_I2c, 0, x"A5"' in i2c_tb
    assert "w_scl : std_logic := 'H';" in i2c_tb

    split = parse_entity(
        _entity(
            """
            i_Scl : in std_logic;
            o_Scl : out std_logic;
            i_Sda : in std_logic;
            o_Sda : out std_logic
            """
        )
    )
    assert split.i2c["scl_o"] == "o_Scl"
    split_tb = render_tb(split)
    assert "w_i_Sda <= w_I2cSda;" in split_tb
    assert "tbf_i2c_target(w_I2cScl, w_I2cSda, 16#50#, sv_I2c, w_I2cDone);" in split_tb

    fifo = parse_entity((_REPO / "lib/common/rtl/async_fifo.vhd").read_text(encoding="utf-8"))
    assert fifo.fifo["wr_clk"] == "i_Wr_Clk"
    assert fifo.fifo["rd_clk"] == "i_Rd_Clk"
    assert fifo.fifo["wr_data"] == "i_Wr_Data"
    assert fifo.fifo["rd_data"] == "o_Rd_Data"
    fifo_tb = render_tb(fifo)
    assert "tbf_clk_gen(w_i_Rd_Clk, 14 ns);" in fifo_tb
    assert 'check_eq((and w_o_Rd_Data), \'1\', "sample_fifo");' in fifo_tb

    sync = parse_entity((_REPO / "lib/common/rtl/byte_fifo.vhd").read_text(encoding="utf-8"))
    assert sync.fifo == {}
    assert 'check_true(true, "scaffold")' in render_tb(sync)

    monkeypatch.setattr("tbf.scaffold._package_present", lambda kind: False)
    skipped = render_tb(apb)
    assert "tbf_apb_" not in skipped
    assert 'check_true(true, "scaffold")' in skipped


def test_render_tb_apb_package_in_host_layout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``lib/tbf/src/tbf_apb_pkg.vhd`` counts; ``<host>/src`` does not hold it."""
    host = tmp_path / "host"
    tbf_dir = host / "lib" / "tbf"
    pkg = tbf_dir / "src" / "tbf_apb_pkg.vhd"
    pkg.parent.mkdir(parents=True)
    pkg.write_text("package tbf_apb_pkg is end package;\n", encoding="utf-8")
    monkeypatch.setenv("TBF_PROJECT_ROOT", str(host))
    monkeypatch.setattr("tbf_cosim.sims.tbf_lib_dir", lambda: tbf_dir)
    seen: list[Path] = []
    real_is_file = Path.is_file

    def track(self: Path) -> bool:
        seen.append(Path(self))
        return real_is_file(self)

    monkeypatch.setattr(Path, "is_file", track)
    text = render_tb(
        parse_entity(
            _entity(
                """
                pclk : in std_logic;
                presetn : in std_logic;
                s_apb_paddr : in std_logic_vector(7 downto 0);
                s_apb_psel : in std_logic;
                s_apb_penable : in std_logic;
                s_apb_pwrite : in std_logic;
                s_apb_pwdata : in std_logic_vector(31 downto 0);
                s_apb_pready : out std_logic;
                s_apb_prdata : out std_logic_vector(31 downto 0)
                """
            )
        )
    )
    assert "use tbf.tbf_apb_pkg.all;" in text
    assert pkg.resolve() in {item.resolve() for item in seen}
    assert not (host / "src" / "tbf_apb_pkg.vhd").exists()


_APB_SLAVE = """
library ieee;
use ieee.std_logic_1164.all;

entity apb_reg_s is
  port (
    pclk    : in  std_logic;
    presetn : in  std_logic;
    paddr   : in  std_logic_vector(7 downto 0);
    psel    : in  std_logic;
    penable : in  std_logic;
    pwrite  : in  std_logic;
    pwdata  : in  std_logic_vector(31 downto 0);
    pready  : out std_logic;
    prdata  : out std_logic_vector(31 downto 0);
    pslverr : out std_logic
  );
end entity;

architecture rtl of apb_reg_s is
  signal r_reg : std_logic_vector(31 downto 0) := (others => '0');
begin
  pslverr <= '0';
  process (pclk)
  begin
    if rising_edge(pclk) then
      if presetn = '0' then
        r_reg  <= (others => '0');
        pready <= '0';
        prdata <= (others => '0');
      elsif psel = '1' and penable = '0' then
        pready <= '1';
        if pwrite = '1' then
          r_reg  <= pwdata;
          prdata <= pwdata;
        else
          prdata <= r_reg;
        end if;
      elsif psel = '0' then
        pready <= '0';
      end if;
    end if;
  end process;
end architecture;
"""


_SPI_SLAVE = """
library ieee;
use ieee.std_logic_1164.all;

entity spi_pin is
  port (
    i_Clk : in  std_logic;
    i_Rst : in  std_logic;
    sclk  : in  std_logic;
    mosi  : in  std_logic;
    miso  : out std_logic;
    cs_n  : in  std_logic
  );
end entity;

architecture rtl of spi_pin is
begin
  miso <= '0';
end architecture;
"""

_UART_PIN = """
library ieee;
use ieee.std_logic_1164.all;

entity uart_pin is
  port (
    i_Clk       : in std_logic;
    i_RX_Serial : in std_logic
  );
end entity;

architecture rtl of uart_pin is
begin
end architecture;
"""


def _run_generated(sim: str, dut: Path, work: Path) -> None:
    gen = run_tbf(["gen", "tb", str(dut), "-o", str(dut.parent)])
    assert gen.returncode == 0, gen.stdout + gen.stderr
    tb = dut.parent / f"tb_{dut.stem}.vhd"
    assert tb.is_file()
    ran = run_tbf(
        [
            "run",
            f"tb_{dut.stem}",
            "--sim",
            sim,
            "--src",
            str(dut),
            "--src",
            str(tb),
            "--workdir",
            str(work),
        ]
    )
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert "tbf: PASS" in ran.stdout
    assert 'tbf_run("sample")' in tb.read_text(encoding="utf-8")


def test_gen_tb_recognises_sample_runs(tmp_path: Path) -> None:
    sim = first_sim(("nvc", "ghdl"))
    if sim is None:
        pytest.skip("nvc and ghdl are missing")
    if not (_REPO / "src" / "tbf_apb_pkg.vhd").is_file():
        pytest.skip("tbf_apb_pkg is missing")
    dut = tmp_path / "apb_reg_s.vhd"
    dut.write_text(_APB_SLAVE, encoding="utf-8")
    _run_generated(sim, dut, tmp_path / "w_apb")
    assert "tbf_apb_write" in (tmp_path / "tb_apb_reg_s.vhd").read_text(encoding="utf-8")

    spi = tmp_path / "spi_pin.vhd"
    spi.write_text(_SPI_SLAVE, encoding="utf-8")
    _run_generated(sim, spi, tmp_path / "w_spi")

    uart = tmp_path / "uart_pin.vhd"
    uart.write_text(_UART_PIN, encoding="utf-8")
    _run_generated(sim, uart, tmp_path / "w_uart")

    fifo = _REPO / "lib" / "common" / "rtl" / "async_fifo.vhd"
    gen = run_tbf(["gen", "tb", str(fifo), "-o", str(tmp_path)])
    assert gen.returncode == 0, gen.stdout + gen.stderr
    tb = tmp_path / "tb_async_fifo.vhd"
    ran = run_tbf(
        [
            "run",
            "tb_async_fifo",
            "--sim",
            sim,
            "--src",
            str(fifo),
            "--src",
            str(tb),
            "--workdir",
            str(tmp_path / "w_fifo"),
        ]
    )
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert "tbf: PASS" in ran.stdout


# ---------------------------------------------------------------------------
# 5. .tbf.yaml workspace discovery & automatic VHDL dependency DAG solver
# ---------------------------------------------------------------------------


def test_workspace_yaml_multi_library_auto_dag_and_discover(tmp_path: Path) -> None:
    sim = first_sim(("ghdl", "nvc", "fork"))
    if sim is None:
        pytest.skip("no open simulator available")

    ws = tmp_path / "proj"
    (ws / "ip").mkdir(parents=True)
    (ws / "rtl").mkdir(parents=True)
    (ws / "sim").mkdir(parents=True)

    (ws / ".tbf.yaml").write_text(
        f"""
sim: {sim}
stop_time: 200ns
sources:
  - rtl/*.vhd
  - sim/*.vhd
libraries:
  dsp_lib:
    - ip/*.vhd
""".lstrip(),
        encoding="utf-8",
    )

    # Custom library package in dsp_lib (split body and header in reverse alphabetical order)
    (ws / "ip" / "b_math_pkg.vhd").write_text(
        """
library ieee;
use ieee.numeric_std.all;

package math_pkg is
  function f_scale(x : natural) return natural;
end package;

package body math_pkg is
  function f_scale(x : natural) return natural is
  begin
    return x * 3 + 1;
  end function;
end package body;
""".lstrip(),
        encoding="utf-8",
    )

    # VHDL-93 component leaf entity (alphabetically AFTER z_top_wrap? Make z_leaf.vhd!)
    (ws / "rtl" / "z_leaf.vhd").write_text(
        """
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library dsp_lib;
use dsp_lib.math_pkg.all;

entity leaf_calc is
  port (
    x : in  unsigned(7 downto 0);
    y : out unsigned(7 downto 0)
  );
end entity;

architecture rtl of leaf_calc is
begin
  y <= to_unsigned(f_scale(to_integer(x)), 8);
end architecture;
""".lstrip(),
        encoding="utf-8",
    )

    # Wrapper instantiating leaf_calc via VHDL-93 component instantiation (not entity work.leaf_calc)
    (ws / "rtl" / "a_wrap.vhd").write_text(
        """
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity top_wrap is
  port (
    a : in  unsigned(7 downto 0);
    q : out unsigned(7 downto 0)
  );
end entity;

architecture rtl of top_wrap is
  component leaf_calc is
    port (
      x : in  unsigned(7 downto 0);
      y : out unsigned(7 downto 0)
    );
  end component;
begin
  u_leaf : leaf_calc port map (x => a, y => q);
end architecture;
""".lstrip(),
        encoding="utf-8",
    )

    # tbf bench in sim/
    (ws / "sim" / "tb_ws_main.vhd").write_text(
        """
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library tbf;
use tbf.tbf_pkg.all;

entity tb_ws_main is
end entity;

architecture sim of tb_ws_main is
  signal a, q : unsigned(7 downto 0) := (others => '0');
begin
  u_dut : entity work.top_wrap port map (a => a, q => q);
  process
  begin
    a <= to_unsigned(10, 8);
    wait for 10 ns;
    check_eq(to_integer(q), 31, "dsp_lib + component DAG");
    tbf_finish;
  end process;
end architecture;
""".lstrip(),
        encoding="utf-8",
    )

    # Plain legacy free-running bench in sim/ (relies on stop_time: 200ns from .tbf.yaml)
    (ws / "sim" / "tb_ws_legacy.vhd").write_text(
        """
library ieee;
use ieee.std_logic_1164.all;

entity tb_ws_legacy is
end entity;

architecture sim of tb_ws_legacy is
  signal clk : std_logic := '0';
begin
  clk <= not clk after 10 ns;
end architecture;
""".lstrip(),
        encoding="utf-8",
    )

    env = dict(os.environ)
    env.pop("TBF_SIM", None)
    env["PYTHONPATH"] = str(tbf_lib_dir() / "py")

    def _run_in_ws(argv: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "tbf", *argv],
            cwd=str(ws),
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

    # 1. List discovered benches without --sim or --src
    p_list = _run_in_ws(["run", "--list", "--format", "json"])
    assert p_list.returncode == 0, p_list.stdout + p_list.stderr
    listed = json.loads(p_list.stdout)
    assert [b["tb"] for b in listed["benches"]] == ["tb_ws_legacy", "tb_ws_main"]

    # 2. Run by entity name with zero --src and zero --sim flags
    p_main = _run_in_ws(["run", "tb_ws_main", "--workdir", str(ws / "out_main")])
    assert p_main.returncode == 0, p_main.stdout + p_main.stderr

    # 3. Run by relative .vhd file path
    p_path = _run_in_ws(["run", "sim/tb_ws_main.vhd", "--workdir", str(ws / "out_path")])
    assert p_path.returncode == 0, p_path.stdout + p_path.stderr

    # 4. Run wildcard glob across both tbf and legacy benches
    p_glob = _run_in_ws(["run", "tb_ws_*", "--format", "json"])
    assert p_glob.returncode == 0, p_glob.stdout + p_glob.stderr
    glob_res = json.loads(p_glob.stdout)
    assert glob_res["status"] == "PASS"
    assert glob_res["passed"] == 2


# ---------------------------------------------------------------------------
# 6. tbf_run.cfg: sub-test filtering, isolation, --keep-going, zero-elab seeds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("sim", sim_params())
def test_subtest_filter_isolation_keep_going_and_cfg_seeds(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")

    # (a) --list-tests
    p_lt = run_tbf(["run", "tb_tbf_axil", "--sim", sim, "--list-tests", "--format", "json"])
    assert p_lt.returncode == 0, p_lt.stdout + p_lt.stderr
    lt_data = json.loads(p_lt.stdout)
    assert lt_data["tests"] == ["record_api", "flat_pins", "task_queue"]

    # (b) <tb>::<pattern> filter runs only 1 test
    w_flt = tmp_path / "w_flt"
    p_flt = run_tbf(["run", "tb_tbf_axil::flat_pins", "--sim", sim, "--workdir", str(w_flt)])
    assert p_flt.returncode == 0, p_flt.stdout + p_flt.stderr
    s_flt = json.loads((w_flt / "tbf_summary.json").read_text(encoding="utf-8"))
    assert s_flt["totals"]["tests"] == 1
    assert [t["name"] for t in s_flt["tests"]] == ["flat_pins"]

    # (c) Non-matching filter fails with filter_empty (never vacuous PASS)
    w_empty = tmp_path / "w_empty"
    p_empty = run_tbf(["run", "tb_tbf_axil", "-k", "nonexistent_*", "--sim", sim, "--workdir", str(w_empty)])
    assert p_empty.returncode != 0
    s_empty = json.loads((w_empty / "tbf_summary.json").read_text(encoding="utf-8"))
    assert s_empty["totals"]["failures"] >= 1
    assert any(f.get("what") in ("filter_empty", "no_checks") for f in s_empty["failures"])

    # (d) --isolate-tests pinpoints failing sub-test while siblings pass
    # Questa Starter allows one vsim session.
    jobs = "1" if sim == "questa" else "2"
    p_iso_ok = run_tbf(
        ["run", "tb_tbf_axil", "--sim", sim, "--isolate-tests", "-j", jobs, "--workdir", str(tmp_path / "w_iso_ok"), "--format", "json"]
    )
    assert p_iso_ok.returncode == 0, p_iso_ok.stdout + p_iso_ok.stderr
    iso_ok = json.loads(p_iso_ok.stdout)
    assert iso_ok["passed"] == 3

    p_iso_fail = run_tbf(
        [
            "run",
            "tb_tbf_axil",
            "--sim",
            sim,
            "-g",
            "g_FAIL=1",
            "--isolate-tests",
            "-j",
            jobs,
            "--workdir",
            str(tmp_path / "w_iso_fail"),
            "--format",
            "json",
        ]
    )
    assert p_iso_fail.returncode != 0
    iso_fail = json.loads(p_iso_fail.stdout)
    by_name = {r["test"]: r["verdict"] for r in iso_fail["tests"]}
    assert by_name == {"record_api": "FAIL", "flat_pins": "PASS", "task_queue": "PASS"}

    # (e) --keep-going collects all 3 failures; default stops at first failure
    tb_kg = tmp_path / "tb_keep_going.vhd"
    tb_kg.write_text(
        """
library tbf;
use tbf.tbf_pkg.all;

entity tb_keep_going is
end entity;

architecture sim of tb_keep_going is
begin
  process
  begin
    tbf_init("tb_keep_going");
    check_eq(1, 2, "fail_1");
    check_eq(3, 4, "fail_2");
    check_eq(5, 6, "fail_3");
    tbf_finish;
  end process;
end architecture;
""".lstrip(),
        encoding="utf-8",
    )
    w_stop = tmp_path / "w_stop"
    run_tbf(["run", "tb_keep_going", "--sim", sim, "--src", str(tb_kg), "--workdir", str(w_stop)])
    s_stop = json.loads((w_stop / "tbf_summary.json").read_text(encoding="utf-8"))
    assert s_stop["totals"]["failures"] == 1

    w_kg = tmp_path / "w_kg"
    run_tbf(["run", "tb_keep_going", "--sim", sim, "--src", str(tb_kg), "--workdir", str(w_kg), "--keep-going"])
    s_kg = json.loads((w_kg / "tbf_summary.json").read_text(encoding="utf-8"))
    assert s_kg["totals"]["failures"] == 3

    # (f) --seeds 1..4 on a bench WITHOUT g_SEED generic (zero re-elaboration via tbf_run.cfg)
    tb_seed = tmp_path / "tb_cfg_seed.vhd"
    tb_seed.write_text(
        """
library tbf;
use tbf.tbf_pkg.all;

entity tb_cfg_seed is
end entity;

architecture sim of tb_cfg_seed is
begin
  process
  begin
    tbf_init("tb_cfg_seed", seed => 1);
    check_true(tbf_seed >= 1 and tbf_seed <= 4, "seed in 1..4");
    tbf_finish;
  end process;
end architecture;
""".lstrip(),
        encoding="utf-8",
    )
    w_seeds = tmp_path / "w_seeds"
    p_seeds = run_tbf(
        ["run", "tb_cfg_seed", "--sim", sim, "--src", str(tb_seed), "--workdir", str(w_seeds), "--seeds", "1..4", "-j", jobs]
    )
    assert p_seeds.returncode == 0, p_seeds.stdout + p_seeds.stderr
    seen_seeds = set()
    for s in range(1, 5):
        sd = json.loads((w_seeds / f"seed_{s}" / "tbf_summary.json").read_text(encoding="utf-8"))
        seen_seeds.add(sd["seed"])
    assert seen_seeds == {1, 2, 3, 4}
