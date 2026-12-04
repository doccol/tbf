--------------------------------------------------------------------------------
-- tbf_task_pkg.vhd
-- Dynamic tasks on a fixed pool of worker processes (library tbf).
-- A task is a job record plus a row in a growable handle table owned by the
-- protected pool. The user writes one generate loop of worker processes; each
-- process runs forever:
--   loop
--     tbf_worker_wait(clk, job);     -- block until a job is taken
--     case job.kind is
--       when ... => ... tbf_tick / tbf_ticks ...
--     end case;
--     tbf_worker_done(job, result);
--   end loop;
-- Spawn only enqueues. An idle worker polls on each rising edge, so more
-- spawns than workers wait in the queue. There is no preemption: a task that
-- never calls tbf_tick, tbf_ticks, or otherwise returns holds its worker until
-- it returns. A kill is therefore cooperative.
--
-- Handles are not recycled. A handle stays valid for tbf_alive and
-- tbf_task_result after finish, so a finished row stays s_Done, s_Killed or
-- s_Cancelled for the rest of the run. take and kill_all scan from a
-- low-water mark (the lowest id that is still Queued or Running) up to
-- v_next-1. The scan cost follows that live window, not the total number of
-- tasks ever spawned. take returns immediately when nothing is queued.
--
-- Visibility (process wake order on one edge differs across simulators, so
-- every cross-process hand-off uses a strictly-later time):
--   R1. A task spawned at time T is eligible only on a rising edge with
--       now > T, and now >= T + delay for tbf_spawn_after. It starts on the
--       first edge that is strictly after the spawn time, whoever runs first.
--   R2. tbf_kill on a running task at time T is seen by the worker
--       (tbf_alive(job) = false) only when now > T. tbf_kill on a queued task
--       is immediate: status becomes s_Cancelled and the task never starts.
--       A kill issued in the same delta as that task's start edge races with
--       take (queued-cancel if kill wins, running-kill if take wins). Call
--       tbf_settle after the start edge before killing if the task must be
--       running; the worker still notices only on a later edge.
--   R3. A task that finishes at time T still looks alive (status reads
--       s_Running, tbf_alive(h) is true, tbf_join / tbf_join_all keep waiting)
--       until now > T. The result value is stored at T, immediately.
--   R5. tbf_worker_wait and tbf_task_here set the failure-attribution context
--       (id, name). tbf_tick / tbf_ticks restore the context that was active
--       on entry, because another worker may have overwritten it while this
--       one was suspended. Main-side waits tbf_join, tbf_join_all and
--       tbf_settle clear the context. Checks that run in the same activation
--       right after a resume therefore name the task that just resumed.
--
-- Two processes must not drive one signal. A task must not write a DUT pin
-- that the testbench or another task also writes. Share a bus through a
-- request queue, or give each worker its own signals.
-- Pass time explicitly into the pool. NVC rejects `now` as a default.
-- The protected type lives in tbf_task_ctrl_pkg; the shared variable lives
-- here, after that body, so elaboration order is legal on NVC.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use work.tbf_pkg.all;

package tbf_task_ctrl_pkg is

  type t_tbf_job is record
    id   : natural;
    kind : natural;
    arg  : integer;
    arg2 : integer;
  end record;

  type t_tbf_task_status is
    (s_Unused, s_Queued, s_Running, s_Done, s_Cancelled, s_Killed);

  type t_tbf_pool is protected
    procedure spawn(
      kind  : natural;
      arg   : integer;
      arg2  : integer;
      delay : time;
      t     : time;
      name  : string;
      id    : out natural
    );
    -- Lowest eligible id per R1. id 0 when none is eligible at t.
    procedure take(t : time; job : out t_tbf_job);
    procedure finish(id : natural; result : integer; t : time);
    procedure kill(id : natural; t : time);
    procedure kill_all(t : time);
    impure function is_killed(id : natural; t : time) return boolean;
    -- A task finished at a time >= t still reads s_Running (R3).
    impure function status(id : natural; t : time) return t_tbf_task_status;
    impure function result(id : natural) return integer;
    impure function name(id : natural) return string;
    impure function running return natural;
    impure function queued return natural;
    impure function peak_running return natural;
    impure function total_spawned return natural;
    -- queued = 0, running = 0, and the last finish time is strictly before t.
    impure function idle(t : time) return boolean;
    -- Test/diagnostic counter: loop iterations inside take and kill_all.
    impure function scan_steps return natural;
  end protected t_tbf_pool;

