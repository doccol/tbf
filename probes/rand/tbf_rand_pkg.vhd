--------------------------------------------------------------------------------
-- tbf_rand_pkg.vhd  (feasibility probe, not part of the tbf core)
-- Constrained-random for plain VHDL-2008, no OSVVM.
--   t_tbf_rand  : combined Lehmer PRNG (bit-exact on every simulator), unbiased
--                 ranges, weights, exclusions, chance, normal, exponential
--   t_tbf_randc : cyclic random (each value once per cycle, random order)
--   t_tbf_cov   : value bins with at-least counts, "pick a value from an
--                 uncovered bin" for coverage-driven stimulus
-- Constraints beyond ranges, weights and exclusions are written as a plain
-- rejection loop in the testbench (see tb_rand.vhd).
-- The PRNG does not use ieee.math_real.uniform, so a seed gives the same
-- sequence on GHDL, NVC, Questa and Riviera.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;

package tbf_rand_pkg is

  type t_int_vec is array (natural range <>) of integer;

  type t_rand is protected
    procedure seed (s : integer);
    impure function next31 return natural;                       -- uniform 0 .. 2**31-1
    impure function uniform (lo, hi : integer) return integer;   -- unbiased, hi-lo < 2**31-1
    impure function chance (percent : natural) return boolean;
    impure function weighted (w : t_int_vec) return natural;     -- index, probability w(i)/sum
    impure function uniform_excl (lo, hi : integer; excl : t_int_vec) return integer;
    impure function normal (mean, sigma : real) return real;
    impure function exponential (mean : real) return real;
    impure function draws return natural;
  end protected t_rand;

  type t_randc is protected
    procedure init (lo, hi : integer; s : integer := 1);
    impure function next_value return integer;                    -- permutes, refills at cycle end
    impure function cycles return natural;
  end protected t_randc;

  type t_cov is protected
    procedure add_bin (lo, hi : integer; atleast : positive := 1);
    procedure hit (v : integer);
    impure function bins return natural;
    impure function covered_bins return natural;
    impure function all_covered return boolean;
    impure function pick_uncovered (r : integer) return integer;  -- r: any natural random
    impure function percent return natural;
  end protected t_cov;

end package tbf_rand_pkg;

