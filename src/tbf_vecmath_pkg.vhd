--------------------------------------------------------------------------------
-- tbf_vecmath_pkg.vhd
-- Vector helpers on VHDL-2008 integer_vector / real_vector (no custom arrays).
--
-- Accumulators are VHDL integer. On GHDL and NVC that is 32-bit two's
-- complement: a product-sum outside [-2**31, 2**31-1] overflows. Callers
-- that need a wider sum must scale (tbf_fir's shift) or stay in range.
--
-- tbf_fir shift is an arithmetic right shift with floor division, matching
-- Python's v >> shift (toward -infinity), not VHDL's toward-zero "/".
-- tbf_lfsr32_next(x"00000000") stays 0. Seed a sequence with a non-zero word.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;

package tbf_vecmath_pkg is

  function tbf_fir (
    x     : integer_vector;
    h     : integer_vector;
    shift : natural := 0
  ) return integer_vector;

  function tbf_dft_re (x : real_vector) return real_vector;
  function tbf_dft_im (x : real_vector) return real_vector;
  function tbf_dft_mag (x : real_vector) return real_vector;

  function tbf_sine_q (
    n       : positive;
    amp     : positive;
    periods : positive := 1;
    phase   : real := 0.0
  ) return integer_vector;

  function tbf_lfsr32_next (s : std_logic_vector(31 downto 0)) return std_logic_vector;
  function tbf_lfsr32_seq (
    seed : std_logic_vector(31 downto 0);
    n    : positive
  ) return integer_vector;

  function tbf_to_q (v : real; frac_bits : natural) return integer;
  function tbf_from_q (v : integer; frac_bits : natural) return real;

  function tbf_ramp (
    n     : positive;
    start : integer := 0;
    step  : integer := 1
  ) return integer_vector;

end package tbf_vecmath_pkg;

package body tbf_vecmath_pkg is

  -- Floor division by 2**shift. Positive path is VHDL "/". Negative path
  -- subtracts the bias (2**shift - 1) first so the toward-zero quotient
  -- equals Python's arithmetic >>.
  function f_floor_shr (v : integer; shift : natural) return integer is
    variable d : integer;
  begin
    if shift = 0 then
      return v;
    end if;
    d := 2 ** shift;
    if v >= 0 then
      return v / d;
    end if;
    return (v - (d - 1)) / d;
  end function f_floor_shr;

  function tbf_fir (
    x     : integer_vector;
    h     : integer_vector;
    shift : natural := 0
  ) return integer_vector is
    variable y   : integer_vector(0 to x'length - 1);
    variable acc : integer;
    variable xn  : integer;
  begin
    for n in 0 to x'length - 1 loop
      acc := 0;
      for k in 0 to h'length - 1 loop
        if n >= k then
          xn := x(x'low + (n - k));
        else
          xn := 0;
        end if;
        acc := acc + h(h'low + k) * xn;
      end loop;
      y(n) := f_floor_shr(acc, shift);
    end loop;
    return y;
  end function tbf_fir;

  function tbf_dft_re (x : real_vector) return real_vector is
    constant c_N : integer := x'length;
    variable y   : real_vector(0 to c_N - 1);
    variable ang : real;
  begin
    for k in 0 to c_N - 1 loop
      y(k) := 0.0;
      for n in 0 to c_N - 1 loop
        ang := MATH_2_PI * real(k) * real(n) / real(c_N);
        y(k) := y(k) + x(x'low + n) * cos(ang);
      end loop;
    end loop;
    return y;
  end function tbf_dft_re;

  function tbf_dft_im (x : real_vector) return real_vector is
    constant c_N : integer := x'length;
    variable y   : real_vector(0 to c_N - 1);
    variable ang : real;
  begin
    for k in 0 to c_N - 1 loop
      y(k) := 0.0;
      for n in 0 to c_N - 1 loop
        ang := MATH_2_PI * real(k) * real(n) / real(c_N);
        y(k) := y(k) - x(x'low + n) * sin(ang);
      end loop;
    end loop;
    return y;
  end function tbf_dft_im;

  function tbf_dft_mag (x : real_vector) return real_vector is
    constant c_N : integer := x'length;
    variable re  : real_vector(0 to c_N - 1);
    variable im  : real_vector(0 to c_N - 1);
    variable y   : real_vector(0 to c_N - 1);
  begin
    re := tbf_dft_re(x);
    im := tbf_dft_im(x);
    for k in 0 to c_N - 1 loop
      y(k) := sqrt(re(k) * re(k) + im(k) * im(k));
    end loop;
    return y;
  end function tbf_dft_mag;

  function tbf_sine_q (
    n       : positive;
    amp     : positive;
    periods : positive := 1;
    phase   : real := 0.0
  ) return integer_vector is
    variable y : integer_vector(0 to n - 1);
  begin
    for i in 0 to n - 1 loop
      y(i) := integer(round(
        real(amp) * sin(MATH_2_PI * real(periods) * real(i) / real(n) + phase)
      ));
    end loop;
    return y;
  end function tbf_sine_q;

  function tbf_lfsr32_next (s : std_logic_vector(31 downto 0)) return std_logic_vector is
    constant c_Taps : std_logic_vector(31 downto 0) := x"80200003";
    variable nxt    : std_logic_vector(31 downto 0);
  begin
    if s = x"00000000" then
      return s;
    end if;
    nxt := '0' & s(31 downto 1);
    if s(0) = '1' then
      nxt := nxt xor c_Taps;
    end if;
    return nxt;
  end function tbf_lfsr32_next;

  function tbf_lfsr32_seq (
    seed : std_logic_vector(31 downto 0);
    n    : positive
  ) return integer_vector is
    variable y : integer_vector(0 to n - 1);
    variable s : std_logic_vector(31 downto 0);
  begin
    s := seed;
    for i in 0 to n - 1 loop
      s := tbf_lfsr32_next(s);
      y(i) := to_integer(signed(s));
    end loop;
    return y;
  end function tbf_lfsr32_seq;

  function tbf_to_q (v : real; frac_bits : natural) return integer is
  begin
    return integer(round(v * real(2 ** frac_bits)));
  end function tbf_to_q;

  function tbf_from_q (v : integer; frac_bits : natural) return real is
  begin
    return real(v) / real(2 ** frac_bits);
  end function tbf_from_q;

  function tbf_ramp (
    n     : positive;
    start : integer := 0;
    step  : integer := 1
  ) return integer_vector is
    variable y   : integer_vector(0 to n - 1);
    variable acc : integer;
  begin
    acc := start;
    for i in 0 to n - 1 loop
      y(i) := acc;
      acc := acc + step;
    end loop;
    return y;
  end function tbf_ramp;

end package body tbf_vecmath_pkg;