end package tbf_task_ctrl_pkg;

package body tbf_task_ctrl_pkg is

  type t_tbf_pool is protected body

    type t_stat_arr is array (natural range <>) of t_tbf_task_status;
    type t_stat_acc is access t_stat_arr;
    type t_int_arr is array (natural range <>) of integer;
    type t_int_acc is access t_int_arr;
    type t_nat_arr is array (natural range <>) of natural;
    type t_nat_acc is access t_nat_arr;
    type t_time_arr is array (natural range <>) of time;
    type t_time_acc is access t_time_arr;
    type t_bool_arr is array (natural range <>) of boolean;
    type t_bool_acc is access t_bool_arr;
    type t_str is access string;
    type t_str_arr is array (natural range <>) of t_str;
    type t_str_acc is access t_str_arr;

    variable v_cap     : natural := 0;
    variable v_next    : natural := 1;
    variable v_queued  : natural := 0;
    variable v_running : natural := 0;
    variable v_peak    : natural := 0;
    variable v_total   : natural := 0;
    variable v_last_fin : time := time'low;
    -- Lowest id that is still Queued or Running. Finished rows never
    -- return to Queued, so the mark only moves forward.
    variable v_lo      : natural := 1;
    -- Test/diagnostic counter of take and kill_all scan iterations.
    variable v_scan    : natural := 0;

    variable v_stat   : t_stat_acc := null;
    variable v_kind   : t_nat_acc := null;
    variable v_arg    : t_int_acc := null;
    variable v_arg2   : t_int_acc := null;
    variable v_result : t_int_acc := null;
    variable v_spawn  : t_time_acc := null;
    variable v_ready  : t_time_acc := null;
    variable v_kill_t : t_time_acc := null;
    variable v_fin_t  : t_time_acc := null;
    variable v_kill   : t_bool_acc := null;
    variable v_name   : t_str_acc := null;

    function f_img(n : integer) return string is
      constant raw : string := integer'image(n);
    begin
      if raw'length > 0 and raw(raw'left) = ' ' then
        return raw(raw'left + 1 to raw'right);
      end if;
      return raw;
    end function f_img;

    procedure p_advance_lo is
    begin
      while v_lo < v_next loop
        exit when v_stat(v_lo) = s_Queued or v_stat(v_lo) = s_Running;
        v_lo := v_lo + 1;
      end loop;
    end procedure p_advance_lo;

    procedure p_check(id : natural) is
    begin
      assert id >= 1 and id < v_next
        report "tbf_task: invalid handle " & f_img(id)
        severity failure;
    end procedure p_check;

    procedure p_blank(i : natural) is
    begin
      v_stat(i) := s_Unused;
      v_kind(i) := 0;
      v_arg(i) := 0;
      v_arg2(i) := 0;
      v_result(i) := 0;
      v_spawn(i) := time'high;
      v_ready(i) := time'high;
      v_kill_t(i) := time'high;
      v_fin_t(i) := time'high;
      v_kill(i) := false;
      v_name(i) := null;
    end procedure p_blank;

    procedure p_grow(ncap : natural) is
      variable stat2   : t_stat_acc;
      variable kind2   : t_nat_acc;
      variable arg2v   : t_int_acc;
      variable arg22   : t_int_acc;
      variable result2 : t_int_acc;
      variable spawn2  : t_time_acc;
      variable ready2  : t_time_acc;
      variable killt2  : t_time_acc;
      variable fint2   : t_time_acc;
      variable kill2   : t_bool_acc;
      variable name2   : t_str_acc;
    begin
      stat2 := new t_stat_arr(0 to ncap);
      kind2 := new t_nat_arr(0 to ncap);
      arg2v := new t_int_arr(0 to ncap);
      arg22 := new t_int_arr(0 to ncap);
      result2 := new t_int_arr(0 to ncap);
      spawn2 := new t_time_arr(0 to ncap);
      ready2 := new t_time_arr(0 to ncap);
      killt2 := new t_time_arr(0 to ncap);
      fint2 := new t_time_arr(0 to ncap);
      kill2 := new t_bool_arr(0 to ncap);
      name2 := new t_str_arr(0 to ncap);
      for i in 0 to v_cap loop
        stat2(i) := v_stat(i);
        kind2(i) := v_kind(i);
        arg2v(i) := v_arg(i);
        arg22(i) := v_arg2(i);
        result2(i) := v_result(i);
        spawn2(i) := v_spawn(i);
        ready2(i) := v_ready(i);
        killt2(i) := v_kill_t(i);
        fint2(i) := v_fin_t(i);
        kill2(i) := v_kill(i);
        name2(i) := v_name(i);
      end loop;
      deallocate(v_stat);
      deallocate(v_kind);
      deallocate(v_arg);
      deallocate(v_arg2);
      deallocate(v_result);
      deallocate(v_spawn);
      deallocate(v_ready);
      deallocate(v_kill_t);
      deallocate(v_fin_t);
      deallocate(v_kill);
      deallocate(v_name);
      v_stat := stat2;
      v_kind := kind2;
      v_arg := arg2v;
      v_arg2 := arg22;
      v_result := result2;
      v_spawn := spawn2;
      v_ready := ready2;
      v_kill_t := killt2;
      v_fin_t := fint2;
      v_kill := kill2;
      v_name := name2;
      v_cap := ncap;
      for i in (v_cap / 2) + 1 to v_cap loop
        p_blank(i);
      end loop;
    end procedure p_grow;

    procedure p_init is
    begin
      if v_stat /= null then
        return;
      end if;
      v_cap := 8;
      v_stat := new t_stat_arr(0 to v_cap);
      v_kind := new t_nat_arr(0 to v_cap);
      v_arg := new t_int_arr(0 to v_cap);
      v_arg2 := new t_int_arr(0 to v_cap);
      v_result := new t_int_arr(0 to v_cap);
      v_spawn := new t_time_arr(0 to v_cap);
      v_ready := new t_time_arr(0 to v_cap);
      v_kill_t := new t_time_arr(0 to v_cap);
      v_fin_t := new t_time_arr(0 to v_cap);
      v_kill := new t_bool_arr(0 to v_cap);
      v_name := new t_str_arr(0 to v_cap);
      for i in 0 to v_cap loop
        p_blank(i);
      end loop;
    end procedure p_init;

    procedure spawn(
      kind  : natural;
      arg   : integer;
      arg2  : integer;
      delay : time;
      t     : time;
      name  : string;
      id    : out natural
    ) is
      variable v_id : natural;
      variable v_nm : t_str;
    begin
      p_init;
      if v_next > v_cap then
        p_grow(v_cap * 2);
      end if;
      v_id := v_next;
      v_next := v_next + 1;
      v_stat(v_id) := s_Queued;
      v_kind(v_id) := kind;
      v_arg(v_id) := arg;
      v_arg2(v_id) := arg2;
      v_result(v_id) := 0;
      v_spawn(v_id) := t;
      v_ready(v_id) := t + delay;
      v_kill(v_id) := false;
      v_kill_t(v_id) := time'high;
      v_fin_t(v_id) := time'high;
      if name'length = 0 then
        v_nm := new string'("task" & f_img(v_id));
      else
        v_nm := new string'(name);
      end if;
      v_name(v_id) := v_nm;
      v_queued := v_queued + 1;
      v_total := v_total + 1;
      id := v_id;
    end procedure spawn;

    procedure take(t : time; job : out t_tbf_job) is
    begin
      p_init;
      job.id := 0;
      job.kind := 0;
      job.arg := 0;
      job.arg2 := 0;
      if v_queued = 0 then
        return;
      end if;
      p_advance_lo;
      for i in v_lo to v_next - 1 loop
        v_scan := v_scan + 1;
        if v_stat(i) = s_Queued and t > v_spawn(i) and t >= v_ready(i) then
          v_stat(i) := s_Running;
          v_queued := v_queued - 1;
          v_running := v_running + 1;
          if v_running > v_peak then
            v_peak := v_running;
          end if;
          job.id := i;
          job.kind := v_kind(i);
          job.arg := v_arg(i);
          job.arg2 := v_arg2(i);
          p_advance_lo;
          return;
        end if;
      end loop;
    end procedure take;

    procedure finish(id : natural; result : integer; t : time) is
    begin
      p_check(id);
      assert v_stat(id) = s_Running
        report "tbf_task: finish of task that is not running, handle " & f_img(id)
        severity failure;
      v_result(id) := result;
      v_fin_t(id) := t;
      if v_kill(id) then
        v_stat(id) := s_Killed;
      else
        v_stat(id) := s_Done;
      end if;
      v_running := v_running - 1;
      v_last_fin := t;
      p_advance_lo;
    end procedure finish;

    procedure kill(id : natural; t : time) is
    begin
      p_check(id);
      if v_stat(id) = s_Queued then
        v_stat(id) := s_Cancelled;
        v_kill(id) := true;
        v_kill_t(id) := t;
        v_queued := v_queued - 1;
      elsif v_stat(id) = s_Running then
        v_kill(id) := true;
        v_kill_t(id) := t;
      end if;
      p_advance_lo;
    end procedure kill;

    procedure kill_all(t : time) is
    begin
      p_init;
      p_advance_lo;
      for i in v_lo to v_next - 1 loop
        v_scan := v_scan + 1;
        if v_stat(i) = s_Queued or v_stat(i) = s_Running then
          kill(i, t);
        end if;
      end loop;
    end procedure kill_all;

    impure function is_killed(id : natural; t : time) return boolean is
    begin
      p_check(id);
      if not v_kill(id) then
        return false;
      end if;
      if v_stat(id) = s_Cancelled then
        return true;
      end if;
      return t > v_kill_t(id);
    end function is_killed;

    impure function status(id : natural; t : time) return t_tbf_task_status is
    begin
      p_check(id);
      if (v_stat(id) = s_Done or v_stat(id) = s_Killed) and v_fin_t(id) >= t then
        return s_Running;
      end if;
      return v_stat(id);
    end function status;

    impure function result(id : natural) return integer is
    begin
      p_check(id);
      return v_result(id);
    end function result;

    impure function name(id : natural) return string is
    begin
      p_check(id);
      if v_name(id) = null then
        return "";
      end if;
      return v_name(id).all;
    end function name;

    impure function running return natural is
    begin
      return v_running;
    end function running;

    impure function queued return natural is
    begin
      return v_queued;
    end function queued;

    impure function peak_running return natural is
    begin
      return v_peak;
    end function peak_running;

    impure function total_spawned return natural is
    begin
      return v_total;
    end function total_spawned;

    impure function idle(t : time) return boolean is
    begin
      return v_queued = 0 and v_running = 0 and v_last_fin < t;
    end function idle;

    impure function scan_steps return natural is
    begin
      return v_scan;
    end function scan_steps;

  end protected body t_tbf_pool;

