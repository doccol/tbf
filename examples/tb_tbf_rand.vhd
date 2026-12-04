--------------------------------------------------------------------------------
-- tb_tbf_rand.vhd
-- Self-checks for tbf_rand_pkg. Prints "RANDSIG <name> <value>" lines that
-- match data/golden_randsig.txt, and check_eq's the same integers.
-- The golden stream is seeded 1 / 2 / 7 inside the test. g_SEED is the suite
-- seed passed to tbf_init (logged, not the golden stream).
-- g_N is the draw count for statistical checks. g_FAIL = 1 breaks one bound.
-- Run: lib/tbf/run.sh ghdl tb_tbf_rand
--      lib/tbf/run.sh ghdl tb_tbf_rand g_FAIL=1
--      lib/tbf/run.sh ghdl tb_tbf_rand g_SEED=7
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;
library std;
use std.textio.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_rand_pkg.all;

entity tb_tbf_rand is
  generic (
    g_N    : natural := 100000;
    g_FAIL : integer := 0;
    g_SEED : integer := 1
  );
end entity tb_tbf_rand;

architecture RTL of tb_tbf_rand is
  procedure sig (name : string; v : integer) is
    variable l : line;
  begin
    write(l, string'("RANDSIG " & name & " " & integer'image(v)));
    writeline(output, l);
  end procedure;
