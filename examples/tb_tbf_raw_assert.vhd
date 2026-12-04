--------------------------------------------------------------------------------
-- tb_tbf_raw_assert.vhd
-- A passing tbf check plus a bare VHDL assert at severity error. The runner
-- must FAIL this bench (foreign_assert) unless --allow-assert is set.
-- g_FAIL is unused; it exists so questa/Run-TbfQuesta.bat can pass
-- -gg_FAIL=0 on the fail run.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;

entity tb_tbf_raw_assert is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_raw_assert;

architecture sim of tb_tbf_raw_assert is
begin

  -- Purpose: One passing check, then a raw severity-error assert that tbf's
  --          VHDL summary does not record.
  p_Main : process
  begin
    tbf_init("tb_tbf_raw_assert");
    if tbf_run("checks_pass") then
      check_eq(1, 1, "ok");
    end if;
    assert false report "raw assert from DUT side" severity error;
    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