end package body tbf_task_ctrl_pkg;

--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use work.tbf_pkg.all;
use work.tbf_task_ctrl_pkg.all;

package tbf_task_pkg is

  alias t_tbf_job is work.tbf_task_ctrl_pkg.t_tbf_job;
  alias t_tbf_task_status is work.tbf_task_ctrl_pkg.t_tbf_task_status;
  alias s_Unused is work.tbf_task_ctrl_pkg.s_Unused[return t_tbf_task_status];
  alias s_Queued is work.tbf_task_ctrl_pkg.s_Queued[return t_tbf_task_status];
  alias s_Running is work.tbf_task_ctrl_pkg.s_Running[return t_tbf_task_status];
  alias s_Done is work.tbf_task_ctrl_pkg.s_Done[return t_tbf_task_status];
  alias s_Cancelled is work.tbf_task_ctrl_pkg.s_Cancelled[return t_tbf_task_status];
  alias s_Killed is work.tbf_task_ctrl_pkg.s_Killed[return t_tbf_task_status];

  shared variable tbf_pool : t_tbf_pool;

  subtype t_tbf_task is natural;

  -- Test side. An empty name is stored as "task<id>".
  procedure tbf_spawn(
    kind : natural;
    arg  : integer;
    variable h : out t_tbf_task;
    name : string := "";
    arg2 : integer := 0
  );
  impure function tbf_spawn(
    kind : natural;
    arg  : integer := 0;
    name : string := "";
    arg2 : integer := 0
  ) return t_tbf_task;
  procedure tbf_spawn_after(
    delay : time;
    kind  : natural;
    arg   : integer;
    variable h : out t_tbf_task;
    name  : string := "";
    arg2  : integer := 0
  );
  procedure tbf_kill(h : t_tbf_task);
  procedure tbf_kill_all;
  -- On timeout, tbf_fail("tbf_join timeout on task <name>"). No assert.
  procedure tbf_join(signal clk : in std_logic; h : t_tbf_task; timeout : time := 1 ms);
  procedure tbf_join_all(signal clk : in std_logic; timeout : time := 1 ms);
  -- Wait for 0 ns so every process that woke on this edge has suspended,
  -- then clear the task context. Use this after an edge before reading
  -- running / queued counts: workers take their jobs in this delta, and
  -- wake order among those processes is not defined.
  procedure tbf_settle;
  impure function tbf_alive(h : t_tbf_task) return boolean;
  impure function tbf_task_status(h : t_tbf_task) return t_tbf_task_status;
  impure function tbf_task_result(h : t_tbf_task) return integer;
  impure function tbf_task_name(h : t_tbf_task) return string;
  impure function tbf_tasks_running return natural;
  impure function tbf_tasks_queued return natural;
  impure function tbf_tasks_peak return natural;
  impure function tbf_tasks_spawned return natural;
  -- Test/diagnostic counter of take and kill_all scan iterations.
  impure function tbf_task_scan_steps return natural;

  -- Worker side.
  procedure tbf_worker_wait(signal clk : in std_logic; variable job : out t_tbf_job);
  procedure tbf_worker_done(job : t_tbf_job; result : integer := 0);
  procedure tbf_tick(signal clk : in std_logic);
  procedure tbf_ticks(signal clk : in std_logic; job : t_tbf_job; n : positive);
  impure function tbf_alive(job : t_tbf_job) return boolean;
  procedure tbf_task_here(job : t_tbf_job);

  -- Multi-instance pools. Handle 0 is the existing shared variable tbf_pool.
  -- tbf_pool_open allocates 1..c_tbf_pool_max. Existing no-handle calls are
  -- unchanged and use handle 0. The first formal is named `pool` so it does
  -- not collide with the task handle `h`.
  constant c_tbf_pool_max : natural := 8;
  subtype t_tbf_pool_h is natural range 0 to c_tbf_pool_max;
  impure function tbf_pool_open return t_tbf_pool_h;

  procedure tbf_spawn(
    pool : t_tbf_pool_h;
    kind : natural;
    arg  : integer;
    variable h : out t_tbf_task;
    name : string := "";
    arg2 : integer := 0
  );
  procedure tbf_worker_wait(
    pool : t_tbf_pool_h;
    signal clk : in std_logic;
    variable job : out t_tbf_job
  );
  procedure tbf_worker_done(pool : t_tbf_pool_h; job : t_tbf_job; result : integer := 0);
  procedure tbf_join(
    pool : t_tbf_pool_h;
    signal clk : in std_logic;
    h : t_tbf_task;
    timeout : time := 1 ms
  );
  impure function tbf_alive(pool : t_tbf_pool_h; h : t_tbf_task) return boolean;
  impure function tbf_tasks_running(pool : t_tbf_pool_h) return natural;
  impure function tbf_task_result(pool : t_tbf_pool_h; h : t_tbf_task) return integer;

