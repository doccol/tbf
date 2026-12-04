# tbf tasks

Dynamic tasks on a fixed pool of worker processes, plus one shared Wishbone owner.
Implemented in `src/tbf_task_pkg.vhd` (`tbf_task_ctrl_pkg` + `tbf_task_pkg`) and
`src/tbf_wbq_pkg.vhd` (`tbf_wbq_ctrl_pkg` + `tbf_wbq_pkg`). Both compile into library `tbf`.

A task is a row in a growable handle table and a `t_tbf_job` (`id`, `kind`, `arg`, `arg2`).
The user writes one `generate` of worker processes. `tbf_spawn` only enqueues. An idle worker
takes the lowest eligible id on a rising edge. More spawns than workers wait in the queue.

There is no preemption. A task holds its worker until it returns through `tbf_worker_done`.
A kill is cooperative: the body must call `tbf_tick`, `tbf_ticks`, or `tbf_alive` and stop.

Two processes must not drive one signal. A task must not write a DUT pin that the testbench
or another task also writes. Share a bus through `tbf_wbq_pkg`, or give each worker its own signals.

The protected type lives in `tbf_task_ctrl_pkg` / `tbf_wbq_ctrl_pkg`. The shared variable
(`tbf_pool`, `tbf_wbq`) lives in the next package. NVC rejects a shared variable of a protected
type in the same package as the type. Pass time explicitly. NVC rejects `now` as a default.

Handles start at 1. An empty spawn name is stored as `task<id>`. An invalid handle is
`severity failure`. `tbf_worker_done` on a task that is not running is `severity failure`.
Handles are not recycled, because `tbf_alive` and `tbf_task_result` stay valid after
finish. `take` returns immediately when the queue is empty, and both `take` and
`kill_all` scan only from the lowest id that is still queued or running, so the cost
follows that live window rather than the number of tasks ever spawned.

## Visibility

Process wake order on one edge differs between GHDL, NVC and fork NVC. Every cross-process
hand-off uses a strictly-later time. `now` at the call is the time `T` below.

```
time --->
spawn at T          edge at T (not eligible)     first edge with now > T
   |                        |                              |
   v                        v                              v
 queued ---------------- queued -------------------- taken, status Running

kill running at T    same edge: tbf_alive(job) still true
   |                        |
   v                        v
 flag stored          next edge now > T: tbf_alive(job) false

finish at T          result stored now          join / tbf_alive(h) see Done
   |                        |                              |
   v                        v                              v
 s_Done stored        status() still reads Running   first time now > T

wb submit at T       owner take only if submit_time < now
complete at Tc       waiter sees is_done only when now > Tc
order among eligible: lowest (submit_time, submitter task id, per-submitter sequence)
```

**R1.** A task spawned at `T` is eligible only on a rising edge with `now > T`, and
`now >= T + delay` for `tbf_spawn_after`. It starts on the first such edge, whoever wakes first.

**R2.** `tbf_kill` on a running task at `T` is seen by the worker (`tbf_alive(job)` false) only
when `now > T`. `tbf_kill` on a queued task is immediate: status `s_Cancelled`, and it never starts.
A kill in the same delta as that task's start edge races with `take`. If kill wins the task is
cancelled and never runs. If take wins it is a running kill, visible only on a later edge.
Call `tbf_settle` after the start edge before killing when the task must already be running.

**R3.** A task that finishes at `T` still looks alive (`tbf_task_status` reads `s_Running`,
`tbf_alive(h)` is true, `tbf_join` / `tbf_join_all` keep waiting) until `now > T`.
The integer result is stored at `T`, immediately. `tbf_alive(job)` is the kill check, not this
handle check: it stays true until a kill is visible (or the task was cancelled).

**R4.** A Wishbone transaction submitted at `T` is taken by `tbf_wb_serve` only when `now > T`.
Among eligible rows the owner takes the lowest `(submit_time, submitter id, per-submitter sequence)`.
A completion at `Tc` is visible to `is_done`, `tbf_wbq_wait` and `tbf_wbq_idle` only when `now > Tc`.
The read data and ok flag are stored at `Tc`. A blocking call therefore costs the ack cycles plus
about two edges (one before the owner may take it, one before the waiter may see completion).
Posted calls do not wait, so the owner pipelines them back to back.

