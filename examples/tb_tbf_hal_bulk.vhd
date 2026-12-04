--------------------------------------------------------------------------------
-- tb_tbf_hal_bulk.vhd
-- 40k f64 write-then-read through tbf_hal. Prints TBF HAL BULK wall stamps.
-- Pytest reconstructs the unsigned 64-bit delta and applies the 1 ms gate
-- when the NVC body is in use. Portable bodies check bit-exact values only.
-- g_N is the element count (default 40000). g_FAIL=1 corrupts one sample.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_hal_pkg.all;

entity tb_tbf_hal_bulk is
  generic (
    g_FAIL : natural := 0;
    g_N    : integer := 40000
  );
end entity tb_tbf_hal_bulk;

architecture sim of tb_tbf_hal_bulk is
begin

  p_Main : process
    variable v_A, v_B          : real_vector(0 to g_N - 1);
    variable st, n             : integer;
    variable lo0, hi0, lo1, hi1 : integer;
  begin
    tbf_init("tb_tbf_hal_bulk");
    tbf_test("f64_bulk");

    tbf_hal_attach("tbf_hal_bulk", 0, st);
    check_eq(st, TBF_HAL_OK, "attach");

    for i in 0 to g_N - 1 loop
      v_A(i) := real(i) * 0.25 - 1000.0;
    end loop;
    if g_FAIL = 1 then
      v_A(0) := v_A(0) + 1.0;
    end if;

    tbf_hal_wall_ns(lo0, hi0);
    tbf_hal_write_f64(0, 1, v_A, st);
    check_eq(st, TBF_HAL_OK, "write_f64");
    tbf_hal_read_f64(0, 1, v_B, n, st);
    tbf_hal_wall_ns(lo1, hi1);
    check_eq(st, TBF_HAL_OK, "read_f64");
    check_eq(n, g_N, "f64_n");

    if g_FAIL = 1 then
      check_true(v_B(0) /= real(0) * 0.25 - 1000.0, "corrupted");
      tbf_fail("tb_tbf_hal_bulk deliberate");
    end if;

    check_true(v_B(0) = v_A(0), "f64_0");
    check_true(v_B(1) = v_A(1), "f64_1");
    check_true(v_B(g_N - 1) = v_A(g_N - 1), "f64_last");
    check_true(v_B(g_N / 2) = v_A(g_N / 2), "f64_mid");

    -- Timing is judged in Python from the unsigned 64-bit wall stamps.
    -- integer'image of the two halves is enough to reconstruct them.
    report "TBF HAL BULK lo0=" & integer'image(lo0)
      & " hi0=" & integer'image(hi0)
      & " lo1=" & integer'image(lo1)
      & " hi1=" & integer'image(hi1)
      severity note;

    tbf_finish;
    wait;
  end process;

end architecture sim;
