--------------------------------------------------------------------------------
-- tbf_task_pkg.vhd  (feasibility probe, not part of the tbf core)
-- Dynamic "start soon / kill" tasks on top of static VHDL processes.
-- Pool of worker processes (one `generate` loop written by the user) plus a
-- command queue in a protected object. A spawn only enqueues. An idle worker
-- polls the queue on the clock edge, so a task starts at the next clock edge
-- after tbf_spawn. Kill is cooperative: it is seen at the task's next
-- tbf_tick. More spawns than workers simply wait in the queue.
-- Plain VHDL-2008, no resolved signals, no simulator features.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

package tbf_task_ctrl_pkg is

  constant c_TBF_MAX_TASKS : natural := 4096;

  -- 0 unused, 1 queued, 2 running, 3 done, 4 killed before start,
  -- 5 kill requested while running, 6 killed and returned
  type t_tbf_job is record
    id   : natural;   -- task handle, 0 means "nothing taken"
    kind : natural;   -- user-defined job number
    arg  : integer;
  end record;

  type t_tbf_pool is protected
    procedure spawn (kind : natural; arg : integer; id : out natural);
    procedure take (job : out t_tbf_job);
    procedure finish (id : natural; result : integer);
    procedure kill (id : natural);
    impure function killed (id : natural) return boolean;
    impure function status (id : natural) return natural;
    impure function result (id : natural) return integer;
    impure function running return natural;
    impure function queued return natural;
    impure function peak_running return natural;
  end protected t_tbf_pool;

end package tbf_task_ctrl_pkg;

package body tbf_task_ctrl_pkg is

  type t_tbf_pool is protected body

    type t_int_arr is array (1 to c_TBF_MAX_TASKS) of integer;
    variable v_status : t_int_arr := (others => 0);
    variable v_kind   : t_int_arr := (others => 0);
    variable v_arg    : t_int_arr := (others => 0);
    variable v_result : t_int_arr := (others => 0);
    variable v_next   : natural := 1;
    variable v_scan   : natural := 1;  -- all ids below this are not queued
    variable v_run    : natural := 0;
    variable v_peak   : natural := 0;

    procedure spawn (kind : natural; arg : integer; id : out natural) is
    begin
      assert v_next <= c_TBF_MAX_TASKS report "tbf_task: handle table full" severity failure;
      v_status(v_next) := 1;
      v_kind(v_next)   := kind;
      v_arg(v_next)    := arg;
      id := v_next;
      v_next := v_next + 1;
    end procedure spawn;

    procedure take (job : out t_tbf_job) is
    begin
      job.id := 0; job.kind := 0; job.arg := 0;
      while v_scan < v_next and v_status(v_scan) /= 1 loop
        v_scan := v_scan + 1;
      end loop;
      if v_scan < v_next then
        v_status(v_scan) := 2;
        job.id := v_scan; job.kind := v_kind(v_scan); job.arg := v_arg(v_scan);
        v_run := v_run + 1;
        if v_run > v_peak then v_peak := v_run; end if;
      end if;
    end procedure take;

    procedure finish (id : natural; result : integer) is
    begin
      v_run := v_run - 1;
      v_result(id) := result;
      if v_status(id) = 2 then
        v_status(id) := 3;
      elsif v_status(id) = 5 then
        v_status(id) := 6;
      end if;
    end procedure finish;

    procedure kill (id : natural) is
    begin
      if v_status(id) = 1 then
        v_status(id) := 4;
      elsif v_status(id) = 2 then
        v_status(id) := 5;
      end if;
    end procedure kill;

    impure function killed (id : natural) return boolean is
    begin
      return v_status(id) = 4 or v_status(id) = 5;
    end function killed;

    impure function status (id : natural) return natural is
    begin
      return v_status(id);
    end function status;

    impure function result (id : natural) return integer is
    begin
      return v_result(id);
    end function result;

    impure function running return natural is
    begin
      return v_run;
    end function running;

    impure function queued return natural is
      variable n : natural := 0;
    begin
      for i in v_scan to v_next - 1 loop
        if v_status(i) = 1 then n := n + 1; end if;
      end loop;
      return n;
    end function queued;

    impure function peak_running return natural is
    begin
      return v_peak;
    end function peak_running;

  end protected body t_tbf_pool;