**R5.** Only one process runs at a time. The task context (`tbf_ctrl.set_task`) is set on resume
by the worker, and cleared by main-side waits, so a check in the same activation names that task.

Set on resume:

- `tbf_worker_wait` sets `(id, name)` of the job just taken
- `tbf_tick` / `tbf_ticks` restore the id that was current on entry (another worker may have
  overwritten the shared context while this one was suspended)
- `tbf_task_here(job)` sets that job again after a raw `wait`
- `tbf_wbq_wait` and `tbf_wbq_idle` restore the caller's id and name after every wake, including
  the wake that observes completion, so `check_eq` inside `tbf_wbq_expect` names the caller
- an ack timeout in `tbf_wb_serve` sets the submitter, calls `tbf_fail`, then clears the context

Cleared (id 0, empty name) by:

- `tbf_join`, `tbf_join_all` (before a timeout fail, after each edge, and on success)
- `tbf_settle` (after `wait for 0 ns`)
- `tbf_worker_done`
- `tbf_task_none`
- `tbf_init` and `tbf_test` (they reset the context in the controller)

`tbf_current_task` reads the name. `tbf_task_none` and `tbf_current_task` live in `tbf_pkg`.

A non-empty name with a non-zero id is copied into the failure record at the fail, so a later
clear cannot rename it. The `TBF FAIL` line inserts `task=<name> ` immediately before `seed=`
only when that name is non-empty. Otherwise the line is unchanged. Every failure object in
`tbf_summary.json` has a `"task"` string, empty when no task was current.

```
** Error: ... TBF FAIL tb_tbf_wb_tasks.concurrent_cfg_and_poll @ <ns> ns  task=cfg seed=1 test_seed=...  PERIOD: expected ...
```

A raw `wait until rising_edge` drops the context. Call `tbf_task_here(job)` before the next check.
`tb_tbf_tasks` kind 5 does that and checks `tbf_current_task`.

## API: tbf_task_pkg

`t_tbf_task` is a `natural` handle. Status values: `s_Unused`, `s_Queued`, `s_Running`, `s_Done`,
`s_Cancelled`, `s_Killed`. `shared variable tbf_pool` is the pool. Prefer the procedures below.

| Call | Behaviour |
|---|---|
| `tbf_spawn(kind, arg, h, name => "", arg2 => 0)` | Enqueue. `h` is the new id. Empty `name` becomes `task<id>`. Ready at `now` (R1). |
| `tbf_spawn(kind, arg => 0, name => "", arg2 => 0) return t_tbf_task` | Same, returns the handle. |
| `tbf_spawn_after(delay, kind, arg, h, name => "", arg2 => 0)` | Eligible when `now > spawn` and `now >= spawn + delay`. |
| `tbf_kill(h)` | Queued: `s_Cancelled` now. Running: flag stored, worker sees it when `now > T` (R2). Done, killed, cancelled, unused: no change. |
| `tbf_kill_all` | `tbf_kill` on every queued or running task. |
| `tbf_join(clk, h, timeout => 1 ms)` | Wait rising edges until `tbf_alive(h)` is false (R3). On timeout: `tbf_fail("tbf_join timeout on task <name>")`, no assert. Clears context. |
| `tbf_join_all(clk, timeout => 1 ms)` | Until the pool is idle: nothing queued, nothing running, and the last finish time is strictly before `now`. Timeout message `tbf_join_all timeout`. Clears context. |
| `tbf_settle` | `wait for 0 ns`, then clear context. Use after an edge before reading running or queued counts. Workers take jobs in that delta, and their wake order is not defined. |
| `tbf_alive(h)` | True while status reads `s_Queued` or `s_Running`, including the R3 lag after finish. |
| `tbf_task_status(h)` | Status at `now`, with the R3 lag. |
| `tbf_task_result(h)` | Integer stored by `tbf_worker_done`. Visible immediately, including while status still reads running. |
| `tbf_task_name(h)` | Stored name. |
| `tbf_tasks_running` / `tbf_tasks_queued` | Counts. Running increments when a worker takes the job, in that worker's activation. |
| `tbf_tasks_peak` | High-water mark of running. |
| `tbf_tasks_spawned` | Total spawns since elaboration. The table grows by doubling from 8. |

