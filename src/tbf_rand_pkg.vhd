--------------------------------------------------------------------------------
-- tbf_rand_pkg.vhd
-- Constrained-random for the tbf core. VHDL-2008 only, no vendor attributes.
-- Three protected types:
--   t_tbf_rand  : combined Lehmer PRNG (L'Ecuyer 1988, two Schrage steps),
--                 integer-only and bit-identical on GHDL, NVC and Questa.
--                 Not cryptographic. Period is about 2**61. Unbiased ranges,
--                 weights, exclusions, chance, normal, exponential, and
--                 std_logic_vector / unsigned / signed draws.
--   t_tbf_randc : cyclic random (each value once per cycle, random order).
--   t_tbf_cov   : a flat bin list with at-least counts. pick_uncovered draws
--                 a value from a bin that has not hit its minimum yet.
-- Constraints past ranges, weights and exclusions are a rejection loop in the
-- testbench (see examples/tb_tbf_rand.vhd and examples/tb_tbf_fifo_rand.vhd).
-- The generator does not call ieee.math_real.uniform. tbf_init logs the suite
-- seed into tbf_summary.json, the TBF SUMMARY line and every TBF FAIL line
-- (seed= and test_seed=). Reproduce a run with that seed.
-- Analyse this package after tbf_pkg, in the same library.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;

library tbf;
use work.tbf_pkg.all;
use std.textio.all;

package tbf_rand_pkg is

  type t_tbf_int_vec is array (natural range <>) of integer;

  type t_tbf_rand is protected
    procedure seed (s : integer);
    impure function next31 return natural;                       -- uniform 0 .. 2147483561
    impure function uniform (lo, hi : integer) return integer;   -- unbiased, hi-lo < 2**31-1
    impure function chance (percent : natural) return boolean;
    impure function weighted (w : t_tbf_int_vec) return natural; -- index, probability w(i)/sum
    impure function uniform_excl (lo, hi : integer; excl : t_tbf_int_vec) return integer;
    impure function normal (mean, sigma : real) return real;
    impure function exponential (mean : real) return real;
    impure function draws return natural;
    impure function last_seed return integer;                    -- argument of the last seed(); 1 before any call
    procedure seed_from_suite;                                   -- seed(tbf_seed)
    procedure seed_from_test;                                    -- seed(tbf_test_seed)
    impure function rand_slv (width : positive) return std_logic_vector;
    impure function rand_unsigned (width : positive) return unsigned;
    impure function rand_signed (width : positive) return signed;
    impure function uniform (lo, hi : unsigned) return unsigned;
    impure function uniform (lo, hi : signed) return signed;
    impure function uniform (lo, hi : std_logic_vector) return std_logic_vector;
  end protected t_tbf_rand;

  type t_tbf_randc is protected
    procedure init (lo, hi : integer; s : integer := 1);
    impure function next_value return integer;                    -- permutes, refills at cycle end
    impure function cycles return natural;
  end protected t_tbf_randc;

  type t_tbf_cov is protected
    procedure add_bin (lo, hi : integer; atleast : positive := 1);
    procedure hit (v : integer);
    impure function bins return natural;
    impure function covered_bins return natural;
    impure function all_covered return boolean;
    impure function pick_uncovered (r : integer) return integer;  -- r: any natural random
    impure function percent return natural;
  end protected t_tbf_cov;

  -- Coverage v2. Integer bins only. One registry, published into
  -- tbf_summary.json as "coverage" when at least one coverpoint exists.
  -- Each object keeps name, kind, bins, hit, pct, goal, and "missed":
  -- up to 8 zero-hit bins as {"lo","hi"}. "missed_more" is true when
  -- that list was cut. A closed point has "missed": [].
  -- Define every bin before the cross. A cross bin is one pair of bin
  -- indices; tbf_cx_ignore drops a pair from the product. Sample with
  -- tbf_cov_sample so both points and the cross update together.
  -- tbf_cov_goal is opt-in: tbf_cov_check fails (check_true, what = name)
  -- when covered bins * 100 is below goal * bins.
  procedure tbf_cp_bin (name : string; lo, hi : integer);
  procedure tbf_cp_sample (name : string; v : integer);
  procedure tbf_cx_def (name, point_a, point_b : string);
  procedure tbf_cx_ignore (name : string; bin_a, bin_b : natural);
  procedure tbf_cov_sample (point_a : string; va : integer; point_b : string; vb : integer);
  procedure tbf_cov_goal (name : string; goal_pct : natural);
  procedure tbf_cov_check;
  impure function tbf_cov_pct (name : string) return natural;
  impure function tbf_cov_bins (name : string) return natural;
  impure function tbf_cov_hit (name : string) return natural;

end package tbf_rand_pkg;

package body tbf_rand_pkg is

  type t_tbf_rand is protected body
    -- Combined Lehmer generator (L'Ecuyer 1988, two Schrage steps). Integer
    -- only and 32-bit safe, so it is bit-exact on every simulator and fast.
    variable s1 : integer := 12345;
    variable s2 : integer := 67890;
    variable v_n : natural := 0;
    variable v_last_seed : integer := 1;
    variable v_bit_hold : integer := 0;
    variable v_bit_left : natural := 0;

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
      variable k, a : integer;
      variable prod : unsigned(63 downto 0);
    begin
      v_last_seed := s;
      s1 := (abs(s mod 2147483562)) + 1;
      -- Same value as abs((s mod 1000003) * 7919 + 13) mod 2147483398.
      -- The product fits in a VHDL integer only for |s mod 1000003| <= 271180.
      a := s mod 1000003;
      if a >= -271180 and a <= 271180 then
        s2 := (abs(a * 7919 + 13) mod 2147483398) + 1;
      else
        if a >= 0 then
          prod := resize(to_unsigned(a, 32) * to_unsigned(7919, 32), 64) + to_unsigned(13, 64);
        else
          prod := resize(to_unsigned(-a, 32) * to_unsigned(7919, 32), 64) - to_unsigned(13, 64);
        end if;
        -- The remainder is < 2147483398 < 2**31, so narrowing to 31 bits before
        -- TO_INTEGER is exact (and avoids Questa vcom-1626 64-bit truncation).
        s2 := to_integer(resize(prod mod to_unsigned(2147483398, 64), 31)) + 1;
      end if;
      for i in 1 to 8 loop
        k := next31;
      end loop;
      v_n := 0;
      v_bit_left := 0;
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

    impure function weighted (w : t_tbf_int_vec) return natural is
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

    impure function uniform_excl (lo, hi : integer; excl : t_tbf_int_vec) return integer is
      variable e : t_tbf_int_vec(0 to excl'length - 1);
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

    impure function last_seed return integer is
    begin
      return v_last_seed;
    end function last_seed;

    procedure seed_from_suite is
    begin
      seed(tbf_seed);
    end procedure seed_from_suite;

    procedure seed_from_test is
    begin
      seed(tbf_test_seed);
    end procedure seed_from_test;

    -- LSB first. Bits 0..30 of each next31 draw, then the next draw.
    impure function rand_slv (width : positive) return std_logic_vector is
      variable r : std_logic_vector(width - 1 downto 0);
      variable b : integer;
    begin
      for i in 0 to width - 1 loop
        if v_bit_left = 0 then
          v_bit_hold := next31;
          v_bit_left := 31;
        end if;
        b := v_bit_hold mod 2;
        v_bit_hold := v_bit_hold / 2;
        v_bit_left := v_bit_left - 1;
        if b = 1 then
          r(i) := '1';
        else
          r(i) := '0';
        end if;
      end loop;
      return r;
    end function rand_slv;

    impure function rand_unsigned (width : positive) return unsigned is
    begin
      return unsigned(rand_slv(width));
    end function rand_unsigned;

    impure function rand_signed (width : positive) return signed is
    begin
      return signed(rand_slv(width));
    end function rand_signed;

    impure function uniform (lo, hi : unsigned) return unsigned is
      variable span : unsigned(lo'length - 1 downto 0);
      variable v : unsigned(lo'length - 1 downto 0);
      variable upper_clear : boolean;
      variable n : integer;
    begin
      assert lo'length = hi'length report "tbf_rand.uniform: length mismatch" severity failure;
      assert hi >= lo report "tbf_rand.uniform: hi < lo" severity failure;
      if hi = lo then
        return hi;
      end if;
      if lo'length <= 30 then
        return to_unsigned(uniform(to_integer(lo), to_integer(hi)), lo'length);
      end if;
      span := hi - lo;
      upper_clear := true;
      for i in 30 to span'high loop
        if span(i) /= '0' then
          upper_clear := false;
        end if;
      end loop;
      if upper_clear then
        n := uniform(0, to_integer(span(29 downto 0)));
        return lo + to_unsigned(n, lo'length);
      end if;
      loop
        v := rand_unsigned(lo'length);
        exit when v >= lo and v <= hi;
      end loop;
      return v;
    end function uniform;

    impure function uniform (lo, hi : signed) return signed is
      variable v : signed(lo'length - 1 downto 0);
    begin
      assert lo'length = hi'length report "tbf_rand.uniform: length mismatch" severity failure;
      assert hi >= lo report "tbf_rand.uniform: hi < lo" severity failure;
      if hi = lo then
        return hi;
      end if;
      if lo'length <= 30 then
        return to_signed(uniform(to_integer(lo), to_integer(hi)), lo'length);
      end if;
      loop
        v := rand_signed(lo'length);
        exit when v >= lo and v <= hi;
      end loop;
      return v;
    end function uniform;

    impure function uniform (lo, hi : std_logic_vector) return std_logic_vector is
    begin
      return std_logic_vector(uniform(unsigned(lo), unsigned(hi)));
    end function uniform;

  end protected body t_tbf_rand;

  type t_tbf_randc is protected body
    type t_ptr is access t_tbf_int_vec;
    variable v_perm : t_ptr := null;
    variable v_lo, v_n, v_left, v_cycles : natural := 0;
    variable v_rng : t_tbf_rand;

    procedure init (lo, hi : integer; s : integer := 1) is
    begin
      assert hi >= lo and hi - lo < 1048576 report "tbf_randc: bad range" severity failure;
      if v_perm /= null then deallocate(v_perm); end if;
      v_n := hi - lo + 1;
      v_perm := new t_tbf_int_vec(0 to v_n - 1);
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
  end protected body t_tbf_randc;

  type t_tbf_cov is protected body
    constant c_Max : natural := 256;
    variable v_lo, v_hi, v_cnt, v_min : t_tbf_int_vec(0 to c_Max - 1);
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
  end protected body t_tbf_cov;

  -- Coverage v2 registry. State lives in a protected type so the package
  -- body can hold one shared variable (NVC rejects that object in the
  -- package specification). The JSON array is pushed into tbf_ctrl; this
  -- package is analysed after tbf_pkg, and tbf_ctrl_pkg does not see it.
  constant c_Cov_Name : natural := 40;
  constant c_Cov_Pt   : natural := 8;
  constant c_Cov_Bin  : natural := 32;
  constant c_Cov_X    : natural := 4;
  constant c_Cov_Ign  : natural := 16;
  constant c_Cov_Cell : natural := 256;
  -- Zero-hit bins published per coverpoint or cross. The rest set missed_more.
  constant c_Missed_Cap : natural := 8;
  constant c_Cov_Json : natural := 12000;

  function f_cov_u (n : natural) return string is
    variable s : string(1 to 10);
    variable v : natural := n;
    variable i : natural := 10;
  begin
    if n = 0 then
      return "0";
    end if;
    while v > 0 loop
      s(i) := character'val(character'pos('0') + (v mod 10));
      v := v / 10;
      i := i - 1;
    end loop;
    return s(i + 1 to 10);
  end function f_cov_u;

  type t_covdb is protected
    procedure cp_bin (name : string; lo, hi : integer);
    procedure cp_sample (name : string; v : integer);
    procedure cx_def (name, point_a, point_b : string);
    procedure cx_ignore (name : string; bin_a, bin_b : natural);
    procedure sample2 (point_a : string; va : integer; point_b : string; vb : integer);
    procedure goal (name : string; goal_pct : natural);
    procedure check_goals;
    impure function pct_of (name : string) return natural;
    impure function bins_of (name : string) return natural;
    impure function hit_of (name : string) return natural;
  end protected t_covdb;

  type t_covdb is protected body
    type t_pt is record
      used     : boolean;
      nlen     : natural;
      nm       : string(1 to c_Cov_Name);
      nbin     : natural;
      lo       : t_tbf_int_vec(0 to c_Cov_Bin - 1);
      hi       : t_tbf_int_vec(0 to c_Cov_Bin - 1);
      cnt      : t_tbf_int_vec(0 to c_Cov_Bin - 1);
      goal     : natural;
      has_goal : boolean;
    end record;

    type t_pt_arr is array (0 to c_Cov_Pt - 1) of t_pt;

    type t_xs is record
      used     : boolean;
      nlen     : natural;
      nm       : string(1 to c_Cov_Name);
      ia       : natural;
      ib       : natural;
      na       : natural;
      nb       : natural;
      nign     : natural;
      ign_a    : t_tbf_int_vec(0 to c_Cov_Ign - 1);
      ign_b    : t_tbf_int_vec(0 to c_Cov_Ign - 1);
      goal     : natural;
      has_goal : boolean;
    end record;

    type t_xs_arr is array (0 to c_Cov_X - 1) of t_xs;
    type t_cell is array (0 to c_Cov_X - 1, 0 to c_Cov_Cell - 1) of natural;

    function f_blank_pt return t_pt is
      variable r : t_pt;
    begin
      r.used := false;
      r.nlen := 0;
      for i in r.nm'range loop
        r.nm(i) := ' ';
      end loop;
      r.nbin := 0;
      r.lo := (others => 0);
      r.hi := (others => 0);
      r.cnt := (others => 0);
      r.goal := 0;
      r.has_goal := false;
      return r;
    end function f_blank_pt;

    function f_blank_xs return t_xs is
      variable r : t_xs;
    begin
      r.used := false;
      r.nlen := 0;
      for i in r.nm'range loop
        r.nm(i) := ' ';
      end loop;
      r.ia := 0;
      r.ib := 0;
      r.na := 0;
      r.nb := 0;
      r.nign := 0;
      r.ign_a := (others => 0);
      r.ign_b := (others => 0);
      r.goal := 0;
      r.has_goal := false;
      return r;
    end function f_blank_xs;

    variable v_pt   : t_pt_arr;
    variable v_xs   : t_xs_arr;
    variable v_cell : t_cell := (others => (others => 0));
    variable v_npt  : natural := 0;
    variable v_nx   : natural := 0;
    variable v_lock : boolean := false;

    function f_named (nm : string; nlen : natural; name : string) return boolean is
    begin
      if nlen /= name'length then
        return false;
      end if;
      return nm(1 to nlen) = name;
    end function f_named;

    procedure p_store_name (nm : inout string; nlen : out natural; name : string) is
    begin
      assert name'length > 0 and name'length <= c_Cov_Name
        report "tbf_cov: empty or overlong name" severity failure;
      for i in nm'range loop
        nm(i) := ' ';
      end loop;
      nm(1 to name'length) := name;
      nlen := name'length;
    end procedure p_store_name;

    impure function f_find_pt (name : string) return integer is
    begin
      for i in 0 to c_Cov_Pt - 1 loop
        if v_pt(i).used and f_named(v_pt(i).nm, v_pt(i).nlen, name) then
          return i;
        end if;
      end loop;
      return -1;
    end function f_find_pt;

    impure function f_find_xs (name : string) return integer is
    begin
      for i in 0 to c_Cov_X - 1 loop
        if v_xs(i).used and f_named(v_xs(i).nm, v_xs(i).nlen, name) then
          return i;
        end if;
      end loop;
      return -1;
    end function f_find_xs;

    impure function f_ensure_pt (name : string) return natural is
      variable id : integer;
    begin
      id := f_find_pt(name);
      if id >= 0 then
        return id;
      end if;
      assert v_npt < c_Cov_Pt report "tbf_cov: too many coverpoints" severity failure;
      id := v_npt;
      v_pt(id) := f_blank_pt;
      v_pt(id).used := true;
      p_store_name(v_pt(id).nm, v_pt(id).nlen, name);
      v_npt := v_npt + 1;
      return id;
    end function f_ensure_pt;

    impure function f_bin_of (id : natural; v : integer) return integer is
    begin
      for i in 0 to v_pt(id).nbin - 1 loop
        if v >= v_pt(id).lo(i) and v <= v_pt(id).hi(i) then
          return i;
        end if;
      end loop;
      return -1;
    end function f_bin_of;

    impure function f_ignored (x : natural; ba, bb : natural) return boolean is
    begin
      for i in 0 to v_xs(x).nign - 1 loop
        if v_xs(x).ign_a(i) = ba and v_xs(x).ign_b(i) = bb then
          return true;
        end if;
      end loop;
      return false;
    end function f_ignored;

    procedure p_pt_counts (id : natural; bins, hit : out natural) is
      variable h : natural := 0;
    begin
      bins := v_pt(id).nbin;
      for i in 0 to v_pt(id).nbin - 1 loop
        if v_pt(id).cnt(i) > 0 then
          h := h + 1;
        end if;
      end loop;
      hit := h;
    end procedure p_pt_counts;

    procedure p_xs_counts (id : natural; bins, hit : out natural) is
      variable b, h, idx : natural := 0;
    begin
      for a in 0 to v_xs(id).na - 1 loop
        for c in 0 to v_xs(id).nb - 1 loop
          if not f_ignored(id, a, c) then
            b := b + 1;
            idx := a * v_xs(id).nb + c;
            if idx < c_Cov_Cell and v_cell(id, idx) > 0 then
              h := h + 1;
            end if;
          end if;
        end loop;
      end loop;
      bins := b;
      hit := h;
    end procedure p_xs_counts;

    procedure p_write_pct (l : inout line; hit, bins : natural) is
      variable t : natural;
    begin
      if bins = 0 then
        write(l, string'("100.0"));
      else
        t := (hit * 1000) / bins;
        write(l, f_cov_u(t / 10));
        write(l, string'("."));
        write(l, f_cov_u(t mod 10));
      end if;
    end procedure p_write_pct;

    -- Signed image. f_cov_u is natural-only; integer'low does not negate.
    procedure p_write_int (l : inout line; v : integer) is
      variable mag : natural;
    begin
      if v < 0 then
        write(l, string'("-"));
        if v = integer'low then
          write(l, string'("2147483648"));
          return;
        end if;
        mag := -v;
      else
        mag := v;
      end if;
      write(l, f_cov_u(mag));
    end procedure p_write_int;

    procedure p_write_missed_item (l : inout line; lo, hi : integer; first : inout boolean) is
    begin
      if not first then
        write(l, string'(", "));
      end if;
      first := false;
      write(l, string'("{""lo"": "));
      p_write_int(l, lo);
      write(l, string'(", ""hi"": "));
      p_write_int(l, hi);
      write(l, string'("}"));
    end procedure p_write_missed_item;

    -- Zero-hit bins, capped. A cross bin is the pair of bin indices (lo, hi).
    procedure p_write_missed_pt (l : inout line; id : natural) is
      variable n : natural := 0;
      variable more : boolean := false;
      variable first : boolean := true;
    begin
      write(l, string'(", ""missed"": ["));
      for i in 0 to v_pt(id).nbin - 1 loop
        if v_pt(id).cnt(i) = 0 then
          if n >= c_Missed_Cap then
            more := true;
            exit;
          end if;
          p_write_missed_item(l, v_pt(id).lo(i), v_pt(id).hi(i), first);
          n := n + 1;
        end if;
      end loop;
      write(l, string'("]"));
      if more then
        write(l, string'(", ""missed_more"": true"));
      end if;
    end procedure p_write_missed_pt;

    procedure p_write_missed_xs (l : inout line; id : natural) is
      variable n, idx : natural := 0;
      variable more : boolean := false;
      variable first : boolean := true;
      variable miss : boolean;
    begin
      write(l, string'(", ""missed"": ["));
      for a in 0 to v_xs(id).na - 1 loop
        for c in 0 to v_xs(id).nb - 1 loop
          if not f_ignored(id, a, c) then
            idx := a * v_xs(id).nb + c;
            -- `and`/`or` are not short-circuit; keep the cell read in range.
            miss := true;
            if idx < c_Cov_Cell then
              miss := v_cell(id, idx) = 0;
            end if;
            if miss then
              if n >= c_Missed_Cap then
                more := true;
                exit;
              end if;
              p_write_missed_item(l, a, c, first);
              n := n + 1;
            end if;
          end if;
        end loop;
        exit when more;
      end loop;
      write(l, string'("]"));
      if more then
        write(l, string'(", ""missed_more"": true"));
      end if;
    end procedure p_write_missed_xs;

    procedure p_publish is
      variable l : line;
      variable n : natural;
      variable buf : string(1 to c_Cov_Json);
      variable first : boolean := true;
      variable bins, hit : natural;
    begin
      if v_npt = 0 and v_nx = 0 then
        return;
      end if;
      write(l, string'("["));
      write(l, LF);
      for i in 0 to c_Cov_Pt - 1 loop
        if v_pt(i).used then
          if not first then
            write(l, string'(","));
            write(l, LF);
          end if;
          first := false;
          p_pt_counts(i, bins, hit);
          write(l, string'("    {""name"": """));
          write(l, v_pt(i).nm(1 to v_pt(i).nlen));
          write(l, string'(""", ""kind"": ""point"", ""bins"": "));
          write(l, f_cov_u(bins));
          write(l, string'(", ""hit"": "));
          write(l, f_cov_u(hit));
          write(l, string'(", ""pct"": "));
          p_write_pct(l, hit, bins);
          write(l, string'(", ""goal"": "));
          write(l, f_cov_u(v_pt(i).goal));
          p_write_missed_pt(l, i);
          write(l, string'("}"));
        end if;
      end loop;
      for i in 0 to c_Cov_X - 1 loop
        if v_xs(i).used then
          if not first then
            write(l, string'(","));
            write(l, LF);
          end if;
          first := false;
          p_xs_counts(i, bins, hit);
          write(l, string'("    {""name"": """));
          write(l, v_xs(i).nm(1 to v_xs(i).nlen));
          write(l, string'(""", ""kind"": ""cross"", ""bins"": "));
          write(l, f_cov_u(bins));
          write(l, string'(", ""hit"": "));
          write(l, f_cov_u(hit));
          write(l, string'(", ""pct"": "));
          p_write_pct(l, hit, bins);
          write(l, string'(", ""goal"": "));
          write(l, f_cov_u(v_xs(i).goal));
          p_write_missed_xs(l, i);
          write(l, string'("}"));
        end if;
      end loop;
      write(l, LF);
      write(l, string'("  ]"));
      assert l /= null and l'length > 0 and l'length <= buf'length
        report "tbf_cov: coverage json too long" severity failure;
      n := l'length;
      for i in 1 to n loop
        buf(i) := l.all(l'left + i - 1);
      end loop;
      deallocate(l);
      tbf_ctrl.set_coverage(buf(1 to n));
    end procedure p_publish;

    procedure p_hit_pt (name : string; v : integer; bin : out integer) is
      variable id, b : integer;
    begin
      id := f_find_pt(name);
      assert id >= 0 report "tbf_cov: unknown coverpoint" severity failure;
      b := f_bin_of(id, v);
      if b >= 0 then
        v_pt(id).cnt(b) := v_pt(id).cnt(b) + 1;
      end if;
      bin := b;
    end procedure p_hit_pt;

    procedure cp_bin (name : string; lo, hi : integer) is
      variable id : natural;
    begin
      assert not v_lock report "tbf_cov: add bins before the cross" severity failure;
      assert lo <= hi report "tbf_cov: bin lo > hi" severity failure;
      id := f_ensure_pt(name);
      assert v_pt(id).nbin < c_Cov_Bin report "tbf_cov: too many bins" severity failure;
      v_pt(id).lo(v_pt(id).nbin) := lo;
      v_pt(id).hi(v_pt(id).nbin) := hi;
      v_pt(id).cnt(v_pt(id).nbin) := 0;
      v_pt(id).nbin := v_pt(id).nbin + 1;
      p_publish;
    end procedure cp_bin;

    procedure cp_sample (name : string; v : integer) is
      variable b : integer;
    begin
      v_lock := true;
      p_hit_pt(name, v, b);
      p_publish;
    end procedure cp_sample;

    procedure cx_def (name, point_a, point_b : string) is
      variable ia, ib : integer;
      variable id : natural;
    begin
      assert v_nx < c_Cov_X report "tbf_cov: too many crosses" severity failure;
      ia := f_find_pt(point_a);
      ib := f_find_pt(point_b);
      assert ia >= 0 and ib >= 0 report "tbf_cov: cross point is missing" severity failure;
      assert v_pt(ia).nbin > 0 and v_pt(ib).nbin > 0
        report "tbf_cov: cross point has no bins" severity failure;
      assert v_pt(ia).nbin * v_pt(ib).nbin <= c_Cov_Cell
        report "tbf_cov: cross is too large" severity failure;
      id := v_nx;
      v_xs(id) := f_blank_xs;
      v_xs(id).used := true;
      p_store_name(v_xs(id).nm, v_xs(id).nlen, name);
      v_xs(id).ia := ia;
      v_xs(id).ib := ib;
      v_xs(id).na := v_pt(ia).nbin;
      v_xs(id).nb := v_pt(ib).nbin;
      v_nx := v_nx + 1;
      v_lock := true;
      p_publish;
    end procedure cx_def;

    procedure cx_ignore (name : string; bin_a, bin_b : natural) is
      variable id : integer;
    begin
      id := f_find_xs(name);
      assert id >= 0 report "tbf_cov: unknown cross" severity failure;
      assert v_xs(id).nign < c_Cov_Ign report "tbf_cov: too many ignores" severity failure;
      assert bin_a < v_xs(id).na and bin_b < v_xs(id).nb
        report "tbf_cov: ignore bin out of range" severity failure;
      v_xs(id).ign_a(v_xs(id).nign) := bin_a;
      v_xs(id).ign_b(v_xs(id).nign) := bin_b;
      v_xs(id).nign := v_xs(id).nign + 1;
      p_publish;
    end procedure cx_ignore;

    procedure sample2 (point_a : string; va : integer; point_b : string; vb : integer) is
      variable ba, bb : integer;
      variable idx : natural;
    begin
      v_lock := true;
      p_hit_pt(point_a, va, ba);
      p_hit_pt(point_b, vb, bb);
      if ba >= 0 and bb >= 0 then
        for i in 0 to c_Cov_X - 1 loop
          if v_xs(i).used then
            if v_pt(v_xs(i).ia).nlen = point_a'length
               and v_pt(v_xs(i).ib).nlen = point_b'length
               and f_named(v_pt(v_xs(i).ia).nm, v_pt(v_xs(i).ia).nlen, point_a)
               and f_named(v_pt(v_xs(i).ib).nm, v_pt(v_xs(i).ib).nlen, point_b) then
              if not f_ignored(i, ba, bb) then
                idx := ba * v_xs(i).nb + bb;
                v_cell(i, idx) := v_cell(i, idx) + 1;
              end if;
            elsif v_pt(v_xs(i).ia).nlen = point_b'length
               and v_pt(v_xs(i).ib).nlen = point_a'length
               and f_named(v_pt(v_xs(i).ia).nm, v_pt(v_xs(i).ia).nlen, point_b)
               and f_named(v_pt(v_xs(i).ib).nm, v_pt(v_xs(i).ib).nlen, point_a) then
              if not f_ignored(i, bb, ba) then
                idx := bb * v_xs(i).nb + ba;
                v_cell(i, idx) := v_cell(i, idx) + 1;
              end if;
            end if;
          end if;
        end loop;
      end if;
      p_publish;
    end procedure sample2;

    procedure goal (name : string; goal_pct : natural) is
      variable id : integer;
    begin
      id := f_find_pt(name);
      if id >= 0 then
        v_pt(id).goal := goal_pct;
        v_pt(id).has_goal := true;
      else
        id := f_find_xs(name);
        assert id >= 0 report "tbf_cov: unknown coverage name" severity failure;
        v_xs(id).goal := goal_pct;
        v_xs(id).has_goal := true;
      end if;
      p_publish;
    end procedure goal;

    procedure check_goals is
      variable bins, hit : natural;
      variable ok : boolean;
    begin
      p_publish;
      for i in 0 to c_Cov_Pt - 1 loop
        if v_pt(i).used and v_pt(i).has_goal then
          p_pt_counts(i, bins, hit);
          if bins = 0 then
            ok := true;
          else
            ok := hit * 100 >= v_pt(i).goal * bins;
          end if;
          check_true(ok, v_pt(i).nm(1 to v_pt(i).nlen));
        end if;
      end loop;
      for i in 0 to c_Cov_X - 1 loop
        if v_xs(i).used and v_xs(i).has_goal then
          p_xs_counts(i, bins, hit);
          if bins = 0 then
            ok := true;
          else
            ok := hit * 100 >= v_xs(i).goal * bins;
          end if;
          check_true(ok, v_xs(i).nm(1 to v_xs(i).nlen));
        end if;
      end loop;
    end procedure check_goals;

    impure function pct_of (name : string) return natural is
      variable id : integer;
      variable bins, hit : natural;
    begin
      id := f_find_pt(name);
      if id >= 0 then
        p_pt_counts(id, bins, hit);
      else
        id := f_find_xs(name);
        assert id >= 0 report "tbf_cov: unknown coverage name" severity failure;
        p_xs_counts(id, bins, hit);
      end if;
      if bins = 0 then
        return 100;
      end if;
      return (hit * 100) / bins;
    end function pct_of;

    impure function bins_of (name : string) return natural is
      variable id : integer;
      variable bins, hit : natural;
    begin
      id := f_find_pt(name);
      if id >= 0 then
        p_pt_counts(id, bins, hit);
      else
        id := f_find_xs(name);
        assert id >= 0 report "tbf_cov: unknown coverage name" severity failure;
        p_xs_counts(id, bins, hit);
      end if;
      return bins;
    end function bins_of;

    impure function hit_of (name : string) return natural is
      variable id : integer;
      variable bins, hit : natural;
    begin
      id := f_find_pt(name);
      if id >= 0 then
        p_pt_counts(id, bins, hit);
      else
        id := f_find_xs(name);
        assert id >= 0 report "tbf_cov: unknown coverage name" severity failure;
        p_xs_counts(id, bins, hit);
      end if;
      return hit;
    end function hit_of;
  end protected body t_covdb;

  shared variable tbf_covdb : t_covdb;

  procedure tbf_cp_bin (name : string; lo, hi : integer) is
  begin
    tbf_covdb.cp_bin(name, lo, hi);
  end procedure tbf_cp_bin;

  procedure tbf_cp_sample (name : string; v : integer) is
  begin
    tbf_covdb.cp_sample(name, v);
  end procedure tbf_cp_sample;

  procedure tbf_cx_def (name, point_a, point_b : string) is
  begin
    tbf_covdb.cx_def(name, point_a, point_b);
  end procedure tbf_cx_def;

  procedure tbf_cx_ignore (name : string; bin_a, bin_b : natural) is
  begin
    tbf_covdb.cx_ignore(name, bin_a, bin_b);
  end procedure tbf_cx_ignore;

  procedure tbf_cov_sample (point_a : string; va : integer; point_b : string; vb : integer) is
  begin
    tbf_covdb.sample2(point_a, va, point_b, vb);
  end procedure tbf_cov_sample;

  procedure tbf_cov_goal (name : string; goal_pct : natural) is
  begin
    tbf_covdb.goal(name, goal_pct);
  end procedure tbf_cov_goal;

  procedure tbf_cov_check is
  begin
    tbf_covdb.check_goals;
  end procedure tbf_cov_check;

  impure function tbf_cov_pct (name : string) return natural is
  begin
    return tbf_covdb.pct_of(name);
  end function tbf_cov_pct;

  impure function tbf_cov_bins (name : string) return natural is
  begin
    return tbf_covdb.bins_of(name);
  end function tbf_cov_bins;

  impure function tbf_cov_hit (name : string) return natural is
  begin
    return tbf_covdb.hit_of(name);
  end function tbf_cov_hit;

end package body tbf_rand_pkg;
