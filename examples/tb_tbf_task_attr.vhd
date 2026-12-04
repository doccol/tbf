--------------------------------------------------------------------------------
-- tb_tbf_task_attr.vhd
-- Task name must survive await_cycles and a Wishbone ack timeout.
-- One worker, 10 ns clock, no DUT. The bus slave stays idle.
-- g_FAIL = 0: job "alice" waits 3 cycles, then check_eq(1, 1) passes.
-- g_FAIL = 1: same wait, then check_eq(0, 1, "boom_after_await") fails
--            with task=alice on the TBF FAIL line.
-- g_FAIL = 2: "alice" writes a bus that never acks (timeout 4). The FAIL
--            line contains task=alice and "ack timeout".
-- Watchdog bound is 20 us.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_task_pkg.all;
use tbf.tbf_wb_pkg.all;

entity tb_tbf_task_attr is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_task_attr;

architecture RTL of tb_tbf_task_attr is

  signal w_Clk : std_logic := '0';
  signal w_M2s : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal w_S2m : t_tbf_wb_s2m := c_tbf_wb_s2m_idle;

begin

  -- Purpose: Free-running 10 ns clock (5 ns low, 5 ns high).
  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  -- Slave never drives ack. w_S2m stays at the idle initial value.
  tbf_watchdog(20 us);

  -- One worker. The test drives the Wishbone master from the job itself,
  -- and the pool has no worker-pin API, so a second worker could steal a
  -- kind-2 write (GHDL did that, leaving "unknown job kind" on the idle
  -- process). Main still runs concurrently and can overwrite task context
  -- during a wait; save/restore is what this TB is checking.
  p_Worker : process
    variable v_Job : t_tbf_job;
  begin
    loop
      tbf_worker_wait(w_Clk, v_Job);
      case v_Job.kind is
        when 1 =>
          await_cycles(w_Clk, 3);
          if g_FAIL = 1 then
            check_eq(0, 1, "boom_after_await");
          else
            check_eq(1, 1, "alive_after_await");
          end if;
        when 2 =>
          tbf_wb_write(w_Clk, w_M2s, w_S2m, 16#10#, x"0000002A", 4);
        when others =>
          tbf_fail("unknown job kind");
      end case;
      tbf_worker_done(v_Job, 0);
    end loop;
  end process p_Worker;

  -- Purpose: Spawn alice, join, and finish. g_FAIL selects the job.
  p_Main : process
    variable h : t_tbf_task;
  begin
    tbf_init("tb_tbf_task_attr");
    tbf_test("attr");
    if g_FAIL = 2 then
      tbf_spawn(2, 0, h, "alice");
    else
      tbf_spawn(1, 0, h, "alice");
    end if;
    tbf_join(w_Clk, h);
    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