Worker side, inside the `generate` process:

| Call | Behaviour |
|---|---|
| `tbf_worker_wait(clk, job)` | Rising edges until `take` returns a non-zero id (lowest eligible). Sets the task context. |
| `tbf_worker_done(job, result => 0)` | Stores `result`, status `s_Done` or `s_Killed` if a kill was flagged, then clears context. Joiners still wait until `now` is past this time (R3). |
| `tbf_tick(clk)` | One rising edge, then restore the task context that was active on entry. |
| `tbf_ticks(clk, job, n)` | Up to `n` ticks. Stops before a tick when `tbf_alive(job)` is false. |
| `tbf_alive(job)` | False when the task was cancelled, or a running kill is visible (`now > kill time`). |
| `tbf_task_here(job)` | Set the failure context back to `job` after a raw wait. |

```vhdl
g_Workers : for i in 0 to c_Workers - 1 generate
  -- Purpose: One pool worker. Pull a job, run it, report the result.
  p_Worker : process
    variable v_Job : t_tbf_job;
    variable v_N   : integer;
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
        when others =>
          tbf_fail("unknown job kind");
      end case;
      tbf_worker_done(v_Job, v_N);
    end loop;
  end process p_Worker;
end generate g_Workers;
```

## API: tbf_wbq_pkg

Tasks and the main process only enqueue. One process owns the bus and is the only driver of `m2s`.
Submitter identity is `tbf_ctrl.cur_task_id` / `cur_task` at the post, so call these while the
worker context is set (it is, after `tbf_worker_wait` / `tbf_tick` / a restoring wait). The main
process has id 0 unless it called `tbf_task_here`. This package does not use the task pool.

Ack `timeout` is a cycle count (default 64), sampled like `tbf_wb_write`: one rising edge per try.
The `time` timeout on `tbf_wbq_wait` / `tbf_wbq_idle` defaults to 1 ms and is separate.

| Call | Behaviour |
|---|---|
| `tbf_wb_serve(clk, m2s, s2m)` | Never returns. Drives `m2s` from idle. Takes the next eligible transaction (R4) or waits one rising edge. On ack, completes with `rdata`. On ack timeout: `tbf_fail("wb ack timeout at addr 0x........")` attributed to the submitter, then context cleared, then complete with `ok` false and `rdata` all `X`. |
| `tbf_wbq_post_write(addr, data, txn, timeout => 64, sel => "1111")` | Enqueue a write. `data` is `std_logic_vector(31 downto 0)` or `natural` (zero-extended). `sel` is the four byte enables. Does not wait. |
| `tbf_wbq_post_read(addr, txn, timeout => 64, sel => "1111")` | Enqueue a read. |
| `tbf_wbq_post_write_burst(addr, data, txn, sel => "1111", timeout => 64)` | Enqueue a write burst. `data` is `t_tbf_wb_data` (beat 0 first). One `sel` covers every beat. Does not wait. |
| `tbf_wbq_post_read_burst(addr, n, txn, sel => "1111", timeout => 64)` | Enqueue a read of `n` words at `addr`, `addr+4`, ... |
| `tbf_wbq_wait(clk, txn, timeout => 1 ms)` | Rising edges until the completion is visible (R4). Restores caller context. Timeout: `tbf_fail("tbf_wbq_wait timeout")`. |
| `tbf_wbq_data(txn)` | Stored `rdata` of beat 0. Defined as soon as the owner completes, before a waiter on another process can see `is_done`. |
| `tbf_wbq_write(clk, addr, data, timeout => 64, sel => "1111")` | Post plus `tbf_wbq_wait` with a 1 ms wall timeout. |
| `tbf_wbq_read(clk, addr, data, timeout => 64, sel => "1111")` | Post plus wait. `data` is `X` until the wait returns, then the stored `rdata`. |
| `tbf_wbq_write_burst(clk, addr, data, sel => "1111", timeout => 64)` | Post a write burst plus wait. `data` is `t_tbf_wb_data` or `integer_vector` (each integer stored as 32-bit signed, left end is beat 0). |
| `tbf_wbq_read_burst(clk, addr, data, sel => "1111", timeout => 64)` | Post a read of `data'length` words plus wait, then `copy_rdata` into `data`. |
| `tbf_wbq_expect(clk, addr, expected, mask => x"FFFFFFFF", what => "")` | Read, then `check_eq` on `data and mask` versus `expected and mask`. `expected` is `std_logic_vector` or `natural`. Empty `what` becomes `wb[0x<8 hex digits>]`. The check runs in the caller's activation after the restoring wait (R5). |
| `tbf_wbq_idle(clk, timeout => 1 ms)` | Until pending is 0 and the last completion is strictly before `now`. Restores context. Timeout: `tbf_fail("tbf_wbq_idle timeout")`. |
| `tbf_wbq_pending` | Submitted and not yet completed (includes a transaction the owner has taken but not completed). |
| `tbf_wbq_served` | Completions so far, including ack timeouts. |

