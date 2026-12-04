--------------------------------------------------------------------------------
-- tb_tbf_hal.vhd
-- HAL smoke: f64/i32/u8 round-trip and file-of-character save/load. On the
-- portable body, caps and wall are 0. On the NVC body (--accel on, F1 ABI)
-- caps has SHM|BLOB|WALL, wall is a live monotonic clock, a short read
-- truncates, and free is a no-op for SHM blobs (F1 has no shm free).
-- tbf_hal_has(63) and tbf_hal_has(99) must return false without overflowing.
-- g_FAIL = 1: a missing blob must return TBF_HAL_ERR_NOBLOB (and the test
-- then calls tbf_fail so run_all sees it).
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_hal_pkg.all;

entity tb_tbf_hal is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_hal;

architecture sim of tb_tbf_hal is
begin

  p_Main : process
    variable lo, hi, st, n : integer;
    variable f64a, f64b : real_vector(0 to 3);
    variable i32a, i32b : integer_vector(0 to 3);
    variable u8a, u8b   : t_tbf_u8(0 to 7);
    variable tiny       : t_tbf_u8(0 to 1);
  begin
    tbf_init("tb_tbf_hal");
    tbf_test("hal");

    if tbf_hal_has(TBF_CAP_SHM) or tbf_hal_has(TBF_CAP_BLOB) or tbf_hal_has(TBF_CAP_WALL) then
      check_true(tbf_hal_has(TBF_CAP_SHM), "shm cap");
      check_true(tbf_hal_has(TBF_CAP_BLOB), "blob cap");
      check_true(tbf_hal_has(TBF_CAP_WALL), "wall cap");
      check_eq(tbf_hal_caps rem 8, 7, "caps low bits");
    else
      check_eq(tbf_hal_caps, 0, "caps");
      check_true(not tbf_hal_has(TBF_CAP_SHM), "no shm");
      check_true(not tbf_hal_has(TBF_CAP_BLOB), "no blob cap");
      check_true(not tbf_hal_has(TBF_CAP_WALL), "no wall cap");
      tbf_hal_caps(lo, hi);
      check_eq(lo, 0, "caps_lo");
      check_eq(hi, 0, "caps_hi");
      tbf_hal_wall_ns(lo, hi);
      check_eq(lo, 0, "wall_lo");
      check_eq(hi, 0, "wall_hi");
    end if;
    -- bit 62 must be evaluable (2**62 fits in signed t_tbf_i64).
    -- bits 63 and above would overflow 2**bit_index and must return false.
    if tbf_hal_has(62) then
      null;
    end if;
    check_true(not tbf_hal_has(63), "bit 63 out of range");
    check_true(not tbf_hal_has(99), "bit 99 out of range");
    tbf_hal_attach("tb_tbf_hal", 0, st);
    check_eq(st, TBF_HAL_OK, "attach");
    tbf_hal_checkpoint("noop", st);
    check_eq(st, TBF_HAL_OK, "checkpoint no-op");

    if g_FAIL = 1 then
      tbf_hal_read_u8(0, 99, tiny, n, st);
      check_eq(st, TBF_HAL_ERR_NOBLOB, "missing blob status");
      tbf_fail("tb_tbf_hal missing blob");
    end if;

    f64a := (0.0, -1.0, 0.5, 2.0);
    tbf_hal_write_f64(0, 1, f64a, st);
    check_eq(st, TBF_HAL_OK, "write_f64");
    tbf_hal_read_f64(0, 1, f64b, n, st);
    check_eq(st, TBF_HAL_OK, "read_f64");
    check_eq(n, 4, "f64_n");
    check_true(f64b(0) = f64a(0) and f64b(1) = f64a(1) and f64b(2) = f64a(2) and f64b(3) = f64a(3), "f64_vals");

    i32a := (-2147483647, -1, 0, 2147483647);
    tbf_hal_write_i32(0, 2, i32a, st);
    check_eq(st, TBF_HAL_OK, "write_i32");
    tbf_hal_read_i32(0, 2, i32b, n, st);
    check_eq(st, TBF_HAL_OK, "read_i32");
    check_eq(n, 4, "i32_n");
    check_eq(i32b(0), i32a(0), "i32_0");
    check_eq(i32b(3), i32a(3), "i32_3");

    u8a := (0, 1, 2, 3, 252, 253, 254, 255);
    tbf_hal_write_u8(0, 3, u8a, st);
    check_eq(st, TBF_HAL_OK, "write_u8");
    tbf_hal_read_u8(0, 3, u8b, n, st);
    check_eq(st, TBF_HAL_OK, "read_u8");
    check_eq(n, 8, "u8_n");
    check_eq(u8b(0), 0, "u8_0");
    check_eq(u8b(7), 255, "u8_7");

    tbf_hal_read_u8(0, 3, tiny, n, st);
    if tbf_hal_has(TBF_CAP_SHM) or tbf_hal_has(TBF_CAP_BLOB) then
      -- F1 tbf_shm_read_* copies min(dest, blob) and returns the count.
      check_eq(st, TBF_HAL_OK, "short dest truncates");
      check_eq(n, 2, "short dest n");
    else
      check_eq(st, TBF_HAL_ERR_NOSPACE, "short dest");
      check_eq(n, 8, "short dest len");
    end if;

    tbf_hal_save_u8("hal_u8.bin", u8a, st);
    check_eq(st, TBF_HAL_OK, "save_u8");
    u8b := (others => 0);
    tbf_hal_load_u8("hal_u8.bin", u8b, n, st);
    check_eq(st, TBF_HAL_OK, "load_u8");
    check_eq(n, 8, "load_n");
    check_eq(u8b(7), 255, "load_last");

    tbf_hal_load_u8("hal_u8_missing.bin", u8b, n, st);
    check_eq(st, TBF_HAL_ERR_IO, "missing file");

    tbf_hal_write_u8(0, 0, u8a, st);
    check_eq(st, TBF_HAL_ERR_ARG, "id 0 rejected");

    tbf_hal_free(0, 3);
    tbf_hal_read_u8(0, 3, u8b, n, st);
    if tbf_hal_has(TBF_CAP_SHM) or tbf_hal_has(TBF_CAP_BLOB) then
      -- F1 has no shm free; the blob stays in the mapping.
      check_eq(st, TBF_HAL_OK, "shm blob remains after free");
      check_eq(n, 8, "shm blob len");
    else
      check_eq(st, TBF_HAL_ERR_NOBLOB, "freed");
    end if;
    tbf_hal_clear(0);

    tbf_finish;
    wait;
  end process;

end architecture sim;
