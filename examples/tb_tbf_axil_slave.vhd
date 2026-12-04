--------------------------------------------------------------------------------
-- tb_tbf_axil_slave.vhd
-- Self-checking testbench for tbf_axil_slave_pkg (AXI4-Lite read/write slave
-- backed by tbf_mem_pkg).
-- Exercises full-word writes, partial byte-strobe writes, readback, direct
-- memory inspection, configured latency, and out-of-range DECERR.
-- g_FAIL=1 expects the wrong word at 0x0010 so the bench fails with TBF FAIL.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_axil_pkg.all;
use tbf.tbf_mem_pkg.all;
use tbf.tbf_axil_slave_pkg.all;

entity tb_tbf_axil_slave is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_axil_slave;

architecture sim of tb_tbf_axil_slave is
  constant c_Clk_Period : time := 10 ns;
  signal w_Clk : std_logic := '0';
  signal w_Rst : std_logic := '1';
  signal w_M2s : t_tbf_axil_m2s := c_tbf_axil_idle;
  signal w_S2m : t_tbf_axil_s2m;

  shared variable v_Mem : t_tbf_mem;
begin

  w_Clk <= not w_Clk after c_Clk_Period / 2;

  -- Concurrent AXI4-Lite memory slave with 1-cycle write & 2-cycle read latency.
  tbf_axil_mem_slave(
    clk    => w_Clk,
    rst    => w_Rst,
    m2s    => w_M2s,
    s2m    => w_S2m,
    mem    => v_Mem,
    wr_lat => 1,
    rd_lat => 2
  );

  p_Main : process
    variable v_Data : std_logic_vector(31 downto 0);
    variable v_Resp : std_logic_vector(1 downto 0);
    variable v_Ok   : boolean;
  begin
    tbf_init("tb_tbf_axil_slave");
    v_Mem.clear;
    v_Mem.set_span(4096);
    v_Mem.init_fill(x"00");

    w_Rst <= '1';
    for i in 0 to 2 loop
      wait until rising_edge(w_Clk);
    end loop;
    w_Rst <= '0';
    wait until rising_edge(w_Clk);

    if tbf_run("write_read_word") then
      tbf_axil_write(w_Clk, w_M2s, w_S2m, 16#0010#, x"DEADBEEF");
      if g_FAIL = 1 then
        tbf_axil_expect(w_Clk, w_M2s, w_S2m, 16#0010#, x"CAFEBABE", what => "deliberate_mismatch");
      else
        tbf_axil_expect(w_Clk, w_M2s, w_S2m, 16#0010#, x"DEADBEEF", what => "word_0010");
      end if;
      v_Mem.expect(16#0010#, x"DEADBEEF", "mem_0010");
    end if;

    if tbf_run("partial_strobe") then
      tbf_axil_write(w_Clk, w_M2s, w_S2m, 16#0020#, x"11223344");
      tbf_axil_write(w_Clk, w_M2s, w_S2m, 16#0020#, x"AABBCCDD", wstrb => "0101");
      tbf_axil_expect(w_Clk, w_M2s, w_S2m, 16#0020#, x"11BB33DD", what => "strobe_0020");
    end if;

    if tbf_run("preload_and_read") then
      v_Mem.write(16#0100#, x"01020304");
      tbf_axil_read(w_Clk, w_M2s, w_S2m, 16#0100#, v_Data);
      check_eq(v_Data, x"01020304", "preload_0100");
    end if;

    if tbf_run("out_of_range_decerr") then
      tbf_axil_txn_write(w_Clk, w_M2s, w_S2m, 16#2000#, x"12345678", "1111", "000", 64, false, v_Resp, v_Ok);
      check_true(v_Ok, "wr_decerr_completed");
      check_eq(v_Resp, c_axil_resp_decerr, "wr_decerr_resp");
      tbf_axil_txn_read(w_Clk, w_M2s, w_S2m, 16#2000#, "000", 64, false, v_Data, v_Resp, v_Ok);
      check_true(v_Ok, "rd_decerr_completed");
      check_eq(v_Resp, c_axil_resp_decerr, "rd_decerr_resp");
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