end package tbf_task_pkg;

package body tbf_task_pkg is

  procedure tbf_spawn(
    kind : natural;
    arg  : integer;
    variable h : out t_tbf_task;
    name : string := "";
    arg2 : integer := 0
  ) is
    variable v_id : natural;
  begin
    tbf_pool.spawn(kind, arg, arg2, 0 ns, now, name, v_id);
    h := v_id;
  end procedure tbf_spawn;

  impure function tbf_spawn(
    kind : natural;
    arg  : integer := 0;
    name : string := "";
    arg2 : integer := 0
  ) return t_tbf_task is
    variable v_h : t_tbf_task;
  begin
    tbf_spawn(kind, arg, v_h, name, arg2);
    return v_h;
  end function tbf_spawn;

  procedure tbf_spawn_after(
    delay : time;
    kind  : natural;
    arg   : integer;
    variable h : out t_tbf_task;
    name  : string := "";
    arg2  : integer := 0
  ) is
    variable v_id : natural;
  begin
    tbf_pool.spawn(kind, arg, arg2, delay, now, name, v_id);
    h := v_id;
  end procedure tbf_spawn_after;

  procedure tbf_kill(h : t_tbf_task) is
  begin
    tbf_pool.kill(h, now);
  end procedure tbf_kill;

  procedure tbf_kill_all is
  begin
    tbf_pool.kill_all(now);
  end procedure tbf_kill_all;

  procedure tbf_join(signal clk : in std_logic; h : t_tbf_task; timeout : time := 1 ms) is
    constant c_t0 : time := now;
  begin
    loop
      exit when not tbf_alive(h);
      if now - c_t0 >= timeout then
        tbf_task_none;
        tbf_fail("tbf_join timeout on task " & tbf_task_name(h));
        return;
      end if;
      wait until rising_edge(clk);
      tbf_task_none;
    end loop;
    tbf_task_none;
  end procedure tbf_join;

  procedure tbf_join_all(signal clk : in std_logic; timeout : time := 1 ms) is
    constant c_t0 : time := now;
  begin
    loop
      exit when tbf_pool.idle(now);
      if now - c_t0 >= timeout then
        tbf_task_none;
        tbf_fail("tbf_join_all timeout");
        return;
      end if;
      wait until rising_edge(clk);
      tbf_task_none;
    end loop;
    tbf_task_none;
  end procedure tbf_join_all;

  procedure tbf_settle is
  begin
    wait for 0 ns;
    tbf_task_none;
  end procedure tbf_settle;

  impure function tbf_alive(h : t_tbf_task) return boolean is
    variable v_st : t_tbf_task_status;
  begin
    v_st := tbf_pool.status(h, now);
    return v_st = s_Queued or v_st = s_Running;
  end function tbf_alive;

  impure function tbf_task_status(h : t_tbf_task) return t_tbf_task_status is
  begin
    return tbf_pool.status(h, now);
  end function tbf_task_status;

  impure function tbf_task_result(h : t_tbf_task) return integer is
  begin
    return tbf_pool.result(h);
  end function tbf_task_result;

  impure function tbf_task_name(h : t_tbf_task) return string is
  begin
    return tbf_pool.name(h);
  end function tbf_task_name;

  impure function tbf_tasks_running return natural is
  begin
    return tbf_pool.running;
  end function tbf_tasks_running;

  impure function tbf_tasks_queued return natural is
  begin
    return tbf_pool.queued;
  end function tbf_tasks_queued;

  impure function tbf_tasks_peak return natural is
  begin
    return tbf_pool.peak_running;
  end function tbf_tasks_peak;

  impure function tbf_tasks_spawned return natural is
  begin
    return tbf_pool.total_spawned;
  end function tbf_tasks_spawned;

  impure function tbf_task_scan_steps return natural is
  begin
    return tbf_pool.scan_steps;
  end function tbf_task_scan_steps;

  procedure tbf_worker_wait(signal clk : in std_logic; variable job : out t_tbf_job) is
    variable v_job : t_tbf_job;
  begin
    loop
      wait until rising_edge(clk);
      tbf_pool.take(now, v_job);
      exit when v_job.id /= 0;
    end loop;
    tbf_ctrl.set_task(v_job.id, tbf_pool.name(v_job.id));
    job := v_job;
  end procedure tbf_worker_wait;

  procedure tbf_worker_done(job : t_tbf_job; result : integer := 0) is
  begin
    tbf_pool.finish(job.id, result, now);
    tbf_task_none;
  end procedure tbf_worker_done;

  procedure tbf_tick(signal clk : in std_logic) is
    variable v_id : natural;
  begin
    v_id := tbf_ctrl.cur_task_id;
    wait until rising_edge(clk);
    if v_id = 0 then
      tbf_task_none;
    else
      tbf_ctrl.set_task(v_id, tbf_pool.name(v_id));
    end if;
  end procedure tbf_tick;

  procedure tbf_ticks(signal clk : in std_logic; job : t_tbf_job; n : positive) is
  begin
    for i in 1 to n loop
      exit when not tbf_alive(job);
      tbf_tick(clk);
    end loop;
  end procedure tbf_ticks;

  impure function tbf_alive(job : t_tbf_job) return boolean is
  begin
    return not tbf_pool.is_killed(job.id, now);
  end function tbf_alive;

  procedure tbf_task_here(job : t_tbf_job) is
  begin
    tbf_ctrl.set_task(job.id, tbf_pool.name(job.id));
  end procedure tbf_task_here;


  shared variable tbf_pool_1 : t_tbf_pool;
  shared variable tbf_pool_2 : t_tbf_pool;
  shared variable tbf_pool_3 : t_tbf_pool;
  shared variable tbf_pool_4 : t_tbf_pool;
  shared variable tbf_pool_5 : t_tbf_pool;
  shared variable tbf_pool_6 : t_tbf_pool;
  shared variable tbf_pool_7 : t_tbf_pool;
  shared variable tbf_pool_8 : t_tbf_pool;

  type t_pool_dir is protected
    impure function alloc return natural;
  end protected t_pool_dir;

  type t_pool_dir is protected body
    variable v_n : natural := 0;
    impure function alloc return natural is
    begin
      if v_n >= c_tbf_pool_max then
        tbf_fail("tbf_pool_open: no free handle (c_tbf_pool_max exhausted)");
        return 0;
      end if;
      v_n := v_n + 1;
      return v_n;
    end function alloc;
  end protected body t_pool_dir;

  shared variable g_pool_dir : t_pool_dir;

  impure function tbf_pool_open return t_tbf_pool_h is
  begin
    return g_pool_dir.alloc;
  end function tbf_pool_open;

  procedure p_spawn(
    variable q : inout t_tbf_pool;
    kind : natural;
    arg  : integer;
    variable h : out t_tbf_task;
    name : string;
    arg2 : integer
  ) is
    variable v_id : natural;
  begin
    q.spawn(kind, arg, arg2, 0 ns, now, name, v_id);
    h := v_id;
  end procedure p_spawn;

  procedure tbf_spawn(
    pool : t_tbf_pool_h;
    kind : natural;
    arg  : integer;
    variable h : out t_tbf_task;
    name : string := "";
    arg2 : integer := 0
  ) is
  begin
    case pool is
      when 0 => p_spawn(tbf_pool,   kind, arg, h, name, arg2);
      when 1 => p_spawn(tbf_pool_1, kind, arg, h, name, arg2);
      when 2 => p_spawn(tbf_pool_2, kind, arg, h, name, arg2);
      when 3 => p_spawn(tbf_pool_3, kind, arg, h, name, arg2);
      when 4 => p_spawn(tbf_pool_4, kind, arg, h, name, arg2);
      when 5 => p_spawn(tbf_pool_5, kind, arg, h, name, arg2);
      when 6 => p_spawn(tbf_pool_6, kind, arg, h, name, arg2);
      when 7 => p_spawn(tbf_pool_7, kind, arg, h, name, arg2);
      when 8 => p_spawn(tbf_pool_8, kind, arg, h, name, arg2);
    end case;
  end procedure tbf_spawn;

  procedure p_worker_wait(
    variable q : inout t_tbf_pool;
    signal clk : in std_logic;
    variable job : out t_tbf_job
  ) is
    variable v_job : t_tbf_job;
  begin
    loop
      wait until rising_edge(clk);
      q.take(now, v_job);
      exit when v_job.id /= 0;
    end loop;
    tbf_ctrl.set_task(v_job.id, q.name(v_job.id));
    job := v_job;
  end procedure p_worker_wait;

  procedure tbf_worker_wait(
    pool : t_tbf_pool_h;
    signal clk : in std_logic;
    variable job : out t_tbf_job
  ) is
  begin
    case pool is
      when 0 => p_worker_wait(tbf_pool,   clk, job);
      when 1 => p_worker_wait(tbf_pool_1, clk, job);
      when 2 => p_worker_wait(tbf_pool_2, clk, job);
      when 3 => p_worker_wait(tbf_pool_3, clk, job);
      when 4 => p_worker_wait(tbf_pool_4, clk, job);
      when 5 => p_worker_wait(tbf_pool_5, clk, job);
      when 6 => p_worker_wait(tbf_pool_6, clk, job);
      when 7 => p_worker_wait(tbf_pool_7, clk, job);
      when 8 => p_worker_wait(tbf_pool_8, clk, job);
    end case;
  end procedure tbf_worker_wait;

  procedure p_worker_done(variable q : inout t_tbf_pool; job : t_tbf_job; result : integer) is
  begin
    q.finish(job.id, result, now);
    tbf_task_none;
  end procedure p_worker_done;

  procedure tbf_worker_done(pool : t_tbf_pool_h; job : t_tbf_job; result : integer := 0) is
  begin
    case pool is
      when 0 => p_worker_done(tbf_pool,   job, result);
      when 1 => p_worker_done(tbf_pool_1, job, result);
      when 2 => p_worker_done(tbf_pool_2, job, result);
      when 3 => p_worker_done(tbf_pool_3, job, result);
      when 4 => p_worker_done(tbf_pool_4, job, result);
      when 5 => p_worker_done(tbf_pool_5, job, result);
      when 6 => p_worker_done(tbf_pool_6, job, result);
      when 7 => p_worker_done(tbf_pool_7, job, result);
      when 8 => p_worker_done(tbf_pool_8, job, result);
    end case;
  end procedure tbf_worker_done;

  impure function tbf_alive(pool : t_tbf_pool_h; h : t_tbf_task) return boolean is
    variable v_st : t_tbf_task_status;
  begin
    case pool is
      when 0 => v_st := tbf_pool.status(h, now);
      when 1 => v_st := tbf_pool_1.status(h, now);
      when 2 => v_st := tbf_pool_2.status(h, now);
      when 3 => v_st := tbf_pool_3.status(h, now);
      when 4 => v_st := tbf_pool_4.status(h, now);
      when 5 => v_st := tbf_pool_5.status(h, now);
      when 6 => v_st := tbf_pool_6.status(h, now);
      when 7 => v_st := tbf_pool_7.status(h, now);
      when 8 => v_st := tbf_pool_8.status(h, now);
    end case;
    return v_st = s_Queued or v_st = s_Running;
  end function tbf_alive;

  procedure p_join(
    variable q : inout t_tbf_pool;
    pool : t_tbf_pool_h;
    signal clk : in std_logic;
    h : t_tbf_task;
    timeout : time
  ) is
    constant c_t0 : time := now;
  begin
    loop
      exit when not tbf_alive(pool, h);
      if now - c_t0 >= timeout then
        tbf_task_none;
        tbf_fail("tbf_join timeout on task " & q.name(h));
        return;
      end if;
      wait until rising_edge(clk);
      tbf_task_none;
    end loop;
    tbf_task_none;
  end procedure p_join;

  procedure tbf_join(
    pool : t_tbf_pool_h;
    signal clk : in std_logic;
    h : t_tbf_task;
    timeout : time := 1 ms
  ) is
  begin
    case pool is
      when 0 => p_join(tbf_pool,   pool, clk, h, timeout);
      when 1 => p_join(tbf_pool_1, pool, clk, h, timeout);
      when 2 => p_join(tbf_pool_2, pool, clk, h, timeout);
      when 3 => p_join(tbf_pool_3, pool, clk, h, timeout);
      when 4 => p_join(tbf_pool_4, pool, clk, h, timeout);
      when 5 => p_join(tbf_pool_5, pool, clk, h, timeout);
      when 6 => p_join(tbf_pool_6, pool, clk, h, timeout);
      when 7 => p_join(tbf_pool_7, pool, clk, h, timeout);
      when 8 => p_join(tbf_pool_8, pool, clk, h, timeout);
    end case;
  end procedure tbf_join;

  impure function tbf_tasks_running(pool : t_tbf_pool_h) return natural is
  begin
    case pool is
      when 0 => return tbf_pool.running;
      when 1 => return tbf_pool_1.running;
      when 2 => return tbf_pool_2.running;
      when 3 => return tbf_pool_3.running;
      when 4 => return tbf_pool_4.running;
      when 5 => return tbf_pool_5.running;
      when 6 => return tbf_pool_6.running;
      when 7 => return tbf_pool_7.running;
      when 8 => return tbf_pool_8.running;
    end case;
  end function tbf_tasks_running;

  impure function tbf_task_result(pool : t_tbf_pool_h; h : t_tbf_task) return integer is
  begin
    case pool is
      when 0 => return tbf_pool.result(h);
      when 1 => return tbf_pool_1.result(h);
      when 2 => return tbf_pool_2.result(h);
      when 3 => return tbf_pool_3.result(h);
      when 4 => return tbf_pool_4.result(h);
      when 5 => return tbf_pool_5.result(h);
      when 6 => return tbf_pool_6.result(h);
      when 7 => return tbf_pool_7.result(h);
      when 8 => return tbf_pool_8.result(h);
    end case;
  end function tbf_task_result;

end package body tbf_task_pkg;
