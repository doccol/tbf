-- Speed experiment: integer-only combined Lehmer generator (L'Ecuyer 1988,
-- two Schrage steps, 32-bit safe) inside a protected type, vs the unsigned
-- xorshift128 in tbf_rand_pkg. Not part of tbf.
package bench_fast_pkg is
  type t_fast is protected
    procedure seed (s : integer);
    impure function next31 return natural;
    impure function uniform (lo, hi : integer) return integer;
  end protected;
end package;
package body bench_fast_pkg is
  type t_fast is protected body
    variable s1 : integer := 12345;
    variable s2 : integer := 67890;
    procedure seed (s : integer) is
    begin
      s1 := (abs(s) mod 2147483562) + 1;
      s2 := ((abs(s) * 7 + 13) mod 2147483398) + 1;
    end procedure;
    impure function next31 return natural is
      variable k, z : integer;
    begin
      k := s1 / 53668; s1 := 40014 * (s1 - k * 53668) - k * 12211; if s1 < 0 then s1 := s1 + 2147483563; end if;
      k := s2 / 52774; s2 := 40692 * (s2 - k * 52774) - k * 3791;  if s2 < 0 then s2 := s2 + 2147483399; end if;
      z := s1 - s2; if z < 1 then z := z + 2147483562; end if;
      return z - 1;
    end function;
    impure function uniform (lo, hi : integer) return integer is
      variable span, limit, r : natural;
    begin
      if hi = lo then return lo; end if;
      span := hi - lo + 1;
      limit := (2147483562 / span) * span;
      loop r := next31; exit when r < limit; end loop;
      return lo + (r mod span);
    end function;
  end protected body;
end package body;
use work.bench_fast_pkg.all;
entity bench_fast is end entity;
architecture sim of bench_fast is begin
  process
    variable r : t_fast; variable k, v : integer := 0;
  begin
    r.seed(99);
    for i in 1 to 1000000 loop v := r.uniform(0, 255); k := k + (v mod 2); end loop;
    report "FAST parity_sum=" & integer'image(k);
    wait;
  end process;
end architecture;