begin
  p_Test : process
    variable r, r2 : t_tbf_rand;
    variable rc : t_tbf_randc;
    variable cv, cv2 : t_tbf_cov;
    variable v, k : integer;
    variable cnt : t_tbf_int_vec(0 to 9) := (others => 0);
    variable wc  : t_tbf_int_vec(0 to 2) := (others => 0);
    variable seen : t_tbf_int_vec(0 to 15) := (others => 0);
    variable ex : t_tbf_int_vec(0 to 3) := (3, 5, 7, 20);
    variable sum, sum2, m : real := 0.0;
    variable ok : boolean;
    variable n_draws : natural;
    variable ts : integer := 0;
    variable slv_a, slv_b : std_logic_vector(31 downto 0);
    variable slv8_len : std_logic_vector(7 downto 0);
    variable slv64 : std_logic_vector(63 downto 0);
    variable u8 : unsigned(7 downto 0);
    variable s8 : signed(7 downto 0);
    variable slv8 : std_logic_vector(7 downto 0);
    variable u40 : unsigned(39 downto 0);
  begin
    tbf_init("tb_tbf_rand", seed => g_SEED);
    check_eq(tbf_seed, g_SEED, "tbf_seed");

    tbf_test("determinism_and_golden");
    check_eq(r.last_seed, 1, "default last_seed");
    ts := tbf_test_seed;
    check_true(ts /= 0, "test_seed nonzero");
    check_eq(tbf_test_seed, ts, "test_seed stable");
    r.seed(1); r2.seed(1);
    for i in 1 to 100 loop
      check_eq(r.next31, r2.next31, "same seed same stream");
    end loop;
    r.seed(1);  sig("seed1_a", r.next31); sig("seed1_b", r.next31); sig("seed1_c", r.next31);
    check_eq(r.last_seed, 1, "golden seed 1");
    r.seed(1);
    check_eq(r.next31, 1024317005, "seed1_a");
    check_eq(r.next31, 787001837, "seed1_b");
    check_eq(r.next31, 1845737699, "seed1_c");
    r2.seed(2); sig("seed2_a", r2.next31);
    r2.seed(2);
    check_eq(r2.next31, 776850758, "seed2_a");
    r.seed(1);
    k := r.next31;
    check_ne(k, r2.next31, "different seeds differ");
    r.seed(7);
    for i in 1 to 1000 loop v := r.uniform(0, 1000); end loop;
    sig("seed7_after1000", v);
    check_eq(v, 608, "seed7_after1000");
    r.seed_from_test;
    check_eq(r.last_seed, ts, "seed_from_test");
    r.seed_from_suite;
    check_eq(r.last_seed, g_SEED, "seed_from_suite");

    tbf_test("uniform_range_and_balance");
    check_ne(tbf_test_seed, ts, "different test names differ");
    r.seed(11);
    for i in 1 to g_N loop
      v := r.uniform(0, 9);
      check_in_range(v, 0, 9 + g_FAIL * (-1), "uniform bound");   -- g_FAIL=1 makes 9 illegal
      cnt(v) := cnt(v) + 1;
    end loop;
    for i in 0 to 9 loop
      check_in_range(cnt(i), g_N / 10 - g_N / 50, g_N / 10 + g_N / 50, "bucket " & integer'image(i));
    end loop;
    v := r.uniform(-5, -5); check_eq(v, -5, "single value range");
    v := r.uniform(-1000000, 1000000);
    check_in_range(v, -1000000, 1000000, "signed range");

    tbf_test("weighted");
    r.seed(5);
    for i in 1 to g_N loop
      k := r.weighted((70, 20, 10));
      wc(k) := wc(k) + 1;
    end loop;
    check_in_range(wc(0), g_N * 68 / 100, g_N * 72 / 100, "w 70%");
    check_in_range(wc(1), g_N * 18 / 100, g_N * 22 / 100, "w 20%");
    check_in_range(wc(2), g_N *  8 / 100, g_N * 12 / 100, "w 10%");

    tbf_test("exclusions");
    r.seed(9);
    for i in 1 to g_N loop
      v := r.uniform_excl(0, 15, ex);
      check_true(v /= 3 and v /= 5 and v /= 7 and v >= 0 and v <= 15, "excluded value drawn");
      seen(v) := seen(v) + 1;
    end loop;
    for i in 0 to 15 loop
      if i /= 3 and i /= 5 and i /= 7 then
        check_true(seen(i) > g_N / 40, "value " & integer'image(i) & " reachable");
      end if;
    end loop;

    tbf_test("randc_permutation");
    rc.init(0, 15, 3);
    for c in 1 to 3 loop
      seen := (others => 0);
      for i in 1 to 16 loop
        v := rc.next_value;
        seen(v) := seen(v) + 1;
        if c = 1 then sig("randc_c1_" & integer'image(i), v); end if;
      end loop;
      ok := true;
      for i in 0 to 15 loop if seen(i) /= 1 then ok := false; end if; end loop;
      check_true(ok, "cycle " & integer'image(c) & " is a permutation");
    end loop;
    check_eq(rc.cycles, 3, "three cycles");
    rc.init(0, 15, 3);
    check_eq(rc.next_value, 15, "randc_c1_1");
    check_eq(rc.next_value, 4, "randc_c1_2");
    check_eq(rc.next_value, 3, "randc_c1_3");
    check_eq(rc.next_value, 7, "randc_c1_4");
    check_eq(rc.next_value, 6, "randc_c1_5");
    check_eq(rc.next_value, 11, "randc_c1_6");
    check_eq(rc.next_value, 0, "randc_c1_7");
    check_eq(rc.next_value, 12, "randc_c1_8");
    check_eq(rc.next_value, 10, "randc_c1_9");
    check_eq(rc.next_value, 8, "randc_c1_10");
    check_eq(rc.next_value, 1, "randc_c1_11");
    check_eq(rc.next_value, 2, "randc_c1_12");
    check_eq(rc.next_value, 13, "randc_c1_13");
    check_eq(rc.next_value, 9, "randc_c1_14");
    check_eq(rc.next_value, 5, "randc_c1_15");
    check_eq(rc.next_value, 14, "randc_c1_16");

    tbf_test("normal_and_exponential");
    r.seed(21);
    for i in 1 to g_N loop
      sum := sum + r.normal(10.0, 2.0);
    end loop;
    m := sum / real(g_N);
    check_near(m, 10.0, 0.05, "normal mean");
    sum := 0.0; sum2 := 0.0;
    for i in 1 to g_N loop
      sum := sum + r.exponential(4.0);
    end loop;
    check_near(sum / real(g_N), 4.0, 0.1, "exponential mean");

    tbf_test("constraint_by_rejection");
    -- constraint: x even, x not a multiple of 3, 0 <= x < 100 (written as a plain loop)
    r.seed(33);
    for i in 1 to 1000 loop
      loop
        v := r.uniform(0, 99);
        exit when (v mod 2 = 0) and (v mod 3 /= 0);
      end loop;
      check_true((v mod 2 = 0) and (v mod 3 /= 0), "constraint holds");
    end loop;

    tbf_test("coverage_closure");
    -- 32 bins of width 8 over 0..255: pure random vs coverage-driven
    for b in 0 to 31 loop cv.add_bin(b * 8, b * 8 + 7, 2); cv2.add_bin(b * 8, b * 8 + 7, 2); end loop;
    r.seed(77);
    n_draws := 0;
    while not cv.all_covered and n_draws < 100000 loop
      cv.hit(r.uniform(0, 255)); n_draws := n_draws + 1;
    end loop;
    report "pure random needed " & integer'image(n_draws) & " draws for 32 bins x2";
    sig("cov_random_draws", n_draws);
    check_eq(n_draws, 190, "cov_random_draws");
    k := n_draws;
    r.seed(77);
    n_draws := 0;
    while not cv2.all_covered and n_draws < 100000 loop
      cv2.hit(cv2.pick_uncovered(r.next31)); n_draws := n_draws + 1;
    end loop;
    report "coverage-driven needed " & integer'image(n_draws) & " draws";
    sig("cov_driven_draws", n_draws);
    check_eq(n_draws, 64, "driven closure is minimal (32 bins x 2)");
    check_true(n_draws < k, "driven beats pure random");
    check_eq(cv2.percent, 100, "percent");

    tbf_test("speed_1M");
    r.seed(99);
    k := 0;
    for i in 1 to 1000000 loop k := k + (r.uniform(0, 255) mod 2); end loop;
    sig("speed_parity_sum", k);
    check_eq(k, 499628, "speed_parity_sum");
    check_in_range(k, 495000, 505000, "1M draws parity");

    tbf_test("vector_helpers");
    r.seed(13);
    slv_a := r.rand_slv(32);
    slv8_len := r.rand_slv(8);
    slv64 := r.rand_slv(64);
    check_eq(slv8_len'length, 8, "rand_slv 8");
    check_eq(slv_a'length, 32, "rand_slv 32");
    check_eq(slv64'length, 64, "rand_slv 64");
    r.seed(13);
    slv_b := r.rand_slv(32);
    check_eq(slv_a, slv_b, "re-seed 13 repeats rand_slv(32)");
    r.seed(13);
    for i in 1 to 1000 loop
      u8 := r.uniform(to_unsigned(2, 8), to_unsigned(9, 8));
      check_in_range(to_integer(u8), 2, 9, "unsigned 2..9");
      s8 := r.uniform(to_signed(-4, 8), to_signed(5, 8));
      check_in_range(to_integer(s8), -4, 5, "signed -4..5");
      slv8 := r.uniform(std_logic_vector(to_unsigned(2, 8)), std_logic_vector(to_unsigned(9, 8)));
      check_in_range(to_integer(unsigned(slv8)), 2, 9, "slv 2..9");
    end loop;
    r.seed(13);
    for i in 1 to 200 loop
      u40 := r.uniform(to_unsigned(0, 40), to_unsigned(20, 40));
      check_in_range(to_integer(u40), 0, 20, "unsigned 40-bit 0..20");
    end loop;

    tbf_test("determinism_and_golden");
    check_eq(tbf_test_seed, ts, "re-enter same test name");

    tbf_finish;
    wait;
  end process;
end architecture RTL;
