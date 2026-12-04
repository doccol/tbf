--------------------------------------------------------------------------------
-- tb_tasks.vhd (probe): dynamic tasks on a worker pool.
-- Jobs: 1 = count rising edges of w_Flag until killed, returns the count
--       2 = wait arg cycles, then check the DUT-side counter, returns arg
--       3 = drive w_Drv(slot) high for arg cycles then low, returns slot
-- 5 spawns on a 3-worker pool: the last two queue and start when workers free.
-- g_FAIL = 1: a task's check fails (expected 5 got 4) so the run must stop.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
library tbf;
use tbf.tbf_pkg.all;
use work.tbf_task_ctrl_pkg.all;
use work.tbf_task_pkg.all;

entity tb_tasks is
  generic (g_FAIL : integer := 0);
end entity;

architecture sim of tb_tasks is
  constant c_Workers : natural := 3;
  signal w_Clk  : std_logic := '0';
  signal w_Flag : std_logic := '0';
  signal w_Cnt  : natural := 0;
  signal w_Drv  : std_logic_vector(0 to c_Workers - 1) := (others => '0');
begin
  w_Clk <= not w_Clk after 5 ns;
  tbf_watchdog(100 us);

  -- Flag toggles every cycle so the monitor sees one edge per 2 clocks.
  p_Flag : process (w_Clk) begin
    if rising_edge(w_Clk) then
      w_Flag <= not w_Flag;
      w_Cnt  <= w_Cnt + 1;
    end if;
  end process;

  g_Workers : for i in 0 to c_Workers - 1 generate
    p_Worker : process
      variable v_Job : t_tbf_job;
      variable v_N   : integer;
      variable v_Start : natural;
    begin
      tbf_worker_wait(w_Clk, v_Job);
      v_N := 0;
      case v_Job.kind is
        when 1 =>
          while tbf_alive(v_Job) loop
            tbf_tick(w_Clk);
            if w_Flag = '1' then v_N := v_N + 1; end if;
          end loop;
        when 2 =>
          v_Start := w_Cnt;
          for k in 1 to v_Job.arg loop tbf_tick(w_Clk); end loop;
          check_eq(w_Cnt - v_Start, v_Job.arg + g_FAIL, "task2 cycles");
          v_N := v_Job.arg;
        when 3 =>
          w_Drv(i) <= '1';
          for k in 1 to v_Job.arg loop tbf_tick(w_Clk); end loop;
          w_Drv(i) <= '0';
          v_N := i;
        when others =>
          tbf_fail("unknown job kind " & integer'image(v_Job.kind));
      end case;
      tbf_worker_done(v_Job, v_N);
    end process;
  end generate;

  p_Test : process
    variable h_Mon, h_A, h_B, h_C, h_D : t_tbf_task;
    variable v_T : time;
  begin
    tbf_init("tb_tasks");
    tbf_test("spawn_queue_join");
    tbf_spawn(1, 0, h_Mon);              -- monitor, runs until killed
    tbf_spawn(2, 5, h_A);
    tbf_spawn(3, 4, h_B);
    tbf_spawn(2, 3, h_C);                -- no free worker: queued
    tbf_spawn(2, 2, h_D);                -- queued
    await_cycles(w_Clk, 1);
    tbf_settle;                          -- workers take their jobs at this same edge
    check_eq(tbf_pool.running, 3, "running after spawn");
    check_eq(tbf_pool.queued, 2, "queued after spawn");
    tbf_join(w_Clk, h_A);
    tbf_join(w_Clk, h_B);
    tbf_join(w_Clk, h_C);
    tbf_join(w_Clk, h_D);
    check_eq(tbf_task_result(h_A), 5, "A result");
    check_eq(tbf_task_result(h_C), 3, "C result");
    check_eq(tbf_task_result(h_D), 2, "D result");
    check_eq(tbf_pool.peak_running, 3, "peak workers");

    tbf_test("kill_running");
    await_cycles(w_Clk, 20);
    tbf_kill(h_Mon);
    tbf_join(w_Clk, h_Mon);
    check_true(not tbf_task_alive(h_Mon), "monitor stopped");
    -- 1 job ran from spawn (edge 1) to kill; flag toggles each cycle
    check_in_range(tbf_task_result(h_Mon), 12, 15, "monitor count");
    check_eq(tbf_pool.status(h_Mon), 6, "killed and returned");

    tbf_test("kill_queued_and_restart");
    -- Fill all three workers with long jobs, queue one more, kill the queued one.
    tbf_spawn(2, 30, h_A); tbf_spawn(2, 30, h_B); tbf_spawn(2, 30, h_C);
    tbf_spawn(2, 7, h_D);
    await_cycles(w_Clk, 2);
    tbf_settle;
    tbf_kill(h_D);
    check_eq(tbf_pool.status(h_D), 4, "queued task killed before start");
    tbf_join_all(w_Clk);
    check_eq(tbf_pool.running, 0, "all idle");
    -- Workers are reusable: new task starts on the next clock edge
    v_T := now;
    tbf_spawn(3, 2, h_A);
    tbf_join(w_Clk, h_A);
    check_true(now - v_T <= 60 ns, "restart latency");
    tbf_finish;
    wait;
  end process;
end architecture;
