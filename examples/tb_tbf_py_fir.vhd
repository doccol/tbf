--------------------------------------------------------------------------------
-- tb_tbf_py_fir.vhd
-- Drive fir_sync with a sine plus a short LFSR dither and compare every
-- sample with Python FIR (integer MAC, arithmetic shift that floors).
-- Then compare tbf_dft_mag of that block with Python DFT_MAG.
-- g_FAIL=1 adds one to the first DUT tap so the first sample mismatches.
-- Arithmetic: same as tbf_fir. y[n] = floor(sum_k h[k]*x[n-k] / 2^SHIFT)
-- with x[m]=0 for m<0. Python uses int >> SHIFT, which floors.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_vecmath_pkg.all;
use tbf.tbf_py_pkg.all;

entity tb_tbf_py_fir is
  generic (
    g_FAIL          : integer := 0;
    g_PY_MODE       : string := "";
    g_PY_REQ        : string := "";
    g_PY_RSP        : string := "";
    g_PY_POLL_LIMIT : integer := 0
  );
end entity tb_tbf_py_fir;

architecture RTL of tb_tbf_py_fir is

  constant c_N     : integer := 32;
  constant c_Shift : natural := 2;
  constant c_Taps  : integer_vector(0 to 4) := (8, 16, 24, 16, 8);

  function f_dut_taps return integer_vector is
    variable t : integer_vector(0 to 4);
  begin
    t := c_Taps;
    if g_FAIL = 1 then
      t(0) := t(0) + 1;
    end if;
    return t;
  end function f_dut_taps;

  signal w_Clk   : std_logic := '0';
  signal w_Rst   : std_logic := '1';
  signal w_Valid : std_logic := '0';
  signal w_Din   : signed(15 downto 0) := (others => '0');
  signal w_Vout  : std_logic;
  signal w_Dout  : signed(15 downto 0);

begin

  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  tbf_watchdog(2 ms);

  u_Fir : entity work.fir_sync
    generic map (
      DATA_W => 16,
      SHIFT  => c_Shift,
      TAPS   => f_dut_taps
    )
    port map (
      clk       => w_Clk,
      rst       => w_Rst,
      valid_in  => w_Valid,
      din       => w_Din,
      valid_out => w_Vout,
      dout      => w_Dout
    );

  p_Main : process
    variable sine : integer_vector(0 to c_N - 1);
    variable lfsr : integer_vector(0 to c_N - 1);
    variable samples : integer_vector(0 to c_N - 1);
    variable dut_y : integer_vector(0 to c_N - 1);
    variable ref_y : integer_vector(0 to c_N - 1);
    variable xr : real_vector(0 to c_N - 1);
    variable mag_v : real_vector(0 to c_N - 1);
    variable mag_p : real_vector(0 to c_N - 1);
    variable dither : integer;
  begin
    tbf_init("tb_tbf_py_fir");
    py_init(g_PY_MODE, g_PY_REQ, g_PY_RSP, g_PY_POLL_LIMIT);
    sine := tbf_sine_q(c_N, 400, 1);
    lfsr := tbf_lfsr32_seq(x"12345678", c_N);
    for i in 0 to c_N - 1 loop
      dither := lfsr(i) mod 17;
      if dither < 0 then
        dither := -dither;
      end if;
      samples(i) := sine(i) + dither - 8;
    end loop;

    tbf_test("fir");
    w_Rst <= '1';
    await_cycles(w_Clk, 2);
    w_Rst <= '0';
    for i in 0 to c_N - 1 loop
      w_Din <= to_signed(samples(i), 16);
      w_Valid <= '1';
      wait until rising_edge(w_Clk);
      wait for 1 ns;
      dut_y(i) := to_integer(w_Dout);
    end loop;
    w_Valid <= '0';

    ref_y := py_ints(
      "FIR",
      c_N,
      pa_ints(c_Taps) & pa_ints(samples) & pa_int(c_Shift)
    );
    for i in 0 to c_N - 1 loop
      check_eq(dut_y(i), ref_y(i), "fir sample");
    end loop;

    tbf_test("dft");
    for i in 0 to c_N - 1 loop
      xr(i) := real(dut_y(i));
    end loop;
    mag_v := tbf_dft_mag(xr);
    mag_p := py_reals("DFT_MAG", c_N, pa_reals(xr));
    for i in 0 to c_N - 1 loop
      check_near(mag_v(i), mag_p(i), 1.0e-2, "dft mag");
    end loop;

    py_close;
    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
