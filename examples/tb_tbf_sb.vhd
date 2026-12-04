--------------------------------------------------------------------------------
-- tb_tbf_sb.vhd
-- In-TB model of a tagged path: 500 keys go out of order with a random wait
-- between responses. Stats must satisfy min <= mean <= max and count 500.
-- g_FAIL = 0 passes.
-- g_FAIL = 1 one response carries the wrong data (check_eq mismatch).
-- g_FAIL = 2 one response is never returned (drain lists that key).
-- g_FAIL = 3 an observe uses a key that was never expected.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_rand_pkg.all;
use tbf.tbf_sb_pkg.all;

entity tb_tbf_sb is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_sb;

architecture sim of tb_tbf_sb is

  constant c_N : natural := 500;

  shared variable sb  : t_sb_ooo;
  shared variable rng : t_tbf_rand;

begin

  tbf_watchdog(2 ms);

  -- Purpose: Check FIFO-per-key, then 500 out-of-order tagged beats.
  p_Main : process
    variable alive : boolean_vector(0 to c_N - 1);
    variable leftn : natural;
    variable pick  : integer;
    variable guard : natural;
    variable word  : std_logic_vector(15 downto 0);
  begin
    tbf_init("tb_tbf_sb");
    rng.seed_from_suite;

    tbf_test("fifo_per_key");
    sb.init("ooo");
    sb.expect(7, x"0001");
    sb.expect(7, x"0002");
    sb.expect(3, 42);
    sb.observe(3, 42);
    sb.observe(7, x"0001");
    sb.observe(7, x"0002");
    check_eq(sb.count, 3, "dup_count");
    check_eq(sb.outstanding, 0, "dup_pending");
    sb.check_empty;

    tbf_test("ooo_500");
    sb.init("ooo");
    for i in 0 to c_N - 1 loop
      alive(i) := true;
      sb.expect(i, std_logic_vector(to_unsigned(i, 16)));
    end loop;
    check_eq(sb.outstanding, c_N, "armed");
    leftn := c_N;
    while leftn > 0 loop
      pick := rng.uniform(0, c_N - 1);
      guard := 0;
      while not alive(pick) loop
        if pick = c_N - 1 then
          pick := 0;
        else
          pick := pick + 1;
        end if;
        guard := guard + 1;
        if guard > c_N then
          tbf_fail("alive scan failed");
        end if;
      end loop;
      alive(pick) := false;
      leftn := leftn - 1;
      wait for rng.uniform(1, 25) * 1 ns;
      word := std_logic_vector(to_unsigned(pick, 16));
      if g_FAIL = 1 and pick = 42 then
        word := std_logic_vector(to_unsigned(pick + 1, 16));
        sb.observe(pick, word);
      elsif g_FAIL = 2 and pick = 42 then
        null;
      else
        sb.observe(pick, word);
      end if;
    end loop;

    if g_FAIL = 3 then
      sb.observe(-1, x"0000");
    end if;

    if g_FAIL = 0 then
      check_eq(sb.count, c_N, "count");
      check_true(sb.min_lat <= sb.mean_lat, "min_le_mean");
      check_true(sb.mean_lat <= sb.max_lat, "mean_le_max");
      check_eq(sb.outstanding, 0, "outstanding");
      sb.report_stats;
      sb.check_empty;
    elsif g_FAIL = 2 then
      sb.check_empty("leftover");
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
