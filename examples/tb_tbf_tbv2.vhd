--------------------------------------------------------------------------------
-- tb_tbf_tbv2.vhd
-- Bit-exact TBV2 bulk check. Python goldens live in g_DATA_DIR (trailing
-- slash). g_N is the f64 element count (the committed file has 40000).
-- g_FAIL = 1 corrupts one f64 sample so the run stops on TBF FAIL tb_tbf_tbv2.
-- i8 is 512 words (min, max, then a pattern), i16 is 1024, the framed i32
-- file is 60 words in frames of 10, 20 and 30.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_binio_pkg.all;
use tbf.tbf_hal_pkg.all;

entity tb_tbf_tbv2 is
  generic (
    g_FAIL     : integer := 0;
    g_N        : integer := 40000;
    g_DATA_DIR : string := "";
    g_SHM_NAME : string := ""
  );
end entity tb_tbf_tbv2;

architecture RTL of tb_tbf_tbv2 is
begin

  tbf_watchdog(1 ms);

  p_Main : process
    constant c_I8_N  : integer := 512;
    constant c_I16_N : integer := 1024;
    constant c_Fr_N  : integer := 60;
    variable v_F     : real_vector(0 to g_N - 1);
    variable v_Back  : real_vector(0 to g_N - 1);
    variable v_I8    : integer_vector(0 to c_I8_N - 1);
    variable v_I16   : integer_vector(0 to c_I16_N - 1);
    variable v_Data  : t_ivec_acc;
    variable v_Frames : t_ivec_acc;
    variable v_Sum   : integer;
    variable st, n   : integer;
  begin
    tbf_init("tb_tbf_tbv2");

    tbf_test("f64");
    if g_SHM_NAME'length > 0 then
      -- Accelerated path: Python (or another peer) preloaded blob 1.
      tbf_hal_attach(g_SHM_NAME, 0, st);
      check_eq(st, TBF_HAL_OK, "shm attach");
      tbf_hal_read_f64(0, 1, v_F, n, st);
      check_eq(st, TBF_HAL_OK, "shm read_f64");
      check_eq(n, g_N, "shm f64 count");
      if g_FAIL = 1 then
        v_F(0) := v_F(0) + 1.0;
      end if;
      tbf_hal_write_f64(0, 2, v_F, st);
      check_eq(st, TBF_HAL_OK, "shm write_f64");
      tbf_hal_read_f64(0, 2, v_Back, n, st);
      check_eq(st, TBF_HAL_OK, "shm reread");
      check_eq(n, g_N, "shm rewrite count");
      check_true(v_Back(0) = v_F(0), "shm f64_0");
      check_true(v_Back(g_N - 1) = v_F(g_N - 1), "shm f64_last");
    else
      check_eq(tbf_bv_count(g_DATA_DIR & "tbv2_f64.bin"), g_N, "f64 count");
      v_F := tbf_bv_read_f64(g_DATA_DIR & "tbv2_f64.bin");
      if g_FAIL = 1 then
        v_F(0) := v_F(0) + 1.0;
      end if;
      tbf_bv_check_f64(g_DATA_DIR & "tbv2_f64.bin", v_F, "f64 bits");
      tbf_bv_write_f64("tbv2_f64_out.bin", v_F);
      v_Back := tbf_bv_read_f64("tbv2_f64_out.bin");
      tbf_bv_check_f64(g_DATA_DIR & "tbv2_f64.bin", v_Back, "f64 rewrite");
    end if;

    tbf_test("i8");
    check_eq(tbf_bv_count(g_DATA_DIR & "tbv2_i8.bin"), c_I8_N, "i8 count");
    v_I8 := tbf_bv_read_i(g_DATA_DIR & "tbv2_i8.bin");
    check_eq(v_I8(0), -128, "i8 min");
    check_eq(v_I8(1), 127, "i8 max");
    for i in 2 to c_I8_N - 1 loop
      check_eq(v_I8(i), ((i - 2) * 17) mod 256 - 128, "i8");
    end loop;

    tbf_test("i16");
    check_eq(tbf_bv_count(g_DATA_DIR & "tbv2_i16.bin"), c_I16_N, "i16 count");
    v_I16 := tbf_bv_read_i(g_DATA_DIR & "tbv2_i16.bin");
    check_eq(v_I16(0), -32768, "i16 min");
    check_eq(v_I16(1), 32767, "i16 max");
    for i in 2 to c_I16_N - 1 loop
      check_eq(v_I16(i), ((i - 2) * 37) mod 65536 - 32768, "i16");
    end loop;

    -- Questa's REAL range is +-1.0e308, below the binary64 maximum. The reader
    -- clamps instead of raising a range error (regression for the Questa
    -- fatal in p_ldexp on the max-finite golden sample). Exercised on every
    -- simulator through an explicit max_real of 1.0e308.
    tbf_test("clamp");
    check_true(tbf_bv_f64_over(x"7FEFFFFFFFFFFFFF", 1.0e308), "max finite over 1e308");
    check_true(not tbf_bv_f64_over(x"7FE0000000000000", 1.0e308), "2^1023 fits 1e308");
    check_true(tbf_bv_unpack_f64(x"7FEFFFFFFFFFFFFF", 1.0e308) = 1.0e308, "clamp +max");
    check_true(tbf_bv_unpack_f64(x"FFEFFFFFFFFFFFFF", 1.0e308) = -1.0e308, "clamp -max");
    check_true(tbf_bv_unpack_f64(x"7FE0000000000000", 1.0e308) = 2.0**1023, "2^1023 exact");
    if real'high > 1.7e308 then
      check_true(not tbf_bv_f64_over(x"7FEFFFFFFFFFFFFF"), "max finite fits real'high");
    else
      check_true(tbf_bv_unpack_f64(x"7FEFFFFFFFFFFFFF") = real'high, "clamp to real'high");
    end if;

    tbf_test("frames");
    tbf_bv_read_frames(g_DATA_DIR & "tbv2_i32_frames.bin", v_Data, v_Frames);
    check_eq(v_Data.all'length, c_Fr_N, "frame data length");
    check_eq(v_Frames.all'length, 3, "nframes");
    check_eq(v_Frames(0), 10, "frame0");
    check_eq(v_Frames(1), 20, "frame1");
    check_eq(v_Frames(2), 30, "frame2");
    check_eq(v_Data(0), -5, "frame data0");
    check_eq(v_Data(c_Fr_N - 1), 54, "frame data last");
    v_Sum := 0;
    for i in 0 to v_Frames.all'length - 1 loop
      v_Sum := v_Sum + v_Frames(i);
    end loop;
    check_eq(v_Sum, c_Fr_N, "frame sum");
    tbf_bv_write_frames("tbv2_i32_frames_out.bin", v_Data.all, v_Frames.all, tbf_bv_i32);
    deallocate(v_Data);
    deallocate(v_Frames);
    tbf_bv_read_frames("tbv2_i32_frames_out.bin", v_Data, v_Frames);
    check_eq(v_Data(0), -5, "frame rewrite0");
    check_eq(v_Frames(2), 30, "frame rewrite2");
    deallocate(v_Data);
    deallocate(v_Frames);

    report "TBV2 sim_ok" severity note;
    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
