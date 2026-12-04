--------------------------------------------------------------------------------
-- tb_tbf_wb.vhd
-- Self-check of the wishbone-like master against a 16 x 32-bit slave.
-- g_COMB_ACK false: ack is registered, one clock after cyc and stb.
-- g_COMB_ACK true: ack is combinational (cyc and stb).
-- g_FAIL = 0 passes.
-- g_FAIL = 1 wb_expect against the wrong value.
-- g_FAIL = 2 slave never acks; BFM timeout is 8 edges.
-- g_FAIL = 3 writes the wrong byte lane, so the merged read does not match.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_wb_pkg.all;

entity tb_tbf_wb is
  generic (
    g_FAIL     : integer := 0;
    g_COMB_ACK : boolean := false
  );
end entity tb_tbf_wb;

architecture RTL of tb_tbf_wb is

  type t_mem is array (0 to 15) of std_logic_vector(31 downto 0);

  signal w_Clk  : std_logic := '0';
  signal w_M2s  : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal w_S2m  : t_tbf_wb_s2m := c_tbf_wb_s2m_idle;
  signal r_Mem  : t_mem := (others => (others => '0'));
  signal r_Ack  : std_logic := '0';
  signal r_Rdat : std_logic_vector(31 downto 0) := (others => '0');

  -- Classic slow slave: ack three clocks after stb rises, and only then
  -- sample wdata. A master must hold stb and wdata until it sees the ack.
  signal w_M2s2  : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal w_S2m2  : t_tbf_wb_s2m := c_tbf_wb_s2m_idle;
  signal r_Slow  : std_logic_vector(31 downto 0) := (others => '0');
  signal r_Drop  : std_logic := '0';

  -- Pipelined slave: accepts a beat on every stb clock, registered ack.
  type t_mem8 is array (0 to 7) of std_logic_vector(31 downto 0);
  signal w_M2s3  : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal w_S2m3  : t_tbf_wb_s2m := c_tbf_wb_s2m_idle;
  signal r_Mem3  : t_mem8 := (others => (others => '0'));
  signal r_Beats3 : natural := 0;