package body tbf_rand_pkg is

  type t_rand is protected body
    -- Combined Lehmer generator (L'Ecuyer 1988, two Schrage steps). Integer
    -- only and 32-bit safe, so it is bit-exact on every simulator and fast.
    variable s1 : integer := 12345;
    variable s2 : integer := 67890;
    variable v_n : natural := 0;

    impure function next31 return natural is
      variable k, z : integer;
    begin
      k := s1 / 53668;
      s1 := 40014 * (s1 - k * 53668) - k * 12211;
      if s1 < 0 then s1 := s1 + 2147483563; end if;
      k := s2 / 52774;
      s2 := 40692 * (s2 - k * 52774) - k * 3791;
      if s2 < 0 then s2 := s2 + 2147483399; end if;
      z := s1 - s2;
      if z < 1 then z := z + 2147483562; end if;
      v_n := v_n + 1;
      return z - 1;                       -- 0 .. 2147483561
    end function next31;

    procedure seed (s : integer) is
      variable k : integer;
    begin
      s1 := (abs(s mod 2147483562)) + 1;
      s2 := (abs((s mod 1000003) * 7919 + 13) mod 2147483398) + 1;
      for i in 1 to 8 loop
        k := next31;
      end loop;
      v_n := 0;
    end procedure seed;

    impure function uniform (lo, hi : integer) return integer is
      variable span, limit, r : natural;
    begin
      assert hi >= lo report "tbf_rand.uniform: hi < lo" severity failure;
      if hi = lo then return lo; end if;
      span := hi - lo + 1;               -- fits, hi - lo < 2**31-1
      limit := (2147483562 / span) * span;
      loop
        r := next31;
        exit when r < limit;             -- rejection removes modulo bias
      end loop;
      return lo + (r mod span);
    end function uniform;

    impure function chance (percent : natural) return boolean is
    begin
      return uniform(0, 99) < percent;
    end function chance;

    impure function weighted (w : t_int_vec) return natural is
      variable total, pick, acc : integer := 0;
    begin
      for i in w'range loop total := total + w(i); end loop;
      assert total > 0 report "tbf_rand.weighted: weights sum to zero" severity failure;
      pick := uniform(0, total - 1);
      for i in w'range loop
        acc := acc + w(i);
        if pick < acc then return i - w'left; end if;
      end loop;
      return w'length - 1;
    end function weighted;

    impure function uniform_excl (lo, hi : integer; excl : t_int_vec) return integer is
      variable e : t_int_vec(0 to excl'length - 1);
      variable cnt : natural := 0;
      variable t, val : integer;
      variable k : integer;
    begin
      -- keep the distinct excluded values that lie inside lo .. hi, sorted
      for i in excl'range loop
        if excl(i) >= lo and excl(i) <= hi then
          t := 0;
          for j in 0 to cnt - 1 loop if e(j) = excl(i) then t := 1; end if; end loop;
          if t = 0 then e(cnt) := excl(i); cnt := cnt + 1; end if;
        end if;
      end loop;
      for i in 1 to cnt - 1 loop
        t := e(i); k := i - 1;
        while k >= 0 and e(k) > t loop e(k + 1) := e(k); k := k - 1; end loop;
        e(k + 1) := t;
      end loop;
      assert hi - lo + 1 > cnt report "tbf_rand.uniform_excl: nothing left" severity failure;
      val := uniform(lo, hi - cnt);      -- draw from the shrunken range, then skip over holes
      for i in 0 to cnt - 1 loop
        if e(i) <= val then val := val + 1; end if;
      end loop;
      return val;
    end function uniform_excl;

    impure function normal (mean, sigma : real) return real is
      variable u1, u2 : real;
    begin
      u1 := (real(next31) + 1.0) / 2147483563.0;   -- (0, 1)
      u2 := real(next31) / 2147483562.0;
      return mean + sigma * sqrt(-2.0 * log(u1)) * cos(2.0 * math_pi * u2);
    end function normal;

    impure function exponential (mean : real) return real is
    begin
      return -mean * log((real(next31) + 1.0) / 2147483563.0);
    end function exponential;

    impure function draws return natural is
    begin
      return v_n;
    end function draws;
  end protected body t_rand;

  type t_randc is protected body
    type t_ptr is access t_int_vec;
    variable v_perm : t_ptr := null;
    variable v_lo, v_n, v_left, v_cycles : natural := 0;
    variable v_rng : t_rand;

    procedure init (lo, hi : integer; s : integer := 1) is
    begin
      assert hi >= lo and hi - lo < 1048576 report "tbf_randc: bad range" severity failure;
      if v_perm /= null then deallocate(v_perm); end if;
      v_n := hi - lo + 1;
      v_perm := new t_int_vec(0 to v_n - 1);
      for i in 0 to v_n - 1 loop v_perm(i) := lo + i; end loop;
      v_left := 0;
      v_cycles := 0;
      v_rng.seed(s);
    end procedure init;

    impure function next_value return integer is
      variable j, t : integer;
      variable r : integer;
    begin
      assert v_perm /= null report "tbf_randc: not initialised" severity failure;
      if v_left = 0 then
        v_left := v_n;                   -- start a new cycle (incremental Fisher-Yates below)
        v_cycles := v_cycles + 1;
      end if;
      j := v_rng.uniform(0, v_left - 1);
      r := v_perm(j);
      v_perm(j) := v_perm(v_left - 1);
      v_perm(v_left - 1) := r;           -- drawn values collect at the tail
      v_left := v_left - 1;
      return r;
    end function next_value;

    impure function cycles return natural is
    begin
      return v_cycles;
    end function cycles;
  end protected body t_randc;

  type t_cov is protected body
    constant c_Max : natural := 256;
    variable v_lo, v_hi, v_cnt, v_min : t_int_vec(0 to c_Max - 1);
    variable v_n : natural := 0;

    procedure add_bin (lo, hi : integer; atleast : positive := 1) is
    begin
      assert v_n < c_Max report "tbf_cov: too many bins" severity failure;
      v_lo(v_n) := lo; v_hi(v_n) := hi; v_cnt(v_n) := 0; v_min(v_n) := atleast;
      v_n := v_n + 1;
    end procedure add_bin;

    procedure hit (v : integer) is
    begin
      for i in 0 to v_n - 1 loop
        if v >= v_lo(i) and v <= v_hi(i) then v_cnt(i) := v_cnt(i) + 1; end if;
      end loop;
    end procedure hit;

    impure function bins return natural is begin return v_n; end function bins;

    impure function covered_bins return natural is
      variable c : natural := 0;
    begin
      for i in 0 to v_n - 1 loop if v_cnt(i) >= v_min(i) then c := c + 1; end if; end loop;
      return c;
    end function covered_bins;

    impure function all_covered return boolean is
    begin
      return covered_bins = v_n;
    end function all_covered;

    impure function percent return natural is
    begin
      if v_n = 0 then return 100; end if;
      return (covered_bins * 100) / v_n;
    end function percent;

    impure function pick_uncovered (r : integer) return integer is
      variable k, seen : natural := 0;
      variable unc : natural := 0;
    begin
      for i in 0 to v_n - 1 loop if v_cnt(i) < v_min(i) then unc := unc + 1; end if; end loop;
      if unc = 0 then return v_lo(0); end if;
      k := r mod unc;
      for i in 0 to v_n - 1 loop
        if v_cnt(i) < v_min(i) then
          if seen = k then
            return v_lo(i) + (r / unc) mod (v_hi(i) - v_lo(i) + 1);
          end if;
          seen := seen + 1;
        end if;
      end loop;
      return v_lo(0);
    end function pick_uncovered;
  end protected body t_cov;

end package body tbf_rand_pkg;
