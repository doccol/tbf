--------------------------------------------------------------------------------
-- tbf_axis_pkg.vhd
-- AXI-Stream source and sink BFMs plus an in-order frame scoreboard.
-- Data width is the port width of tdata (no data-width generic). One frame is
-- an integer_vector, one integer per beat, driven with to_signed / sampled
-- with to_integer(signed). Throttle is a percent of pre-beat stalls:
-- 0 always presents tvalid (source) or tready (sink); 1..99 calls
-- tbf_rand.chance so a run is seeded and reproducible. 100 would stall
-- forever, so callers should stay in 0..99.
-- Waits go through p_edge, which puts cur_task back the way tbf_wb_pkg does.
-- The scoreboard registers with tbf_ctrl so tbf_finish reports
-- scoreboard_drain while frames are still queued, unless check_empty or
-- no_drain_at_finish has run.
-- Analyse after tbf_pkg and tbf_rand_pkg, library tbf.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

use work.tbf_ctrl_pkg.all;
use work.tbf_pkg.all;
use work.tbf_rand_pkg.all;

package tbf_axis_pkg is

  procedure tbf_axis_send (
    signal clk          : in  std_logic;
    signal tvalid       : out std_logic;
    signal tready       : in  std_logic;
    signal tdata        : out std_logic_vector;
    signal tlast        : out std_logic;
    data                : integer_vector;
    variable rng        : inout t_tbf_rand;
    throttle_pct        : natural := 0
  );

  procedure tbf_axis_send (
    signal clk          : in  std_logic;
    signal tvalid       : out std_logic;
    signal tready       : in  std_logic;
    signal tdata        : out std_logic_vector;
    signal tlast        : out std_logic;
    signal tkeep        : out std_logic_vector;
    data                : integer_vector;
    variable rng        : inout t_tbf_rand;
    throttle_pct        : natural := 0
  );

  procedure tbf_axis_recv (
    signal clk          : in  std_logic;
    signal tvalid       : in  std_logic;
    signal tready       : out std_logic;
    signal tdata        : in  std_logic_vector;
    signal tlast        : in  std_logic;
    variable beats      : out integer_vector;
    variable nbeats     : out natural;
    variable rng        : inout t_tbf_rand;
    throttle_pct        : natural := 0;
    timeout_cycles      : natural := 100000
  );

  procedure tbf_axis_recv (
    signal clk          : in  std_logic;
    signal tvalid       : in  std_logic;
    signal tready       : out std_logic;
    signal tdata        : in  std_logic_vector;
    signal tlast        : in  std_logic;
    signal tkeep        : in  std_logic_vector;
    variable beats      : out integer_vector;
    variable nbeats     : out natural;
    variable rng        : inout t_tbf_rand;
    throttle_pct        : natural := 0;
    timeout_cycles      : natural := 100000
  );

  type t_tbf_axis_sb is protected
    procedure init (name : string);
    procedure push (frame : integer_vector);
    procedure compare (frame : integer_vector; what : string := "");
    procedure check_empty (what : string := "");
    procedure no_drain_at_finish;
    impure function pending return natural;
  end protected t_tbf_axis_sb;

end package tbf_axis_pkg;