begin

  -- Purpose: Free-running 10 ns clock.
  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  tbf_watchdog(100 us);

  -- Purpose: 16-word slave. Registered ack, or combinational ack when asked.
  -- g_FAIL = 2 holds ack at '0' so the BFM timeout path runs.
  p_Slave : process (w_Clk)
    variable v_idx : integer;
    variable v_mem : std_logic_vector(31 downto 0);
  begin
    if rising_edge(w_Clk) then
      r_Ack <= '0';
      -- Classic: one accept per request (no accept on the ack clock).
      -- sel(0) is the least-significant byte.
      if g_FAIL /= 2 and w_M2s.cyc = '1' and w_M2s.stb = '1' and r_Ack = '0' then
        v_idx := to_integer(unsigned(w_M2s.addr(5 downto 2)));
        if w_M2s.we = '1' then
          v_mem := r_Mem(v_idx);
          for b in 0 to 3 loop
            if w_M2s.sel(b) = '1' then
              v_mem(8 * b + 7 downto 8 * b) := w_M2s.wdata(8 * b + 7 downto 8 * b);
            end if;
          end loop;
          r_Mem(v_idx) <= v_mem;
        end if;
        r_Rdat <= r_Mem(v_idx);
        if not g_COMB_ACK then
          r_Ack <= '1';
        end if;
      end if;
    end if;
  end process p_Slave;

  -- Purpose: Present ack and read data. Combinational ack tracks the request.
  p_S2m : process (w_M2s, r_Ack, r_Rdat, r_Mem)
    variable v_idx : integer;
  begin
    if g_FAIL = 2 then
      w_S2m.ack   <= '0';
      w_S2m.rdata <= (others => '0');
    elsif g_COMB_ACK then
      v_idx := to_integer(unsigned(w_M2s.addr(5 downto 2)));
      w_S2m.ack   <= w_M2s.cyc and w_M2s.stb;
      w_S2m.rdata <= r_Mem(v_idx);
    else
      w_S2m.ack   <= r_Ack;
      w_S2m.rdata <= r_Rdat;
    end if;
  end process p_S2m;

  -- Purpose: Classic slave with a 3-clock ack. r_Drop flags a request that
  -- went away (stb low) before its ack, which is a protocol violation.
  p_Slow : process (w_Clk)
    variable v_wait : natural := 0;
  begin
    if rising_edge(w_Clk) then
      w_S2m2.ack <= '0';
      if w_M2s2.cyc = '1' and w_M2s2.stb = '1' and w_S2m2.ack = '0' then
        if v_wait = 3 then
          if w_M2s2.we = '1' then
            r_Slow <= w_M2s2.wdata;
          end if;
          w_S2m2.rdata <= r_Slow;
          w_S2m2.ack <= '1';
          v_wait := 0;
        else
          v_wait := v_wait + 1;
        end if;
      elsif v_wait /= 0 then
        r_Drop <= '1';
        v_wait := 0;
      end if;
    end if;
  end process p_Slow;

  p_Pipe : process (w_Clk)
    variable v_idx : integer;
  begin
    if rising_edge(w_Clk) then
      w_S2m3.ack <= '0';
      if w_M2s3.cyc = '1' and w_M2s3.stb = '1' then
        v_idx := to_integer(unsigned(w_M2s3.addr(4 downto 2)));
        if w_M2s3.we = '1' then
          r_Mem3(v_idx) <= w_M2s3.wdata;
        end if;
        w_S2m3.rdata <= r_Mem3(v_idx);
        w_S2m3.ack <= '1';
        r_Beats3 <= r_Beats3 + 1;
      end if;
    end if;
  end process p_Pipe;

  -- Purpose: Write, read back, masked expect, and back-to-back writes.
  p_Main : process
    variable v_data  : std_logic_vector(31 downto 0);
    variable v_burst : t_tbf_wb_data(0 to 7);
  begin
    tbf_init("tb_tbf_wb");
    await_cycles(w_Clk, 2);

    if g_FAIL = 2 then
      tbf_test("ack_timeout");
      tbf_wb_read(w_Clk, w_M2s, w_S2m, 0, v_data, 8, "never");
      tbf_finish;
      wait;
    end if;

    tbf_test("write_read");
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 0, x"A5A5A5A5");
    tbf_wb_read(w_Clk, w_M2s, w_S2m, 0, v_data);
    check_eq(v_data, std_logic_vector'(x"A5A5A5A5"), "rd0");

    tbf_wb_write(w_Clk, w_M2s, w_S2m, 4, x"AABBCCDD");
    tbf_wb_expect(w_Clk, w_M2s, w_S2m, 4, x"0000CCDD", x"0000FFFF", "mask");

    tbf_wb_write(w_Clk, w_M2s, w_S2m, 8, 42);
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 12, x"22222222");
    tbf_wb_read(w_Clk, w_M2s, w_S2m, 8, v_data);
    check_eq(v_data, std_logic_vector'(x"0000002A"), "rd8");
    tbf_wb_read(w_Clk, w_M2s, w_S2m, 12, v_data);
    check_eq(v_data, std_logic_vector'(x"22222222"), "rd12");
    tbf_wb_expect(w_Clk, w_M2s, w_S2m, 8, 42);

    if g_FAIL = 1 then
      tbf_test("expect_wrong");
      tbf_wb_expect(w_Clk, w_M2s, w_S2m, 0, x"00000000");
    end if;

    -- Byte lanes at 0x28 (word 10). Full seed, then low half and top byte.
    tbf_test("sel_lanes");
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#28#, x"11223344");
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#28#, x"0000ABCD", sel => "0011");
    tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#28#, x"EF000000", sel => "1000");
    if g_FAIL = 3 then
      tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#28#, x"00000000", sel => "0001");
    end if;
    tbf_wb_read(w_Clk, w_M2s, w_S2m, 16#28#, v_data);
    check_eq(v_data, std_logic_vector'(x"EF22ABCD"), "sel merge");

    -- Regression: single beats are classic cycles. P4-01's first burst engine
    -- dropped stb after one clock, so a slave with ack latency never acked.
    tbf_test("classic_slow");
    tbf_wb_write(w_Clk, w_M2s2, w_S2m2, 0, x"CAFE0001", what => "slow_wr");
    tbf_wb_read(w_Clk, w_M2s2, w_S2m2, 0, v_data, what => "slow_rd");
    check_eq(v_data, std_logic_vector'(x"CAFE0001"), "slow readback");
    check_eq(r_Drop, '0', "stb held until ack");

    tbf_test("burst8");
    tbf_wb_write_burst(w_Clk, w_M2s, w_S2m, 0, integer_vector'(1, 2, 3, 4, 5, 6, 7, 8));
    tbf_wb_read_burst(w_Clk, w_M2s, w_S2m, 0, v_burst);
    for i in 0 to 7 loop
      check_eq(v_burst(i), std_logic_vector(to_unsigned(i + 1, 32)), "burst");
    end loop;

    -- Pipelined mode: one request per clock, so 8 writes + 8 reads are
    -- exactly 16 accepted beats on the pipelined slave.
    tbf_test("burst8_pipelined");
    tbf_wb_write_burst(w_Clk, w_M2s3, w_S2m3, 0, integer_vector'(11, 12, 13, 14, 15, 16, 17, 18),
                       pipelined => true);
    tbf_wb_read_burst(w_Clk, w_M2s3, w_S2m3, 0, v_burst, pipelined => true);
    for i in 0 to 7 loop
      check_eq(v_burst(i), std_logic_vector(to_unsigned(i + 11, 32)), "pburst");
    end loop;
    check_eq(r_Beats3, 16, "pipelined beats");

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
