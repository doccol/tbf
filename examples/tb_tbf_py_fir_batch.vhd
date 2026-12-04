--------------------------------------------------------------------------------
-- tb_tbf_py_fir_batch.vhd
-- One RPC asks Python for a TBV2 stimulus (4096 int16 samples). This bench
-- clocks fir_sync at native speed and writes dout to a TBV2 capture. One
-- RPC hands that path back; Python compares it with the integer FIR.
-- g_FAIL=1 adds one to the first DUT tap so the check reports index 0.
-- Taps and shift match tb_tbf_py_fir / py_fir_batch.py.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_binio_pkg.all;
use tbf.tbf_py_pkg.all;

entity tb_tbf_py_fir_batch is
  generic (
    g_FAIL          : integer := 0;
    g_PY_MODE       : string := "";
    g_PY_REQ        : string := "";
    g_PY_RSP        : string := "";
    g_PY_POLL_LIMIT : integer := 0
  );
end entity tb_tbf_py_fir_batch;

architecture RTL of tb_tbf_py_fir_batch is

  constant c_N     : integer := 4096;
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
    variable v_path : line;
    variable v_x    : integer_vector(0 to c_N - 1);
    variable v_y    : integer_vector(0 to c_N - 1);
    constant c_cap  : string := "fir_cap.tbv2";
  begin
    tbf_init("tb_tbf_py_fir_batch");
    py_init(g_PY_MODE, g_PY_REQ, g_PY_RSP, g_PY_POLL_LIMIT);

    tbf_test("fir_batch");
    write(v_path, py_batch_stim("BATCH_STIM"));
    check_eq(tbf_bv_count(v_path.all), c_N, "stim count");
    v_x := tbf_bv_read_i(v_path.all);
    deallocate(v_path);

    w_Rst <= '1';
    await_cycles(w_Clk, 2);
    w_Rst <= '0';
    for i in 0 to c_N - 1 loop
      w_Din <= to_signed(v_x(i), 16);
      w_Valid <= '1';
      wait until rising_edge(w_Clk);
      wait for 1 ns;
      v_y(i) := to_integer(w_Dout);
    end loop;
    w_Valid <= '0';
    tbf_bv_write_i(c_cap, v_y, tbf_bv_i16);

    py_batch_check("BATCH_CHECK", pa_str(c_cap));

    py_close;
    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
