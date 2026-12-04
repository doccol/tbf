--------------------------------------------------------------------------------
-- tb_tbf_task_scan.vhd
-- Idle take() must not walk handles that have already finished. Four workers,
-- 10 ns clock. Main spawns 2000 kind-1 jobs (one tbf_tick, then done), joins
-- them, then counts tbf_task_scan_steps over 50 rising edges with an empty
-- queue. That delta is 0. One more job after that must be taken in a handful
-- of scan steps, because the low-water mark sits at the live window.
-- g_FAIL = 0 passes. g_FAIL = 1 stops on TBF FAIL tb_tbf_task_scan.scan.
-- Watchdog bound is 5 ms.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_task_pkg.all;

entity tb_tbf_task_scan is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_task_scan;

architecture RTL of tb_tbf_task_scan is

  constant c_Workers : natural := 4;
  constant c_N       : natural := 2000;
  signal w_Clk : std_logic := '0';

begin

  -- Purpose: Free-running 10 ns clock (5 ns low, 5 ns high).
  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  tbf_watchdog(5 ms);

  g_Workers : for i in 0 to c_Workers - 1 generate
    -- Purpose: One pool worker. Kind 1 ticks once and finishes.
    p_Worker : process
      variable v_Job : t_tbf_job;
    begin
      loop
        tbf_worker_wait(w_Clk, v_Job);
        case v_Job.kind is
          when 1 =>
            tbf_tick(w_Clk);
          when others =>
            tbf_fail("unknown job kind");
        end case;
        tbf_worker_done(v_Job, 0);
      end loop;
    end process p_Worker;
  end generate g_Workers;

  -- Purpose: Fill the handle table, then check idle and post-drain scan cost.
  p_Main : process
    variable v_H : t_tbf_task;
    variable v_S0 : natural;
    variable v_S1 : natural;
    variable v_Used : integer;
  begin
    tbf_init("tb_tbf_task_scan");
    tbf_test("scan");

    for i in 1 to c_N loop
      tbf_spawn(1, 0, v_H);
    end loop;
    tbf_join_all(w_Clk);

    v_S0 := tbf_task_scan_steps;
    for i in 1 to 50 loop
      wait until rising_edge(w_Clk);
    end loop;
    check_eq(integer(tbf_task_scan_steps - v_S0), 0, "idle_scan_zero");

    v_S1 := tbf_task_scan_steps;
    tbf_spawn(1, 0, v_H);
    tbf_join(w_Clk, v_H);
    v_Used := integer(tbf_task_scan_steps - v_S1);
    if g_FAIL = 1 then
      check_true(false, "scan_after_2000_small");
    else
      check_true(v_Used <= 16, "scan_after_2000_small");
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
