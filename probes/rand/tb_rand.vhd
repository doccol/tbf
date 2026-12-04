--------------------------------------------------------------------------------
-- tb_rand.vhd (probe): self-checks for the tbf_rand_pkg sketch.
-- Prints "RANDSIG <name> <value>" lines; the runner diffs them across
-- simulators to prove the sequences are bit-identical.
-- g_N is the draw count for statistical checks. g_FAIL = 1 breaks one bound.
--------------------------------------------------------------------------------
library ieee;
use ieee.math_real.all;
library std;
use std.textio.all;
library tbf;
use tbf.tbf_pkg.all;
use work.tbf_rand_pkg.all;

entity tb_rand is
  generic (g_N : natural := 100000; g_FAIL : integer := 0);
end entity;

architecture sim of tb_rand is
  procedure sig (name : string; v : integer) is
    variable l : line;
  begin
    write(l, "RANDSIG " & name & " " & integer'image(v));
    writeline(output, l);
  end procedure;
begin
  p_Test : process
    variable r, r2 : t_rand;
    variable rc : t_randc;
    variable cv, cv2 : t_cov;
    variable v, k : integer;
    variable cnt : t_int_vec(0 to 9) := (others => 0);
    variable wc  : t_int_vec(0 to 2) := (others => 0);
    variable seen : t_int_vec(0 to 15) := (others => 0);
    variable ex : t_int_vec(0 to 3) := (3, 5, 7, 20);
    variable sum, sum2, m, sd : real := 0.0;
    variable ok : boolean;
    variable n_draws : natural;
  begin
    tbf_init("tb_rand");

    tbf_test("determinism_and_golden");
    r.seed(1); r2.seed(1);
    for i in 1 to 100 loop
      check_eq(r.next31, r2.next31, "same seed same stream");
    end loop;
    r.seed(1);  sig("seed1_a", r.next31); sig("seed1_b", r.next31); sig("seed1_c", r.next31);
    r2.seed(2); sig("seed2_a", r2.next31);
    r.seed(1);
    k := r.next31;
    check_ne(k, r2.next31, "different seeds differ");
    r.seed(7);
    for i in 1 to 1000 loop v := r.uniform(0, 1000); end loop;
    sig("seed7_after1000", v);

    tbf_test("uniform_range_and_balance");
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
    check_in_range(k, 495000, 505000, "1M draws parity");
    tbf_finish;
    wait;
  end process;
end architecture;
