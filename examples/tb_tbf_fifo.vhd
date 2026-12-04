--------------------------------------------------------------------------------
-- tb_tbf_fifo.vhd
-- Two tasks stream g_N bytes through byte_fifo. The producer pushes when the
-- LFSR says so and the FIFO is not full; the consumer pops the same way.
-- An in-order scoreboard ("fifo") checks every byte. g_FAULT = 0 passes.
-- g_FAULT = 1 adds one to the 37th expected byte, so the run stops on
-- TBF FAIL tb_tbf_fifo.stream and the message names scoreboard fifo and that item.
-- Run: lib/tbf/run.sh ghdl tb_tbf_fifo
--      lib/tbf/run.sh ghdl tb_tbf_fifo g_FAULT=1
-- Watchdog bound is 500 us. Clock period is 10 ns.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_queue_pkg.all;
use tbf.tbf_vecmath_pkg.all;

entity tb_tbf_fifo is
  generic (
    g_FAULT : integer := 0;
    g_DEPTH : positive := 8;
    g_N     : positive := 200
  );
end entity tb_tbf_fifo;

architecture RTL of tb_tbf_fifo is

  signal w_Clk      : std_logic := '0';
  signal w_Rst      : std_logic := '1';
  signal w_Wr       : std_logic := '0';
  signal w_Rd       : std_logic := '0';
  signal w_Wr_Data  : std_logic_vector(7 downto 0) := (others => '0');
  signal w_Rd_Data  : std_logic_vector(7 downto 0);
  signal w_Empty    : std_logic;
  signal w_Full     : std_logic;
  signal w_Overflow : std_logic;
  signal w_Level    : unsigned(7 downto 0);

  shared variable sb : t_tbf_sb;

begin

  -- Purpose: Free-running 10 ns clock.
  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  tbf_watchdog(500 us);

  -- Purpose: Depth-g_DEPTH byte FIFO under test.
  u_FIFO : entity work.byte_fifo
    generic map (
      g_DEPTH => g_DEPTH
    )
    port map (
      i_Clk      => w_Clk,
      i_Rst      => w_Rst,
      i_Wr_En    => w_Wr,
      i_Wr_Data  => w_Wr_Data,
      i_Rd_En    => w_Rd,
      o_Rd_Data  => w_Rd_Data,
      o_Empty    => w_Empty,
      o_Full     => w_Full,
      o_Overflow => w_Overflow,
      o_Level    => w_Level
    );

  -- Purpose: Push g_N LFSR bytes whenever the FIFO has room.
  p_Producer : process
    variable v_Lfsr : std_logic_vector(31 downto 0) := x"ACE1BEEF";
    variable v_Byte : std_logic_vector(7 downto 0);
    variable v_Exp  : std_logic_vector(7 downto 0);
    variable v_N    : natural := 0;
  begin
    w_Wr <= '0';
    tbf_await_test(w_Clk, "stream");
    while v_N < g_N loop
      wait until rising_edge(w_Clk);
      wait for 1 ns;
      v_Lfsr := tbf_lfsr32_next(v_Lfsr);
      if v_Lfsr(16) = '1' and w_Full = '0' then
        v_Byte := v_Lfsr(7 downto 0);
        v_Exp  := v_Byte;
        if g_FAULT = 1 and v_N = 36 then
          v_Exp := std_logic_vector(unsigned(v_Byte) + 1);
        end if;
        sb.expect(v_Exp);
        w_Wr_Data <= v_Byte;
        w_Wr      <= '1';
        v_N := v_N + 1;
      else
        w_Wr <= '0';
      end if;
    end loop;
    wait until rising_edge(w_Clk);
    wait for 1 ns;
    w_Wr <= '0';
    tbf_task_done;
    wait;
  end process p_Producer;

  -- Purpose: Pop g_N bytes and hand each one to the scoreboard.
  p_Consumer : process
    variable v_Lfsr : std_logic_vector(31 downto 0) := x"12345678";
    variable v_N    : natural := 0;
  begin
    w_Rd <= '0';
    tbf_await_test(w_Clk, "stream");
    while v_N < g_N loop
      wait until rising_edge(w_Clk);
      if w_Rd = '1' and w_Empty = '0' then
        sb.actual(w_Rd_Data, "fifo read data");
        v_N := v_N + 1;
      end if;
      wait for 1 ns;
      v_Lfsr := tbf_lfsr32_next(v_Lfsr);
      if v_N < g_N and v_Lfsr(16) = '1' and w_Empty = '0' then
        w_Rd <= '1';
      else
        w_Rd <= '0';
      end if;
    end loop;
    w_Rd <= '0';
    tbf_task_done;
    wait;
  end process p_Consumer;

  -- Purpose: Reset, fork the stream, then confirm the scoreboard drained.
  p_Main : process
  begin
    tbf_init("tb_tbf_fifo");
    sb.init("fifo");
    w_Rst <= '1';
    await_cycles(w_Clk, 5);
    w_Rst <= '0';
    await_cycles(w_Clk, 1);

    tbf_test("stream");
    tbf_fork(2);
    tbf_join(400 us);

    tbf_test("drain_check");
    sb.check_empty("fifo");
    check_eq(w_Empty, '1', "o_Empty");
    check_eq(w_Overflow, '0', "o_Overflow");

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
