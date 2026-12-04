--------------------------------------------------------------------------------
-- tb_tbf_core.vhd
-- Self-check for the tbf core: every check_eq overload, a clocked wait_until,
-- and a two-task fork/join. Clock period is 10 ns.
-- g_FAIL = 0 runs the passing suite and exits 0.
-- g_FAIL = 1 adds deliberate_fail (x"A5" vs x"A4") so the run stops on
--   TBF FAIL tb_tbf_core.deliberate_fail.
-- g_FAIL = 2 waits 1 us for a signal that stays '0'.
-- g_FAIL = 3 adds wide_fail: a 48-bit check_eq against a natural that differs
--   only above bit 31, so the run stops on TBF FAIL tb_tbf_core.wide_fail.
-- g_FAIL = 4 adds match_fail: check_match with a don't-care pattern that
--   differs in a cared-about bit, so the run stops on TBF FAIL tb_tbf_core.match_fail.
-- Elaborate with -gg_FAIL=0 (ghdl/nvc). Watchdog bound is 100 us.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;

entity tb_tbf_core is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_core;

architecture RTL of tb_tbf_core is

  signal w_Clk   : std_logic := '0';
  signal w_Flag  : std_logic := '0';
  signal w_Vec   : std_logic_vector(3 downto 0) := x"0";
  signal w_Count : integer := 0;
  signal w_Stuck : std_logic := '0';

begin

  -- Purpose: Free-running 10 ns clock (5 ns low, 5 ns high).
  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  tbf_watchdog(100 us);

  -- Purpose: After five rising edges, publish the values the await test samples.
  p_Arm : process
  begin
    await_cycles(w_Clk, 5);
    w_Flag  <= '1';
    w_Vec   <= x"5";
    w_Count <= 7;
    wait;
  end process p_Arm;

  -- Purpose: Join-barrier task A. Wakes when the fork_join test is current.
  p_Task_A : process
  begin
    tbf_await_test(w_Clk, "fork_join");
    await_cycles(w_Clk, 3);
    tbf_task_done;
    wait;
  end process p_Task_A;

  -- Purpose: Join-barrier task B. Wakes when the fork_join test is current.
  p_Task_B : process
  begin
    tbf_await_test(w_Clk, "fork_join");
    await_cycles(w_Clk, 4);
    tbf_task_done;
    wait;
  end process p_Task_B;

  -- Purpose: Drive the passing suite, then the optional deliberate failure.
  p_Main : process
    variable v_Slv : std_logic_vector(7 downto 0);
    variable v_Uns : unsigned(7 downto 0);
    variable v_Sig : signed(7 downto 0);
    variable v_Bad : std_logic_vector(7 downto 0);
    variable v_W32 : std_logic_vector(31 downto 0);
    variable v_W64 : std_logic_vector(63 downto 0);
    variable v_U48 : unsigned(47 downto 0);
    variable v_S32 : signed(31 downto 0);
    variable v_S40 : signed(39 downto 0);
  begin
    tbf_init("tb_tbf_core");
    tbf_test("checks_pass");
    v_Slv := x"A5";
    v_Uns := x"A5";
    v_Sig := x"05";
    check_eq(v_Slv, std_logic_vector'(x"A5"), "slv");
    check_eq(v_Slv, 165, "slv_nat");
    check_eq(v_Uns, unsigned'(x"A5"), "unsigned");
    check_eq(v_Uns, 165, "unsigned_nat");
    check_eq(v_Sig, signed'(x"05"), "signed");
    check_eq(v_Sig, 5, "signed_int");
    check_eq(42, 42, "integer");
    check_eq('1', '1', "std_logic");
    check_eq(true, true, "boolean");
    check_eq(string'("tbf"), string'("tbf"), "string");
    check_eq(10 ns, 10 ns, "time");
    check_ne(v_Slv, x"5A", "ne_slv");
    check_ne(1, 2, "ne_int");
    check_ne('1', '0', "ne_sl");
    check_true(true, "true");
    check_false(false, "false");
    check_near(1.0, 1.01, 0.02, "near");
    check_in_range(5, 0, 9, "range");

    tbf_test("await_and_wait_until");
    wait_until_eq(w_Clk, w_Flag, '1', 1 us, "w_Flag");
    wait_until_eq(w_Clk, w_Vec, std_logic_vector'(x"5"), 1 us, "w_Vec");
    wait_until_eq(w_Clk, w_Count, 7, 1 us, "w_Count");
    await_rising(w_Clk);
    await_falling(w_Clk);

    tbf_test("fork_join");
    tbf_fork(2);
    tbf_join(10 us);

    -- Regression (review/questa-20261204): check_eq of a 32-bit or wider
    -- vector against a natural/integer used to fail even when equal.
    tbf_test("wide_checks");
    v_W32 := x"00000005";
    v_W64 := x"00000000_7FFFFFFF";
    v_U48 := x"0000_0000_002A";
    v_S32 := to_signed(-3, 32);
    v_S40 := to_signed(integer'low, 40);
    check_eq(v_W32, 5, "slv32_nat");
    check_eq(v_W64, natural'high, "slv64_nat_high");
    check_eq(v_U48, 42, "unsigned48_nat");
    check_eq(v_S32, -3, "signed32_int");
    check_eq(v_S40, integer'low, "signed40_int_low");
    check_ne(v_W32, x"00000006", "ne_slv32");

    tbf_test("match_checks");
    check_match(std_logic_vector'(x"A5"), std_logic_vector'("1010--01"), "match_slv");
    check_match(unsigned'(x"3C"), unsigned'("--11110-"), "match_unsigned");
    check_match('1', '-', "match_sl");

    if g_FAIL = 1 then
      tbf_test("deliberate_fail");
      v_Bad := x"A5";
      check_eq(v_Bad, x"A4", "demo_byte");
    elsif g_FAIL = 2 then
      tbf_test("timeout_fail");
      wait_until_eq(w_Clk, w_Stuck, '1', 1 us, "w_Stuck");
    elsif g_FAIL = 3 then
      tbf_test("wide_fail");
      v_U48 := x"0001_0000_0005";
      check_eq(v_U48, 5, "unsigned48_high_bit");
    elsif g_FAIL = 4 then
      tbf_test("match_fail");
      check_match(std_logic_vector'(x"A5"), std_logic_vector'("1011----"), "match_bit4");
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
