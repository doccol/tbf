--------------------------------------------------------------------------------
-- tb_tbf_time.vhd
-- Wait past the 32-bit nanosecond limit (2.147 s) with no free-running clock.
-- g_FAIL = 0 checks that the suite is still alive and exits 0.
-- g_FAIL = 1 fails on purpose so the TBF FAIL line shows 2148000000 ns.
-- Watchdog is a single wait of 3 sec.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;

entity tb_tbf_time is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_time;

architecture sim of tb_tbf_time is
begin

  tbf_watchdog(3 sec);

  -- Purpose: Sit for 2148 ms, then pass or record one deliberate failure.
  p_Main : process
  begin
    tbf_init("tb_tbf_time");
    tbf_test("after_overflow");
    wait for 2148 ms;
    if g_FAIL = 0 then
      check_eq(1, 1, "alive_after_2_148s");
      tbf_finish;
    else
      check_eq(1, 0, "deliberate_after_overflow");
    end if;
    wait;
  end process p_Main;

end architecture sim;
