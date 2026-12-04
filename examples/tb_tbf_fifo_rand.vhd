--------------------------------------------------------------------------------
-- tb_tbf_fifo_rand.vhd
-- Random stimulus for byte_fifo. The producer writes with weight 60/40
-- (write/idle) and closes four data-byte bins by pick_uncovered. The consumer
-- reads on its own stream (same test seed, one draw discarded). An in-order
-- scoreboard named "fifo" checks every byte.
-- g_FAULT = 0 passes. g_FAULT = 1 adds one to the 37th expected byte, so the
-- run stops on TBF FAIL tb_tbf_fifo_rand.stream and the line carries seed=
-- (default 42) plus the scoreboard name fifo.
-- Run: lib/tbf/run.sh ghdl tb_tbf_fifo_rand
--      lib/tbf/run.sh ghdl tb_tbf_fifo_rand g_FAULT=1
--      lib/tbf/run.sh ghdl tb_tbf_fifo_rand g_SEED=7
-- Watchdog bound is 500 us. Clock period is 10 ns.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_queue_pkg.all;
use tbf.tbf_rand_pkg.all;
use tbf.tbf_hal_pkg.all;

entity tb_tbf_fifo_rand is
  generic (
    g_FAULT : integer := 0;
    g_DEPTH : positive := 8;
    g_N     : positive := 200;
    g_SEED  : integer := 42
  );
end entity tb_tbf_fifo_rand;

architecture RTL of tb_tbf_fifo_rand is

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
  shared variable cv : t_tbf_cov;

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

  -- Purpose: Push g_N random bytes when the FIFO has room.
  -- Weight 60 write / 40 idle. Until the four data bins are covered, the
  -- byte comes from pick_uncovered so closure does not depend on luck.
  p_Producer : process
    variable r      : t_tbf_rand;
    variable v_Byte : std_logic_vector(7 downto 0);
    variable v_Exp  : std_logic_vector(7 downto 0);
    variable v_N    : natural := 0;
    variable v_Val  : integer;
  begin
    w_Wr <= '0';
    tbf_await_test(w_Clk, "stream");
    r.seed_from_test;
    while v_N < g_N loop
      wait until rising_edge(w_Clk);
      wait for 1 ns;
      if w_Full = '0' and r.weighted(t_tbf_int_vec'(60, 40)) = 0 then
        if not cv.all_covered then
          v_Val := cv.pick_uncovered(r.next31);
          v_Byte := std_logic_vector(to_unsigned(v_Val, 8));
        else
          v_Byte := r.rand_slv(8);
        end if;
        cv.hit(to_integer(unsigned(v_Byte)));
        v_Exp := v_Byte;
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

  -- Purpose: Pop g_N bytes. Own RNG: same test seed, one draw thrown away,
  -- so this process does not replay the producer stream.
  p_Consumer : process
    variable r   : t_tbf_rand;
    variable v_N : natural := 0;
    variable v_Toss : integer;
  begin
    w_Rd <= '0';
    tbf_await_test(w_Clk, "stream");
    r.seed(tbf_test_seed);
    v_Toss := r.next31;
    while v_N < g_N loop
      wait until rising_edge(w_Clk);
      if w_Rd = '1' and w_Empty = '0' then
        sb.actual(w_Rd_Data, "fifo read data");
        v_N := v_N + 1;
      end if;
      wait for 1 ns;
      if v_N < g_N and w_Empty = '0' and r.weighted(t_tbf_int_vec'(60, 40)) = 0 then
        w_Rd <= '1';
      else
        w_Rd <= '0';
      end if;
    end loop;
    w_Rd <= '0';
    tbf_task_done;
    wait;
  end process p_Consumer;

  -- Purpose: Reset, fork the random stream, then confirm drain and coverage.
  p_Main : process
    -- Fault hook: no-op unless fork NVC has TBF_CAP_FAULT and TBF_FAULT_SPEC is set.
    variable v_FaultRc : integer;
  begin
    tbf_init("tb_tbf_fifo_rand", seed => g_SEED);
    v_FaultRc := tbf_fault_load("*");
    sb.init("fifo");
    cv.add_bin(0, 63, 1);
    cv.add_bin(64, 127, 1);
    cv.add_bin(128, 191, 1);
    cv.add_bin(192, 255, 1);

    w_Rst <= '1';
    await_cycles(w_Clk, 5);
    w_Rst <= '0';
    await_cycles(w_Clk, 1);

    tbf_test("stream");
    tbf_fork(2);
    tbf_join(400 us);

    tbf_test("cover_and_drain");
    sb.check_empty("fifo");
    check_eq(w_Empty, '1', "o_Empty");
    check_eq(w_Overflow, '0', "o_Overflow");
    check_true(cv.all_covered, "data bins covered");
    check_eq(cv.percent, 100, "coverage percent");

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