package body tbf_axis_pkg is

  -- Suspend on one rising edge and put the task context back.
  procedure p_edge (signal clk : in std_logic) is
    variable id    : natural;
    variable saved : line;
  begin
    id := tbf_ctrl.cur_task_id;
    saved := new string'(tbf_ctrl.cur_task);
    wait until rising_edge(clk);
    if saved = null then
      tbf_ctrl.set_task(id, "");
    else
      tbf_ctrl.set_task(id, saved.all);
      deallocate(saved);
    end if;
  end procedure p_edge;

  procedure p_stall (
    signal clk     : in  std_logic;
    signal block_s : out std_logic;
    variable rng   : inout t_tbf_rand;
    throttle_pct   : natural
  ) is
  begin
    if throttle_pct > 99 then
      -- 100 percent would never drive the beat; fail instead of hanging.
      tbf_fail("axis source throttle_pct " & integer'image(throttle_pct) & " is above 99");
      return;
    end if;
    while throttle_pct > 0 and rng.chance(throttle_pct) loop
      block_s <= '0';
      p_edge(clk);
    end loop;
  end procedure p_stall;

  procedure tbf_axis_send (
    signal clk          : in  std_logic;
    signal tvalid       : out std_logic;
    signal tready       : in  std_logic;
    signal tdata        : out std_logic_vector;
    signal tlast        : out std_logic;
    data                : integer_vector;
    variable rng        : inout t_tbf_rand;
    throttle_pct        : natural := 0
  ) is
    variable v_v : integer;
  begin
    tvalid <= '0';
    tlast  <= '0';
    for i in tdata'range loop
      tdata(i) <= '0';
    end loop;
    p_edge(clk);
    if data'length = 0 then
      return;
    end if;
    for i in 0 to data'length - 1 loop
      p_stall(clk, tvalid, rng, throttle_pct);
      v_v := data(data'low + i);
      tdata <= std_logic_vector(to_signed(v_v, tdata'length));
      if i = data'length - 1 then
        tlast <= '1';
      else
        tlast <= '0';
      end if;
      tvalid <= '1';
      loop
        p_edge(clk);
        exit when tready = '1';
      end loop;
    end loop;
    tvalid <= '0';
    tlast  <= '0';
  end procedure tbf_axis_send;

  procedure tbf_axis_send (
    signal clk          : in  std_logic;
    signal tvalid       : out std_logic;
    signal tready       : in  std_logic;
    signal tdata        : out std_logic_vector;
    signal tlast        : out std_logic;
    signal tkeep        : out std_logic_vector;
    data                : integer_vector;
    variable rng        : inout t_tbf_rand;
    throttle_pct        : natural := 0
  ) is
    variable v_v : integer;
  begin
    tvalid <= '0';
    tlast  <= '0';
    for i in tdata'range loop
      tdata(i) <= '0';
    end loop;
    for i in tkeep'range loop
      tkeep(i) <= '0';
    end loop;
    p_edge(clk);
    if data'length = 0 then
      return;
    end if;
    for i in 0 to data'length - 1 loop
      p_stall(clk, tvalid, rng, throttle_pct);
      v_v := data(data'low + i);
      tdata <= std_logic_vector(to_signed(v_v, tdata'length));
      for b in tkeep'range loop
        tkeep(b) <= '1';
      end loop;
      if i = data'length - 1 then
        tlast <= '1';
      else
        tlast <= '0';
      end if;
      tvalid <= '1';
      loop
        p_edge(clk);
        exit when tready = '1';
      end loop;
    end loop;
    tvalid <= '0';
    tlast  <= '0';
    for i in tkeep'range loop
      tkeep(i) <= '0';
    end loop;
  end procedure tbf_axis_send;

  procedure p_recv (
    signal clk      : in  std_logic;
    signal tvalid   : in  std_logic;
    signal tready   : out std_logic;
    signal tdata    : in  std_logic_vector;
    signal tlast    : in  std_logic;
    variable beats  : out integer_vector;
    variable nbeats : out natural;
    variable rng    : inout t_tbf_rand;
    throttle_pct    : natural;
    timeout_cycles  : natural
  ) is
    variable v_n   : natural := 0;
    variable v_cyc : natural := 0;
    variable v_rdy : std_logic := '0';
  begin
    nbeats := 0;
    for i in beats'range loop
      beats(i) := 0;
    end loop;
    v_rdy := '0';
    tready <= v_rdy;
    p_edge(clk);
    if beats'length = 0 then
      tbf_fail("axis sink capture buffer is empty");
      return;
    end if;
    if throttle_pct > 99 then
      tbf_fail("axis sink throttle_pct " & integer'image(throttle_pct) & " is above 99");
      return;
    end if;
    loop
      while throttle_pct > 0 and rng.chance(throttle_pct) loop
        v_rdy := '0';
        tready <= v_rdy;
        p_edge(clk);
        v_cyc := v_cyc + 1;
      end loop;
      v_rdy := '1';
      tready <= v_rdy;
      p_edge(clk);
      v_cyc := v_cyc + 1;
      if tvalid = '1' and v_rdy = '1' then
        if v_n >= beats'length then
          v_rdy := '0';
          tready <= v_rdy;
          tbf_fail("axis sink frame longer than capture buffer "
            & tbf_str(beats'length));
          return;
        end if;
        beats(beats'low + v_n) := to_integer(signed(tdata));
        v_n := v_n + 1;
        nbeats := v_n;
        if tlast = '1' then
          v_rdy := '0';
          tready <= v_rdy;
          return;
        end if;
      end if;
      if v_cyc >= timeout_cycles then
        v_rdy := '0';
        tready <= v_rdy;
        tbf_fail("axis sink timeout after " & tbf_str(v_cyc) & " cycles");
        return;
      end if;
    end loop;
  end procedure p_recv;

  procedure tbf_axis_recv (
    signal clk          : in  std_logic;
    signal tvalid       : in  std_logic;
    signal tready       : out std_logic;
    signal tdata        : in  std_logic_vector;
    signal tlast        : in  std_logic;
    variable beats      : out integer_vector;
    variable nbeats     : out natural;
    variable rng        : inout t_tbf_rand;
    throttle_pct        : natural := 0;
    timeout_cycles      : natural := 100000
  ) is
  begin
    p_recv(clk, tvalid, tready, tdata, tlast, beats, nbeats, rng,
           throttle_pct, timeout_cycles);
  end procedure tbf_axis_recv;

  procedure tbf_axis_recv (
    signal clk          : in  std_logic;
    signal tvalid       : in  std_logic;
    signal tready       : out std_logic;
    signal tdata        : in  std_logic_vector;
    signal tlast        : in  std_logic;
    signal tkeep        : in  std_logic_vector;
    variable beats      : out integer_vector;
    variable nbeats     : out natural;
    variable rng        : inout t_tbf_rand;
    throttle_pct        : natural := 0;
    timeout_cycles      : natural := 100000
  ) is
    variable v_unused : std_logic_vector(tkeep'length - 1 downto 0);
  begin
    v_unused := tkeep;
    p_recv(clk, tvalid, tready, tdata, tlast, beats, nbeats, rng,
           throttle_pct, timeout_cycles);
  end procedure tbf_axis_recv;

  type t_tbf_axis_sb is protected body

    type t_str is access string;
    type t_beat;
    type t_beat_ptr is access t_beat;
    type t_beat is record
      val : integer;
      nxt : t_beat_ptr;
    end record;
    type t_frame;
    type t_frame_ptr is access t_frame;
    type t_frame is record
      head : t_beat_ptr;
      len  : natural;
      nxt  : t_frame_ptr;
    end record;

    variable v_head  : t_frame_ptr := null;
    variable v_tail  : t_frame_ptr := null;
    variable v_count : natural := 0;
    variable v_name  : t_str := null;
    variable v_id    : natural := 0;
    variable v_live  : boolean := false;

    procedure p_free_beats (variable h : inout t_beat_ptr) is
      variable n : t_beat_ptr;
    begin
      while h /= null loop
        n := h.nxt;
        deallocate(h);
        h := n;
      end loop;
    end procedure p_free_beats;

    procedure p_free_frame (variable f : inout t_frame_ptr) is
    begin
      if f = null then
        return;
      end if;
      p_free_beats(f.head);
      deallocate(f);
      f := null;
    end procedure p_free_frame;

    procedure p_ensure is
    begin
      if v_live then
        return;
      end if;
      if v_name = null then
        tbf_ctrl.sb_register("", v_id);
      else
        tbf_ctrl.sb_register(v_name.all, v_id);
      end if;
      v_live := true;
    end procedure p_ensure;

    procedure p_clear is
      variable f : t_frame_ptr;
    begin
      while v_head /= null loop
        f := v_head;
        v_head := v_head.nxt;
        p_free_frame(f);
      end loop;
      v_tail := null;
      v_count := 0;
    end procedure p_clear;

    impure function f_what (what : string; tail : string) return string is
    begin
      if v_name = null then
        if what = "" then
          return tail;
        end if;
        return what & " " & tail;
      end if;
      if what = "" then
        return v_name.all & " " & tail;
      end if;
      return v_name.all & ":" & what & " " & tail;
    end function f_what;

    procedure init (name : string) is
    begin
      if v_name /= null then
        deallocate(v_name);
      end if;
      v_name := new string'(name);
      p_clear;
      if v_live then
        tbf_ctrl.sb_outstanding(v_id, 0);
      else
        p_ensure;
      end if;
    end procedure init;

    procedure push (frame : integer_vector) is
      variable f    : t_frame_ptr;
      variable b    : t_beat_ptr;
      variable tail : t_beat_ptr;
    begin
      p_ensure;
      f := new t_frame;
      f.head := null;
      f.nxt := null;
      f.len := frame'length;
      tail := null;
      for i in 0 to frame'length - 1 loop
        b := new t_beat;
        b.val := frame(frame'low + i);
        b.nxt := null;
        if f.head = null then
          f.head := b;
        else
          tail.nxt := b;
        end if;
        tail := b;
      end loop;
      if v_tail = null then
        v_head := f;
      else
        v_tail.nxt := f;
      end if;
      v_tail := f;
      v_count := v_count + 1;
      tbf_ctrl.sb_outstanding(v_id, v_count);
    end procedure push;

    procedure compare (frame : integer_vector; what : string := "") is
      variable f     : t_frame_ptr;
      variable b     : t_beat_ptr;
      variable idx   : natural;
      variable fails : natural;
      variable exp_i : integer;
      variable got_i : integer;
      variable nxt   : t_beat_ptr;
    begin
      p_ensure;
      if v_head = null then
        tbf_ctrl.sb_outstanding(v_id, 0);
        tbf_fail("axis scoreboard " & f_what(what, "unexpected frame"));
        return;
      end if;
      f := v_head;
      v_head := v_head.nxt;
      if v_head = null then
        v_tail := null;
      end if;
      v_count := v_count - 1;
      tbf_ctrl.sb_outstanding(v_id, v_count);
      exp_i := integer(f.len) - 1;
      got_i := integer(frame'length) - 1;
      if frame'length /= f.len then
        check_eq(got_i, exp_i, f_what(what, "tlast index"));
        p_free_frame(f);
        return;
      end if;
      b := f.head;
      f.head := null;
      idx := 0;
      while b /= null loop
        fails := tbf_ctrl.fail_count;
        check_eq(frame(frame'low + idx), b.val, f_what(what, "beat " & tbf_str(idx)));
        idx := idx + 1;
        nxt := b.nxt;
        deallocate(b);
        b := nxt;
        if tbf_ctrl.fail_count /= fails then
          p_free_beats(b);
          deallocate(f);
          return;
        end if;
      end loop;
      deallocate(f);
    end procedure compare;

    procedure check_empty (what : string := "") is
    begin
      p_ensure;
      tbf_ctrl.sb_outstanding(v_id, v_count);
      tbf_ctrl.sb_drained(v_id);
      if v_count = 0 then
        return;
      end if;
      if what = "" then
        tbf_fail("scoreboard " & f_what("", "drain") & ": " & tbf_str(v_count)
          & " expected frames never seen");
      else
        tbf_fail("scoreboard " & f_what(what, "drain") & ": " & tbf_str(v_count)
          & " expected frames never seen");
      end if;
    end procedure check_empty;

    procedure no_drain_at_finish is
    begin
      p_ensure;
      tbf_ctrl.sb_opt_out(v_id);
    end procedure no_drain_at_finish;

    impure function pending return natural is
    begin
      return v_count;
    end function pending;

  end protected body t_tbf_axis_sb;

end package body tbf_axis_pkg;
