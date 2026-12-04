--------------------------------------------------------------------------------
-- tbf_dsp_pkg.vhd
-- Pure VHDL-2008 DSP & NN-layer reference helpers (library tbf):
--   - tbf_matmul      : real matrix multiplication C = A * B
--   - tbf_iir_biquad  : Direct-Form I biquad IIR filter
--   - tbf_relu        : element-wise ReLU activation
--   - tbf_dense_layer : y = act(W * x + b) with optional ReLU
--   - tbf_dft_mag     : DFT bin magnitude |X[k]| (uses ieee.math_real)
--------------------------------------------------------------------------------
library ieee;
use ieee.math_real.all;

use work.tbf_pkg.all;

package tbf_dsp_pkg is

  type t_tbf_real_mat is array (natural range <>, natural range <>) of real;

  function tbf_matmul (
    a : t_tbf_real_mat;
    b : t_tbf_real_mat
  ) return t_tbf_real_mat;

  function tbf_iir_biquad (
    x  : real_vector;
    b0 : real;
    b1 : real;
    b2 : real;
    a1 : real;
    a2 : real
  ) return real_vector;

  function tbf_relu (
    x : real_vector
  ) return real_vector;

  function tbf_dense_layer (
    w        : t_tbf_real_mat;
    x        : real_vector;
    b        : real_vector;
    use_relu : boolean := true
  ) return real_vector;

  function tbf_dft_mag (
    x : real_vector;
    k : natural
  ) return real;

end package tbf_dsp_pkg;

package body tbf_dsp_pkg is

  function tbf_matmul (
    a : t_tbf_real_mat;
    b : t_tbf_real_mat
  ) return t_tbf_real_mat is
    constant c_m : natural := a'length(1);
    constant c_k : natural := a'length(2);
    constant c_n : natural := b'length(2);
    variable v_c : t_tbf_real_mat(0 to c_m - 1, 0 to c_n - 1) := (others => (others => 0.0));
    variable v_s : real;
  begin
    for i in 0 to c_m - 1 loop
      for j in 0 to c_n - 1 loop
        v_s := 0.0;
        for p in 0 to c_k - 1 loop
          v_s := v_s + a(a'low(1) + i, a'low(2) + p) * b(b'low(1) + p, b'low(2) + j);
        end loop;
        v_c(i, j) := v_s;
      end loop;
    end loop;
    return v_c;
  end function tbf_matmul;

  function tbf_iir_biquad (
    x  : real_vector;
    b0 : real;
    b1 : real;
    b2 : real;
    a1 : real;
    a2 : real
  ) return real_vector is
    variable v_y  : real_vector(0 to x'length - 1) := (others => 0.0);
    variable v_x1 : real := 0.0;
    variable v_x2 : real := 0.0;
    variable v_y1 : real := 0.0;
    variable v_y2 : real := 0.0;
    variable v_xn : real;
    variable v_yn : real;
  begin
    for i in 0 to x'length - 1 loop
      v_xn   := x(x'low + i);
      v_yn   := b0 * v_xn + b1 * v_x1 + b2 * v_x2 - a1 * v_y1 - a2 * v_y2;
      v_y(i) := v_yn;
      v_x2   := v_x1;
      v_x1   := v_xn;
      v_y2   := v_y1;
      v_y1   := v_yn;
    end loop;
    return v_y;
  end function tbf_iir_biquad;

  function tbf_relu (
    x : real_vector
  ) return real_vector is
    variable v_y : real_vector(0 to x'length - 1);
  begin
    for i in 0 to x'length - 1 loop
      if x(x'low + i) > 0.0 then
        v_y(i) := x(x'low + i);
      else
        v_y(i) := 0.0;
      end if;
    end loop;
    return v_y;
  end function tbf_relu;

  function tbf_dense_layer (
    w        : t_tbf_real_mat;
    x        : real_vector;
    b        : real_vector;
    use_relu : boolean := true
  ) return real_vector is
    constant c_out : natural := w'length(1);
    constant c_in  : natural := w'length(2);
    variable v_y   : real_vector(0 to c_out - 1);
    variable v_s   : real;
  begin
    for i in 0 to c_out - 1 loop
      v_s := b(b'low + i);
      for j in 0 to c_in - 1 loop
        v_s := v_s + w(w'low(1) + i, w'low(2) + j) * x(x'low + j);
      end loop;
      if use_relu and v_s < 0.0 then
        v_y(i) := 0.0;
      else
        v_y(i) := v_s;
      end if;
    end loop;
    return v_y;
  end function tbf_dense_layer;

  function tbf_dft_mag (
    x : real_vector;
    k : natural
  ) return real is
    constant c_n  : natural := x'length;
    variable v_re : real := 0.0;
    variable v_im : real := 0.0;
    variable v_ph : real;
  begin
    if c_n = 0 then
      return 0.0;
    end if;
    for n in 0 to c_n - 1 loop
      v_ph := MATH_2_PI * real(k * n) / real(c_n);
      v_re := v_re + x(x'low + n) * cos(v_ph);
      v_im := v_im - x(x'low + n) * sin(v_ph);
    end loop;
    return sqrt(v_re * v_re + v_im * v_im);
  end function tbf_dft_mag;

end package body tbf_dsp_pkg;
