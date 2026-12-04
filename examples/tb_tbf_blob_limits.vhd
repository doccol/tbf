--------------------------------------------------------------------------------
-- tb_tbf_blob_limits.vhd
-- Load a file larger than 64 KiB (the old scratch) and track length for
-- a blob id above 1024. g_FILE is the path, g_EXPECT is the file size.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_hal_pkg.all;
use tbf.tbf_blob_pkg.all;

entity tb_tbf_blob_limits is
  generic (
    g_FILE   : string := "";
    g_EXPECT : natural := 0
  );
end entity tb_tbf_blob_limits;

architecture sim of tb_tbf_blob_limits is
begin
  p_Main : process
    variable id  : integer;
    variable n   : natural;
    variable st  : integer;
    variable buf : t_tbf_u8(0 to 7);
  begin
    tbf_init("tb_tbf_blob_limits");
    tbf_test("limits");
    tbf_blob_clear;

    id := tbf_blob_load(g_FILE);
    check_true(id > 0, "load id");
    check_eq(tbf_blob_len(id), g_EXPECT, "load len over 64 KiB");

    buf := (0, 1, 2, 3, 4, 5, 6, 7);
    tbf_blob_put_at(1025, buf);
    check_eq(tbf_blob_len(1025), 8, "len id 1025");

    tbf_finish;
    wait;
  end process;
end architecture sim;