`sel` is `std_logic_vector(3 downto 0)`, `sel(0)` the least significant byte. The default `"1111"` keeps older calls valid. The same nibble is stored on the queue row and driven on every beat of that item.

A burst is one queue item. `tbf_wb_serve` takes it under R4 (eligible only when `now` is past the submit time; lowest `(submit_time, submitter id, per-submitter sequence)` wins) and runs `tbf_wb_burst` with `keep_task => false` and `pipelined` left at its default, `false`. Each beat (`stb`, `we`, `sel`, `wdata`) is held until that beat's ack, then the next address starts. Length 1 is the same classic single. The queue API has no `pipelined` argument. A B4 slave that must accept a new beat every clock is driven with `tbf_wb_pkg` and `pipelined => true`, not through the owner.

The whole burst completes once. Read words are stored at that time; `is_done`, `tbf_wbq_wait` and `tbf_wbq_idle` see the completion only when `now` is later (R4). An ack timeout (one stall budget for the access, default 64 edges with no ack) sets the submitter, calls `tbf_fail`, clears the context (R5), and completes with `ok` false. Posted bursts do not wait in the caller, so the owner can start the next item as soon as this one has finished.

```vhdl
-- Purpose: The single Wishbone owner. Tasks only enqueue.
p_WB : process
begin
  tbf_wb_serve(w_Clk, wb_m2s, wb_s2m);
end process p_WB;

-- inside a worker, after tbf_worker_wait:
v_Words := (x"00000001", x"00000002", x"00000003", x"00000004");
tbf_wbq_write_burst(w_Clk, 16#10#, v_Words, sel => "0011");

-- direct master, classic by default; pipelined for a B4 slave:
tbf_wb_write_burst(w_Clk, w_M2s, w_S2m, 16#00#, v_Words);
tbf_wb_write_burst(w_Clk, w_M2s, w_S2m, 16#00#, v_Words, pipelined => true);
```

`tbf_wb_burst` is the engine both paths use. Addresses are `addr`, `addr+4`, ... `tbf_wb_write` and `tbf_wb_read` always call it with a length of one and classic timing, including when `sel` is not `"1111"`.

```vhdl
tbf_wb_burst(
  clk, m2s, s2m, we, addr, wdata, sel, timeout, keep_task, rdata, ok,
  pipelined => false);
```

## Limits

- No preemption. A task that never ticks and never returns holds a worker forever. Size the pool for the number of tasks that must overlap, and make long tasks poll `tbf_alive`.
- One driver per pin. The Wishbone queue is the sharing mechanism for that bus. A second `tbf_wb_serve` or a direct `tbf_wb_write` on the same `m2s` is a second driver.
- Kill at the start edge races (R2). Settle first when the task must be running.
- Several processes that spawn in the same delta get simulator-dependent ids. The protected pool serialises the calls, but which process enters first follows wake order. Spawn from one process when later code depends on id order (posted-write priority uses submitter id).
- `tbf_join` on a handle that was cancelled returns as soon as status is no longer queued or running, which is immediate for a queued kill.
- Counts `tbf_tasks_running` and `tbf_tasks_queued` observed on the spawn edge, before `tbf_settle`, depend on whether a worker has already taken the job.

