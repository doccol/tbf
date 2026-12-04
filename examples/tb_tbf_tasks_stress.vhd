--------------------------------------------------------------------------------
-- tb_tbf_tasks_stress.vhd
-- Spawns g_N short tasks on a 4-worker pool so the growable handle table
-- doubles many times (initial capacity 8). Task i returns 2*i. Checks every
-- result, the task names, the totals, and that the pool drains.
-- g_FAIL = 1 expects a wrong result for one handle, so the run stops on
-- TBF FAIL tb_tbf_tasks_stress.verify.
-- Run: lib/tbf/run.sh ghdl tb_tbf_tasks_stress
-- Watchdog bound is 2 ms. Clock period is 10 ns.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_task_pkg.all;

entity tb_tbf_tasks_stress is
  generic (
    g_N    : positive := 5000;
    g_FAIL : integer := 0
  );
end entity tb_tbf_tasks_stress;

architecture RTL of tb_tbf_tasks_stress is

  constant c_Workers : natural := 4;
  signal w_Clk : std_logic := '0';

begin

  -- Purpose: Free-running 10 ns clock.
  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  tbf_watchdog(2 ms);

  g_Workers : for i in 0 to c_Workers - 1 generate
    -- Purpose: One pool worker. Job kind 1 returns 2 * arg after one tick.
    p_Worker : process
      variable v_Job : t_tbf_job;
    begin
      loop
        tbf_worker_wait(w_Clk, v_Job);
        tbf_tick(w_Clk);
        tbf_worker_done(v_Job, 2 * v_Job.arg);
      end loop;
    end process p_Worker;
  end generate g_Workers;

  -- Purpose: Spawn g_N tasks, join them all, verify each result.
  p_Main : process
    type t_hand is array (1 to g_N) of t_tbf_task;
    variable v_H   : t_hand;
    variable v_Exp : integer;
  begin
    tbf_init("tb_tbf_tasks_stress");

    tbf_test("spawn_all");
    for i in 1 to g_N loop
      v_H(i) := tbf_spawn(1, i, "t" & integer'image(i));
    end loop;
    check_eq(tbf_tasks_spawned, g_N, "spawned");
    check_true(tbf_tasks_queued >= g_N - c_Workers, "almost all queued");
    tbf_join_all(w_Clk, 1 ms);
    check_eq(tbf_tasks_running, 0, "running");
    check_eq(tbf_tasks_queued, 0, "queued");
    check_eq(tbf_tasks_peak, c_Workers, "peak equals workers");

    tbf_test("verify");
    for i in 1 to g_N loop
      v_Exp := 2 * i;
      if g_FAIL = 1 and i = g_N then
        v_Exp := v_Exp + 1;
      end if;
      check_eq(tbf_task_result(v_H(i)), v_Exp, "result " & integer'image(i));
      check_true(tbf_task_status(v_H(i)) = s_Done, "done " & integer'image(i));
    end loop;
    check_eq(tbf_task_name(v_H(1)), "t1", "name 1");
    check_eq(tbf_task_name(v_H(g_N)), "t" & integer'image(g_N), "name N");

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