end package body tbf_task_ctrl_pkg;

--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use work.tbf_task_ctrl_pkg.all;

package tbf_task_pkg is

  shared variable tbf_pool : t_tbf_pool;
  subtype t_tbf_task is natural;   -- handle from tbf_spawn

  -- Test side
  procedure tbf_spawn (kind : natural; arg : integer; variable h : out t_tbf_task);
  procedure tbf_kill (h : t_tbf_task);
  procedure tbf_join (signal clk : in std_logic; h : t_tbf_task; timeout : time := 1 ms);
  procedure tbf_join_all (signal clk : in std_logic; timeout : time := 1 ms);
  impure function tbf_task_result (h : t_tbf_task) return integer;
  impure function tbf_task_alive (h : t_tbf_task) return boolean;

  -- Let every process woken in the current time step finish its delta cycle.
  -- Simulators order same-delta processes differently, so use this after an
  -- edge when a test must observe what workers did at that same edge.
  procedure tbf_settle;

  -- Worker side (inside one process of the user's generate loop)
  procedure tbf_worker_wait (signal clk : in std_logic; variable job : out t_tbf_job);
  procedure tbf_worker_done (job : t_tbf_job; result : integer := 0);
  -- Await the next rising edge. Test tbf_alive(job) afterwards.
  procedure tbf_tick (signal clk : in std_logic);
  impure function tbf_alive (job : t_tbf_job) return boolean;

end package tbf_task_pkg;

package body tbf_task_pkg is

  procedure tbf_spawn (kind : natural; arg : integer; variable h : out t_tbf_task) is
    variable v_id : natural;
  begin
    tbf_pool.spawn(kind, arg, v_id);
    h := v_id;
  end procedure tbf_spawn;

  procedure tbf_settle is
  begin
    wait for 0 ns;
  end procedure tbf_settle;

  procedure tbf_kill (h : t_tbf_task) is
  begin
    tbf_pool.kill(h);
  end procedure tbf_kill;

  impure function tbf_task_alive (h : t_tbf_task) return boolean is
  begin
    return tbf_pool.status(h) = 1 or tbf_pool.status(h) = 2 or tbf_pool.status(h) = 5;
  end function tbf_task_alive;

  procedure tbf_join (signal clk : in std_logic; h : t_tbf_task; timeout : time := 1 ms) is
    constant c_T0 : time := now;
  begin
    -- running (2) or killed-while-running (5, until the worker returns) or queued (1)
    while tbf_pool.status(h) = 1 or tbf_pool.status(h) = 2 or tbf_pool.status(h) = 5 loop
      assert now - c_T0 <= timeout report "tbf_join: timeout on task " & integer'image(h) severity failure;
      wait until rising_edge(clk);
    end loop;
  end procedure tbf_join;

  procedure tbf_join_all (signal clk : in std_logic; timeout : time := 1 ms) is
    constant c_T0 : time := now;
  begin
    while tbf_pool.running > 0 or tbf_pool.queued > 0 loop
      assert now - c_T0 <= timeout report "tbf_join_all: timeout" severity failure;
      wait until rising_edge(clk);
    end loop;
  end procedure tbf_join_all;

  impure function tbf_task_result (h : t_tbf_task) return integer is
  begin
    return tbf_pool.result(h);
  end function tbf_task_result;

  procedure tbf_worker_wait (signal clk : in std_logic; variable job : out t_tbf_job) is
    variable v_job : t_tbf_job;
  begin
    loop
      tbf_pool.take(v_job);
      exit when v_job.id /= 0;
      wait until rising_edge(clk);
    end loop;
    job := v_job;
  end procedure tbf_worker_wait;

  procedure tbf_worker_done (job : t_tbf_job; result : integer := 0) is
  begin
    tbf_pool.finish(job.id, result);
  end procedure tbf_worker_done;

  impure function tbf_alive (job : t_tbf_job) return boolean is
  begin
    return not tbf_pool.killed(job.id);
  end function tbf_alive;

  procedure tbf_tick (signal clk : in std_logic) is
  begin
    wait until rising_edge(clk);
  end procedure tbf_tick;

end package body tbf_task_pkg;
