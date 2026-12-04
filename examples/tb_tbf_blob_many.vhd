--------------------------------------------------------------------------------
-- tb_tbf_blob_many.vhd
-- More than 1024 live blobs in one flow. The in-memory arena used to stop at
-- 1024 entries and tbf_blob_put failed with HAL status -6 (NOSPACE), which a
-- long warm-rig flow (one blob per payload line) hits after about 500 ops.
-- g_N is how many blobs stay live at once.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_hal_pkg.all;
use tbf.tbf_blob_pkg.all;

entity tb_tbf_blob_many is
  generic (
    g_N : positive := 2500
  );
end entity tb_tbf_blob_many;

architecture sim of tb_tbf_blob_many is
begin
  p_Main : process
    variable id   : integer;
    variable id0  : integer;
    variable n    : natural;
    variable st   : integer;
    variable buf  : t_tbf_u8(0 to 3);
    variable got  : t_tbf_u8(0 to 3);
    variable bad  : natural;
  begin
    tbf_init("tb_tbf_blob_many");
    tbf_test("many_live");
    tbf_blob_clear;
    id0 := 0;
    for k in 0 to g_N - 1 loop
      buf := (k mod 256, (k / 256) mod 256, 16#A5#, 16#5A#);
      tbf_blob_put(buf, id);
      if k = 0 then
        id0 := id;
      end if;
    end loop;
    check_eq(id, id0 + g_N - 1, "last id");
    bad := 0;
    for k in 0 to g_N - 1 loop
      tbf_blob_get(id0 + k, got, n, st);
      if st /= TBF_HAL_OK or n /= 4 or got(0) /= k mod 256
         or got(1) /= (k / 256) mod 256 or got(2) /= 16#A5# then
        bad := bad + 1;
      end if;
    end loop;
    check_eq(bad, 0, "blobs read back");

    tbf_test("free_reuse");
    for k in 0 to g_N - 1 loop
      tbf_blob_free(id0 + k);
    end loop;
    check_eq(tbf_blob_len(id0), 0, "freed len");
    check_eq(tbf_blob_len(id0 + g_N - 1), 0, "freed len last");
    -- A freed id reads as NOBLOB on every HAL, including F1 shm, which
    -- has no free and still holds the old bytes.
    tbf_blob_get(id0, got, n, st);
    check_eq(st, TBF_HAL_ERR_NOBLOB, "get after free");
    check_eq(n, 0, "get after free len");
    buf := (1, 2, 3, 4);
    tbf_blob_put_at(7, buf);
    tbf_blob_get(7, got, n, st);
    check_eq(st, TBF_HAL_OK, "put after free");
    check_eq(got(3), 4, "put after free data");

    tbf_finish;
    wait;
  end process;
end architecture sim;
