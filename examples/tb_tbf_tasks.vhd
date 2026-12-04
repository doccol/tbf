--------------------------------------------------------------------------------
-- tb_tbf_tasks.vhd
-- Self-check for the worker pool. Three workers, 10 ns clock.
-- Jobs:
--   1  count ticks until the cooperative kill is visible, return the count
--   2  tbf_ticks(arg), return arg
--   3  one tick, return arg + arg2
--   5  raw wait, then tbf_task_here, check the context name is "here"
--   9  check_eq(0, g_FAIL); g_FAIL = 1 fails inside test worker_failure
-- Prints TASKSIG lines from the main process only, after settle or join,
-- so ghdl, nvc and fork emit the same text.
-- g_FAIL = 0 passes. g_FAIL = 1 stops on TBF FAIL tb_tbf_tasks.worker_failure
-- with task= set from the worker.
-- Watchdog bound is 500 us.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use std.textio.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_task_pkg.all;

entity tb_tbf_tasks is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_tasks;

architecture RTL of tb_tbf_tasks is

  constant c_Workers : natural := 3;
  signal w_Clk : std_logic := '0';
  signal w_Cyc : natural := 0;

begin

  -- Purpose: Free-running 10 ns clock (5 ns low, 5 ns high).
  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  -- Purpose: Count rising edges. Read it only after tbf_settle.
  p_Cyc : process (w_Clk)
  begin
    if rising_edge(w_Clk) then
      w_Cyc <= w_Cyc + 1;
    end if;
  end process p_Cyc;

  tbf_watchdog(500 us);

  g_Workers : for i in 0 to c_Workers - 1 generate
    -- Purpose: One pool worker. Pull a job, run it, report the result.
    p_Worker : process
      variable v_Job : t_tbf_job;
      variable v_N   : integer;
      variable v_Np  : positive;
    begin
      loop
        tbf_worker_wait(w_Clk, v_Job);
        v_N := 0;
        case v_Job.kind is
          when 1 =>
            while tbf_alive(v_Job) loop
              tbf_tick(w_Clk);
              v_N := v_N + 1;
            end loop;
          when 2 =>
            v_Np := v_Job.arg;
            tbf_ticks(w_Clk, v_Job, v_Np);
            v_N := v_Job.arg;
          when 3 =>
            tbf_tick(w_Clk);
            v_N := v_Job.arg + v_Job.arg2;
          when 5 =>
            wait until rising_edge(w_Clk);
            tbf_task_here(v_Job);
            check_eq(tbf_current_task, string'("here"), "raw wait context");
            v_N := 1;
          when 9 =>
            check_eq(0, g_FAIL, "worker_failure");
            v_N := 0;
          when others =>
            tbf_fail("unknown job kind");
        end case;
        tbf_worker_done(v_Job, v_N);
      end loop;
    end process p_Worker;
  end generate g_Workers;

  -- Purpose: Spawn, join, kill, and print the TASKSIG trace.
  p_Main : process
    variable h1, h2, h3, h4, h5 : t_tbf_task;
    variable h_q, h_m, h_s, h_l, h_h, h_b : t_tbf_task;
    variable v_l : line;

    function f_img(n : integer) return string is
      constant raw : string := integer'image(n);
    begin
      if raw'length > 0 and raw(raw'left) = ' ' then
        return raw(raw'left + 1 to raw'right);
      end if;
      return raw;
    end function f_img;

    function f_st(s : t_tbf_task_status) return string is
    begin
      case s is
        when s_Unused   => return "unused";
        when s_Queued   => return "queued";
        when s_Running  => return "running";
        when s_Done     => return "done";
        when s_Cancelled => return "cancelled";
        when s_Killed   => return "killed";
      end case;
    end function f_st;

    procedure p_sig(s : string) is
    begin
      write(v_l, string'("TASKSIG "));
      write(v_l, s);
      writeline(output, v_l);
    end procedure p_sig;

    function f_bool(b : boolean) return string is
    begin
      if b then
        return "1";
      end if;
      return "0";
    end function f_bool;
  begin
    tbf_init("tb_tbf_tasks");

    tbf_test("queue");
    tbf_spawn(2, 4, h1);
    tbf_spawn(2, 3, h2, "alpha");
    tbf_spawn(2, 2, h3, "beta");
    tbf_spawn(2, 1, h4);
    tbf_spawn(2, 6, h5, "gamma");
    check_eq(tbf_task_name(h1), string'("task1"), "default name");
    check_eq(tbf_task_name(h2), string'("alpha"), "given name");
    check_eq(tbf_task_name(h4), string'("task4"), "default name 4");
    await_cycles(w_Clk, 1);
    tbf_settle;
    check_eq(w_Cyc, 1, "first edge");
    check_eq(tbf_tasks_running, 3, "running after first edge");
    check_eq(tbf_tasks_queued, 2, "queued after first edge");
    check_eq(tbf_tasks_peak, 3, "peak");
    check_eq(tbf_tasks_spawned, 5, "spawned");
    check_eq(f_st(tbf_task_status(h1)), string'("running"), "h1 running");
    check_eq(f_st(tbf_task_status(h4)), string'("queued"), "h4 queued");
    check_eq(f_bool(tbf_alive(h5)), string'("1"), "h5 alive");
    p_sig("queue cyc=" & f_img(w_Cyc)
      & " run=" & f_img(tbf_tasks_running)
      & " que=" & f_img(tbf_tasks_queued)
      & " peak=" & f_img(tbf_tasks_peak)
      & " spawned=" & f_img(tbf_tasks_spawned)
      & " n1=" & tbf_task_name(h1)
      & " n2=" & tbf_task_name(h2)
      & " n3=" & tbf_task_name(h3)
      & " n4=" & tbf_task_name(h4)
      & " n5=" & tbf_task_name(h5)
      & " s1=" & f_st(tbf_task_status(h1))
      & " s4=" & f_st(tbf_task_status(h4))
      & " s5=" & f_st(tbf_task_status(h5)));

    tbf_test("join");
    tbf_join(w_Clk, h3);
    -- The edge that observes the finish is also the edge a freed worker
    -- takes the next queued job. Settle so the counts are past that delta.
    tbf_settle;
    check_eq(tbf_task_result(h3), 2, "beta result");
    check_eq(f_st(tbf_task_status(h3)), string'("done"), "beta done");
    check_eq(f_bool(tbf_alive(h3)), string'("0"), "beta dead");
    check_eq(tbf_current_task, string'(""), "context clear after join");
    check_eq(tbf_tasks_running, 2, "two running after beta");
    check_eq(tbf_tasks_queued, 1, "one still queued");
    p_sig("join3 cyc=" & f_img(w_Cyc)
      & " result=" & f_img(tbf_task_result(h3))
      & " st=" & f_st(tbf_task_status(h3))
      & " alive=" & f_bool(tbf_alive(h3))
      & " run=" & f_img(tbf_tasks_running)
      & " que=" & f_img(tbf_tasks_queued));

    tbf_join(w_Clk, h2);
    tbf_join(w_Clk, h4);
    tbf_join(w_Clk, h1);
    tbf_join(w_Clk, h5);
    tbf_join_all(w_Clk);
    check_eq(tbf_task_result(h1), 4, "task1 result");
    check_eq(tbf_task_result(h2), 3, "alpha result");
    check_eq(tbf_task_result(h4), 1, "task4 result");
    check_eq(tbf_task_result(h5), 6, "gamma result");
    check_eq(tbf_tasks_running, 0, "idle running");
    check_eq(tbf_tasks_queued, 0, "idle queued");
    p_sig("joined cyc=" & f_img(w_Cyc)
      & " r1=" & f_img(tbf_task_result(h1))
      & " r2=" & f_img(tbf_task_result(h2))
      & " r3=" & f_img(tbf_task_result(h3))
      & " r4=" & f_img(tbf_task_result(h4))
      & " r5=" & f_img(tbf_task_result(h5))
      & " run=" & f_img(tbf_tasks_running)
      & " que=" & f_img(tbf_tasks_queued)
      & " peak=" & f_img(tbf_tasks_peak));

    tbf_test("kill_queued");
    tbf_spawn(2, 15, h1, "a");
    tbf_spawn(2, 15, h2, "b");
    tbf_spawn(2, 15, h3, "c");
    tbf_spawn(2, 4, h_q, "qd");
    await_cycles(w_Clk, 1);
    tbf_settle;
    check_eq(tbf_tasks_running, 3, "full pool");
    check_eq(tbf_tasks_queued, 1, "one queued");
    tbf_kill(h_q);
    check_eq(f_st(tbf_task_status(h_q)), string'("cancelled"), "queued kill");
    check_eq(f_bool(tbf_alive(h_q)), string'("0"), "queued not alive");
    check_eq(tbf_tasks_queued, 0, "queue drained by kill");
    check_eq(tbf_task_result(h_q), 0, "cancelled has no result");
    p_sig("killq cyc=" & f_img(w_Cyc)
      & " st=" & f_st(tbf_task_status(h_q))
      & " alive=" & f_bool(tbf_alive(h_q))
      & " run=" & f_img(tbf_tasks_running)
      & " que=" & f_img(tbf_tasks_queued)
      & " result=" & f_img(tbf_task_result(h_q)));
    tbf_join(w_Clk, h_q);
    tbf_join_all(w_Clk);
    check_eq(tbf_task_result(h1), 15, "a finished");
    check_eq(tbf_tasks_running, 0, "after killers join");
    p_sig("killq_done cyc=" & f_img(w_Cyc)
      & " ra=" & f_img(tbf_task_result(h1))
      & " rq=" & f_img(tbf_task_result(h_q))
      & " stq=" & f_st(tbf_task_status(h_q))
      & " run=" & f_img(tbf_tasks_running));

    tbf_test("kill_running");
    h_m := tbf_spawn(1, 0, "mon");
    await_cycles(w_Clk, 1);
    tbf_settle;
    check_eq(f_st(tbf_task_status(h_m)), string'("running"), "mon started");
    await_cycles(w_Clk, 3);
    tbf_kill(h_m);
    check_eq(f_bool(tbf_alive(h_m)), string'("1"), "still alive at kill edge");
    check_eq(f_st(tbf_task_status(h_m)), string'("running"), "status at kill edge");
    await_cycles(w_Clk, 1);
    tbf_settle;
    check_eq(tbf_task_result(h_m), 4, "result stored at finish edge");
    check_eq(f_bool(tbf_alive(h_m)), string'("1"), "R3 still alive at finish edge");
    check_eq(f_st(tbf_task_status(h_m)), string'("running"), "R3 status at finish edge");
    await_cycles(w_Clk, 1);
    tbf_settle;
    check_eq(f_bool(tbf_alive(h_m)), string'("0"), "dead after finish edge");
    check_eq(f_st(tbf_task_status(h_m)), string'("killed"), "killed status");
    check_eq(tbf_task_result(h_m), 4, "kill count");
    p_sig("killrun cyc=" & f_img(w_Cyc)
      & " result=" & f_img(tbf_task_result(h_m))
      & " st=" & f_st(tbf_task_status(h_m))
      & " alive=" & f_bool(tbf_alive(h_m))
      & " name=" & tbf_task_name(h_m));

    tbf_test("kill_all");
    h1 := tbf_spawn(1, 0, "k1");
    h2 := tbf_spawn(1, 0, "k2");
    h3 := tbf_spawn(1, 0, "k3");
    await_cycles(w_Clk, 1);
    tbf_settle;
    check_eq(tbf_tasks_running, 3, "three monitors");
    tbf_kill_all;
    check_eq(f_bool(tbf_alive(h1)), string'("1"), "kill_all not visible yet");
    tbf_join_all(w_Clk);
    check_eq(tbf_task_result(h1), 1, "k1 ticks");
    check_eq(tbf_task_result(h2), 1, "k2 ticks");
    check_eq(tbf_task_result(h3), 1, "k3 ticks");
    check_eq(f_st(tbf_task_status(h2)), string'("killed"), "k2 killed");
    check_eq(tbf_tasks_running, 0, "pool empty after kill_all");
    p_sig("killall cyc=" & f_img(w_Cyc)
      & " r1=" & f_img(tbf_task_result(h1))
      & " r2=" & f_img(tbf_task_result(h2))
      & " r3=" & f_img(tbf_task_result(h3))
      & " st=" & f_st(tbf_task_status(h1))
      & " run=" & f_img(tbf_tasks_running)
      & " que=" & f_img(tbf_tasks_queued));

    tbf_test("spawn_after");
    tbf_spawn_after(20 ns, 2, 1, h_s, "later");
    check_eq(f_st(tbf_task_status(h_s)), string'("queued"), "delayed is queued");
    await_cycles(w_Clk, 1);
    tbf_settle;
    check_eq(tbf_tasks_running, 0, "not eligible after 10 ns");
    check_eq(tbf_tasks_queued, 1, "still queued");
    check_eq(f_st(tbf_task_status(h_s)), string'("queued"), "status still queued");
    await_cycles(w_Clk, 1);
    tbf_settle;
    check_eq(tbf_tasks_running, 1, "eligible after 20 ns");
    check_eq(f_st(tbf_task_status(h_s)), string'("running"), "started");
    p_sig("after cyc=" & f_img(w_Cyc)
      & " run=" & f_img(tbf_tasks_running)
      & " que=" & f_img(tbf_tasks_queued)
      & " st=" & f_st(tbf_task_status(h_s)));
    tbf_join(w_Clk, h_s);
    check_eq(tbf_task_result(h_s), 1, "later result");
    check_eq(f_st(tbf_task_status(h_s)), string'("done"), "later done");
    p_sig("after_done cyc=" & f_img(w_Cyc)
      & " result=" & f_img(tbf_task_result(h_s))
      & " st=" & f_st(tbf_task_status(h_s))
      & " alive=" & f_bool(tbf_alive(h_s)));

    tbf_test("context");
    h_l := tbf_spawn(2, 5, "long");
    h_h := tbf_spawn(5, 0, "here");
    tbf_join(w_Clk, h_h);
    check_eq(tbf_task_result(h_h), 1, "here result");
    check_eq(tbf_current_task, string'(""), "main context empty");
    tbf_join(w_Clk, h_l);
    check_eq(tbf_task_result(h_l), 5, "long result");
    p_sig("context cyc=" & f_img(w_Cyc)
      & " here=" & f_img(tbf_task_result(h_h))
      & " long=" & f_img(tbf_task_result(h_l))
      & " main_empty=" & f_bool(tbf_current_task = "")
      & " name=" & tbf_task_name(h_h));

    tbf_test("sum_and_grow");
    h_b := tbf_spawn(3, 10, "sum", 7);
    tbf_join(w_Clk, h_b);
    check_eq(tbf_task_result(h_b), 17, "arg+arg2");
    for i in 1 to 20 loop
      tbf_spawn(2, 1, h1);
    end loop;
    check_eq(tbf_tasks_queued, 20, "twenty queued at spawn time");
    tbf_join_all(w_Clk);
    check_eq(tbf_tasks_running, 0, "grown pool idle");
    check_eq(tbf_tasks_queued, 0, "grown queue empty");
    check_eq(tbf_tasks_peak, 3, "peak stays at workers");
    check_eq(tbf_task_result(h1), 1, "last short result");
    p_sig("grow cyc=" & f_img(w_Cyc)
      & " sum=" & f_img(tbf_task_result(h_b))
      & " last=" & f_img(tbf_task_result(h1))
      & " spawned=" & f_img(tbf_tasks_spawned)
      & " peak=" & f_img(tbf_tasks_peak)
      & " run=" & f_img(tbf_tasks_running)
      & " que=" & f_img(tbf_tasks_queued)
      & " name=" & tbf_task_name(h_b));

    tbf_test("worker_failure");
    h_b := tbf_spawn(9, 0, "checker");
    tbf_join(w_Clk, h_b);
    check_eq(tbf_task_result(h_b), 0, "failure job result");
    check_eq(tbf_current_task, string'(""), "cleared after failing job");
    p_sig("failpath cyc=" & f_img(w_Cyc)
      & " result=" & f_img(tbf_task_result(h_b))
      & " name=" & tbf_task_name(h_b)
      & " spawned=" & f_img(tbf_tasks_spawned));

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