## Run

On `main`. Not part of `sim/run.py` or CI. Output is `build/tbf/<sim>/<tb>/`.

```bash
./run.sh ghdl tb_tbf_tasks
./run.sh ghdl tb_tbf_tasks g_FAIL=1
./run.sh ghdl tb_tbf_wb_tasks
./run.sh ghdl tb_tbf_wb_tasks g_FAULT=1
```

`tb_tbf_tasks` is three workers, a 10 ns clock, and a 500 us watchdog. `g_FAIL=1` stops on
`TBF FAIL tb_tbf_tasks.worker_failure` with `task=` set from the worker.
`tb_tbf_wb_tasks` is four workers, one `tbf_wb_serve`, `timer_ctrl`, a 10 ns clock, and a 2 ms
watchdog. `g_FAULT=1` makes cfg expect the wrong PERIOD:
`TBF FAIL tb_tbf_wb_tasks.concurrent_cfg_and_poll` with `task=cfg`.
Simulators: `ghdl`, `nvc`, `fork`. `GHDL`, `NVC` and `FORK_NVC` override the binaries.
`TASKSIG` and `WBSIG` lines are printed from the main process after settle or join.

## Example

Key lines of `examples/tb_tbf_wb_tasks.vhd`. cfg and poll overlap on the queue. post_a is spawned
first, so its id is lower. Both post at the same start edge, and R4 runs every post_a write
before any post_b write. PERIOD ends at 8.

```vhdl
p_WB : process
begin
  tbf_wb_serve(w_Clk, wb_m2s, wb_s2m);
end process p_WB;

-- inside p_Worker, after tbf_worker_wait(w_Clk, v_Job):
when 1 =>
  tbf_wbq_write(w_Clk, 16#08#, 8);
  tbf_wbq_write(w_Clk, 16#20#, 1);
  tbf_wbq_expect(w_Clk, 16#08#, 8, what => "PERIOD");
when 5 =>
  for n in 1 to 4 loop
    tbf_wbq_post_write(16#08#, n, v_Txn);
  end loop;

-- p_Main:
tbf_test("concurrent_cfg_and_poll");
tbf_spawn(1, 0, h_cfg, "cfg");
tbf_spawn(2, 0, h_poll, "poll");
tbf_join(w_Clk, h_cfg);
tbf_join(w_Clk, h_poll);

tbf_test("posted_writes");
tbf_spawn(5, 0, h_a, "post_a");
tbf_spawn(6, 0, h_b, "post_b");
tbf_join(w_Clk, h_a);
tbf_join(w_Clk, h_b);
tbf_wbq_idle(w_Clk);
tbf_wbq_read(w_Clk, 16#08#, v_Data);
check_eq(to_integer(unsigned(v_Data)), 8, "posted PERIOD");
```

## vs cocotb start_soon / kill

`cocotb.start_soon` starts a Python coroutine now, on the simulator's callback heap, and
`task.kill()` stops it at the next `await` without a user-written poll. Triggers (`RisingEdge`,
`Timer`, `Edge`) can name any signal. The cost is the VHPI/FLI bridge and a Python switch per await.

tbf uses ordinary VHDL processes and a protected queue, so the same source runs on GHDL, NVC and
Questa with no bridge. Spawn, kill, join and bus completion are defined by R1..R5, so the same
edge does not depend on which simulator resumes first. That is stricter than cocotb, and also
weaker: kill is cooperative, the worker count is fixed in the architecture, a task cannot be
created as a new process, and a raw `wait` does not by itself keep the failure name. Use
`tbf_tick` or call `tbf_task_here` again. Optional OSVVM and VUnit adapters are described in
[ADAPTERS.md](ADAPTERS.md). UVVM is not wrapped.

## Stress test

`examples/tb_tbf_tasks_stress.vhd` spawns 5000 short tasks on 4 workers (the handle table starts at 8 rows and doubles), joins them all and checks every result and name. `run.sh ghdl tb_tbf_tasks_stress g_FAIL=1` expects a wrong result for the last handle and stops on `TBF FAIL tb_tbf_tasks_stress.verify`.
