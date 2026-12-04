--------------------------------------------------------------------------------
-- tb_tbf_rig.vhd
-- Warm rig: reads g_SCRIPT and runs it. Endpoint "dev" executes `work <n>`
-- in n clocks and posts dev.done, pulsing req then resp for monitor "guard".
-- g_LEAK = 1: a process variable set by `work 7` is not cleared by RIG_RESET,
-- so the next flow's work runs late.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_mon_pkg.all;
use tbf.tbf_ep_pkg.all;
use tbf.tbf_rig_pkg.all;

entity tb_tbf_rig is
  generic (
    g_SCRIPT : string := "rig.script";
    g_LEAK   : natural := 0
  );
end entity tb_tbf_rig;

architecture sim of tb_tbf_rig is
  signal clk  : std_logic := '0';
  signal req  : std_logic := '0';
  signal resp : std_logic := '0';
begin

  p_Clk : tbf_clk_gen(clk, 10 ns);

  -- Response must arrive 1..4 clocks after req. A late resp trips "guard".
  tbf_mon_window("guard", clk, req, resp, 1, 4);

  p_Dev : process
    variable n        : integer;
    variable extra    : integer;
    variable after7   : boolean := false;
  begin
    loop
      wait until rising_edge(clk);
      if tbf_ep_pending("dev") > 0 then
        tbf_ep_busy("dev", true);
        n := tbf_ep_int(tbf_ep_take("dev"), 1);
        extra := 0;
        if g_LEAK = 1 and after7 then
          extra := 40;
        end if;
        req <= '1';
        wait until rising_edge(clk);
        req <= '0';
        for k in 1 to n + extra loop
          wait until rising_edge(clk);
        end loop;
        resp <= '1';
        wait until rising_edge(clk);
        resp <= '0';
        tbf_ep_post("dev", "done", n);
        tbf_ep_busy("dev", false);
        if n = 7 then
          after7 := true;
        end if;
      end if;
    end loop;
  end process p_Dev;

  p_Main : process
  begin
    tbf_init("tb_tbf_rig");
    tbf_rig_run(g_SCRIPT, tbf_ep_kick_sig, tbf_ep_done_sig);
    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
