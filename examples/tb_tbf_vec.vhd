--------------------------------------------------------------------------------
-- tb_tbf_vec.vhd
-- Self-check for tbf_vecmath_pkg and tbf_binio_pkg.
-- run.sh and `tbf run` inject g_DATA_DIR as the absolute data directory.
-- The generic defaults to an empty string; always let the runner set it,
-- or pass -g g_DATA_DIR=... for a direct elaborate.
-- g_OUT_FILE is relative to cwd (the build dir).
-- g_FAIL = 1 bumps the expected fir[10] by one so the run stops on
--   TBF FAIL tb_tbf_vec.golden ... fir[10]
-- Watchdog bound is 1 ms. The bulk pass only prints the element count.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_vecmath_pkg.all;
use tbf.tbf_binio_pkg.all;

entity tb_tbf_vec is
  generic (
    g_FAIL     : integer := 0;
    g_DATA_DIR : string := "";
    g_OUT_FILE : string := "tbf_roundtrip.bin"
  );
end entity tb_tbf_vec;

architecture RTL of tb_tbf_vec is

  function f_what (prefix : string; i : integer) return string is
    constant raw : string := integer'image(i);
    variable digs : string(1 to raw'length);
    variable n : natural := 0;
  begin
    for c in raw'range loop
      if raw(c) /= ' ' then
        n := n + 1;
        digs(n) := raw(c);
      end if;
    end loop;
    return prefix & "[" & digs(1 to n) & "]";
  end function f_what;

begin

  tbf_watchdog(1 ms);

  -- Purpose: Compare Python goldens, round-trip binio, then a 65536-word copy.
  p_Main : process
    constant c_Taps : integer_vector(0 to 6) := (1, 2, 3, 4, 3, 2, 1);
    variable v_Sine : integer_vector(0 to 63);
    variable v_Fir  : integer_vector(0 to 63);
    variable v_Lfsr : integer_vector(0 to 31);
    variable v_Xr   : real_vector(0 to 15);
    variable v_Mag  : real_vector(0 to 15);
    variable v_SineG : integer_vector(0 to 63);
    variable v_FirG  : integer_vector(0 to 63);
    variable v_LfsrG : integer_vector(0 to 31);
    variable v_DftG  : integer_vector(0 to 15);
    variable v_Exp  : integer;
    variable v_Got  : integer;
    variable v_Rt   : integer_vector(0 to 5);
    variable v_Back : integer_vector(0 to 5);
    variable v_Bulk : integer_vector(0 to 65535);
    variable v_BulkB : integer_vector(0 to 65535);
    variable v_N    : integer;
  begin
    tbf_init("tb_tbf_vec");

    tbf_test("golden");
    v_Sine := tbf_sine_q(64, 1000, 3);
    v_SineG := tbf_bin_read_i32(g_DATA_DIR & "sine_q.bin");
    check_eq(v_SineG'length, 64, "sine_q length");
    for i in 0 to 63 loop
      check_eq(v_Sine(i), v_SineG(i), f_what("sine", i));
    end loop;

    v_Fir := tbf_fir(v_Sine, c_Taps, 3);
    v_FirG := tbf_bin_read_i32(g_DATA_DIR & "fir_golden.bin");
    check_eq(v_FirG'length, 64, "fir length");
    for i in 0 to 63 loop
      v_Got := v_Fir(i);
      v_Exp := v_FirG(i);
      if g_FAIL = 1 and i = 10 then
        v_Exp := v_Exp + 1;
      end if;
      check_eq(v_Got, v_Exp, f_what("fir", i));
    end loop;

    v_Lfsr := tbf_lfsr32_seq(x"ACE1ACE1", 32);
    v_LfsrG := tbf_bin_read_i32(g_DATA_DIR & "lfsr_golden.bin");
    check_eq(v_LfsrG'length, 32, "lfsr length");
    for i in 0 to 31 loop
      check_eq(v_Lfsr(i), v_LfsrG(i), f_what("lfsr", i));
    end loop;

    for i in 0 to 15 loop
      v_Xr(i) := real(v_Sine(i));
    end loop;
    v_Mag := tbf_dft_mag(v_Xr);
    v_DftG := tbf_bin_read_i32(g_DATA_DIR & "dft_mag_q.bin");
    check_eq(v_DftG'length, 16, "dft length");
    for i in 0 to 15 loop
      check_eq(integer(round(v_Mag(i))), v_DftG(i), f_what("dft", i));
    end loop;

    tbf_test("roundtrip");
    v_Rt := (0, -1, 42, -100, integer'low + 1, integer'high);
    tbf_bin_write_i32(g_OUT_FILE, v_Rt);
    check_eq(tbf_bin_count(g_OUT_FILE), 6, "roundtrip count");
    v_Back := tbf_bin_read_i32(g_OUT_FILE);
    for i in 0 to 5 loop
      check_eq(v_Back(i), v_Rt(i), f_what("rt", i));
    end loop;

    tbf_test("bulk");
    for i in v_Bulk'range loop
      v_Bulk(i) := -1000 + i * 3;
    end loop;
    tbf_bin_write_i32("tbf_bulk.bin", v_Bulk);
    v_N := tbf_bin_count("tbf_bulk.bin");
    report integer'image(v_N) severity note;
    v_BulkB := tbf_bin_read_i32("tbf_bulk.bin");
    check_eq(v_BulkB'length, 65536, "bulk length");
    check_eq(v_BulkB(0), -1000, "bulk[0]");
    check_eq(v_BulkB(65535), -1000 + 65535 * 3, "bulk[last]");

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
