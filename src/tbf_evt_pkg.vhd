--------------------------------------------------------------------------------
-- tbf_evt_pkg.vhd
-- Timestamped event ring for Phase 5 monitors and endpoints (library tbf).
-- Separate from the 32-deep flight recorder in tbf_ctrl_pkg. Capacity is the
-- package constant c_tbf_evt_cap (4096). A wrap overwrites the oldest slot
-- and counts it in tbf_evt_dropped. Posted names are truncated to 24
-- characters. The shared log lives in this package body so any process can
-- call the procedures. tbf_ctrl_pkg does not reference this package.
-- Python reads "TBF EVT" lines from stdout (tbf_evt_dump). Those counts are
-- not added to tbf_summary.json. An optional blob_id (0 means none) can hang
-- a binary payload off an event; tbf_evt_post also streams and flushes each
-- event immediately to tbf_events.jsonl (configurable via tbf_evt_set_jsonl),
-- tbf_evt_flush flushes/creates the live file, and tbf_evt_dump_jsonl writes a
-- snapshot of the current in-memory ring.
-- Time text uses the same split as tbf_ctrl_pkg.f_ns_img (seconds plus a
-- 9-digit remainder) so a stamp past 2.147 s does not overflow integer.
-- Analyse after tbf_pkg, library tbf.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

package tbf_evt_pkg is

  constant c_tbf_evt_cap : natural := 4096;

  procedure tbf_evt_post(src : string; kind : string; value : integer := 0; blob_id : integer := 0);
  impure function tbf_evt_count return natural;
  impure function tbf_evt_dropped return natural;
  procedure tbf_evt_get(idx : natural; t : out time; src : out string; kind : out string; value : out integer);
  procedure tbf_evt_get(idx : natural; t : out time; src : out string; kind : out string; value : out integer; blob_id : out integer);
  procedure tbf_evt_find(src : string; kind : string; from_idx : natural; idx_found : out natural; found : out boolean);
  procedure tbf_evt_expect_seq(names : string; within : time := time'high);
  procedure tbf_evt_cursor_reset;
  impure function tbf_evt_delta(src1 : string; kind1 : string; src2 : string; kind2 : string) return time;
  procedure tbf_evt_dump;
  -- Structured one-object-per-line snapshot of the ring buffer.
  -- path defaults to tbf_events.jsonl in the simulator working directory.
  procedure tbf_evt_dump_jsonl(path : string := "tbf_events.jsonl");
  -- Configure live JSONL event streaming (default "tbf_events.jsonl").
  -- Pass "" to disable auto-streaming, or a custom path to redirect it.
  procedure tbf_evt_set_jsonl(path : string := "tbf_events.jsonl");
  -- Flush (and create if not yet opened) the live JSONL event file.
  procedure tbf_evt_flush;
  procedure tbf_evt_clear;

  -- Doorbell. Pulse via tbf_evt_kick(tbf_evt_kick_sig) from a process or
  -- a concurrent procedure that takes this signal as a formal.
  signal tbf_evt_kick_sig : std_logic := 'Z';
  procedure tbf_evt_kick (signal s : out std_logic);

end package tbf_evt_pkg;

package body tbf_evt_pkg is

  use std.textio.all;
  use work.tbf_pkg.all;

  constant c_Name : natural := 24;

  type t_evt is protected
    procedure post(src : string; kind : string; value : integer; blob_id : integer; t : time);
    impure function count return natural;
    impure function dropped return natural;
    procedure get(idx : natural; t_now : time; t : out time; src : out string; kind : out string; value : out integer; blob_id : out integer);
    procedure find(src : string; kind : string; from_idx : natural; idx_found : out natural; found : out boolean);
    procedure expect_seq(names : string; within : time; t_now : time);
    procedure cursor_reset;
    impure function delta(src1 : string; kind1 : string; src2 : string; kind2 : string) return time;
    procedure dump;
    procedure dump_jsonl(path : string);
    procedure set_jsonl(path : string);
    procedure flush_log;
    procedure clear;
  end protected t_evt;

  type t_evt is protected body

    type t_slot is record
      t        : time;
      src      : string(1 to c_Name);
      src_n    : natural;
      kind     : string(1 to c_Name);
      kind_n   : natural;
      value    : integer;
      blob_id  : integer;
    end record;

    type t_ring is array (0 to c_tbf_evt_cap - 1) of t_slot;

    constant c_blank   : string(1 to c_Name) := (others => ' ');
    constant c_PathMax : natural := 256;

    variable v_ring        : t_ring;
    variable v_count       : natural := 0;
    variable v_cursor      : natural := 0;
    file     v_log         : text;
    variable v_log_open    : boolean := false;
    variable v_log_started : boolean := false;
    variable v_log_auto    : boolean := true;
    variable v_log_default : boolean := true;
    variable v_log_path    : string(1 to c_PathMax) := (others => ' ');
    variable v_log_path_n  : natural := 0;

    function f_img(n : integer) return string is
      constant raw : string := integer'image(n);
    begin
      if raw'length > 0 and raw(raw'left) = ' ' then
        return raw(raw'left + 1 to raw'right);
      end if;
      return raw;
    end function f_img;

    -- Same split as tbf_ctrl_pkg.f_ns_img. Each half fits in a 32-bit integer.
    function f_ns_img(t : time) return string is
      variable whole  : integer;
      variable rem_ns : integer;
      variable n      : integer;
      variable body9  : string(1 to 9);
    begin
      if t < 0 ns then
        return "-" & f_ns_img(-t);
      end if;
      whole := integer(t / 1 sec);
      rem_ns := integer((t - whole * 1 sec) / 1 ns);
      if whole = 0 then
        return f_img(rem_ns);
      end if;
      n := rem_ns;
      for i in 9 downto 1 loop
        body9(i) := character'val(character'pos('0') + (n mod 10));
        n := n / 10;
      end loop;
      return f_img(whole) & body9;
    end function f_ns_img;

    impure function f_oldest return natural is
    begin
      if v_count <= c_tbf_evt_cap then
        return 0;
      end if;
      return v_count - c_tbf_evt_cap;
    end function f_oldest;

    procedure p_store(s : string; variable dest : out string(1 to c_Name); variable n : out natural) is
      variable tmp : string(1 to s'length);
      variable lim : natural;
    begin
      dest := (others => ' ');
      if s'length = 0 then
        n := 0;
        return;
      end if;
      tmp := s;
      lim := tmp'length;
      if lim > c_Name then
        lim := c_Name;
      end if;
      dest(1 to lim) := tmp(1 to lim);
      n := lim;
    end procedure p_store;

    function f_eq(field : string(1 to c_Name); n : natural; pat : string) return boolean is
      variable tmp : string(1 to pat'length);
      variable lim : natural;
    begin
      if pat'length = 0 then
        return true;
      end if;
      tmp := pat;
      lim := tmp'length;
      if lim > c_Name then
        lim := c_Name;
      end if;
      if lim /= n then
        return false;
      end if;
      return field(1 to lim) = tmp(1 to lim);
    end function f_eq;

    procedure p_put(variable dest : out string; field : string(1 to c_Name); n : natural) is
      variable tmp : string(1 to dest'length);
      variable k   : natural;
    begin
      tmp := (others => ' ');
      k := n;
      if k > tmp'length then
        k := tmp'length;
      end if;
      if k > 0 then
        tmp(1 to k) := field(1 to k);
      end if;
      dest := tmp;
    end procedure p_put;

    impure function f_in_window(idx : natural) return boolean is
    begin
      return v_count > 0 and idx >= f_oldest and idx < v_count;
    end function f_in_window;

    procedure p_search(
      src      : string;
      kind     : string;
      from_idx : natural;
      idx_found : out natural;
      found    : out boolean
    ) is
      variable start_i : natural;
    begin
      idx_found := 0;
      found := false;
      if v_count = 0 then
        return;
      end if;
      start_i := from_idx;
      if start_i < f_oldest then
        start_i := f_oldest;
      end if;
      if start_i >= v_count then
        return;
      end if;
      for idx in start_i to v_count - 1 loop
        if f_eq(v_ring(idx mod c_tbf_evt_cap).src, v_ring(idx mod c_tbf_evt_cap).src_n, src)
           and f_eq(v_ring(idx mod c_tbf_evt_cap).kind, v_ring(idx mod c_tbf_evt_cap).kind_n, kind) then
          idx_found := idx;
          found := true;
          return;
        end if;
      end loop;
    end procedure p_search;

    procedure p_esc(variable l : inout line; s : string; n : natural) is
      variable c : character;
    begin
      write(l, character'('"'));
      if n > 0 then
        for i in 1 to n loop
          c := s(i);
          if c = '\' or c = '"' then
            write(l, character'('\'));
          end if;
          write(l, c);
        end loop;
      end if;
      write(l, character'('"'));
    end procedure p_esc;

    procedure p_write_slot_json(file f : text; slot : natural) is
      variable l : line;
    begin
      write(l, string'("{""t_ns"":"""));
      write(l, f_ns_img(v_ring(slot).t));
      write(l, string'(""",""src"":"));
      p_esc(l, v_ring(slot).src, v_ring(slot).src_n);
      write(l, string'(",""kind"":"));
      p_esc(l, v_ring(slot).kind, v_ring(slot).kind_n);
      write(l, string'(",""value"":"));
      write(l, f_img(v_ring(slot).value));
      write(l, string'(",""blob_id"":"));
      write(l, f_img(v_ring(slot).blob_id));
      write(l, character'('}'));
      writeline(f, l);
    end procedure p_write_slot_json;

    procedure p_close_log is
    begin
      if v_log_open then
        file_close(v_log);
        v_log_open := false;
      end if;
    end procedure p_close_log;

    procedure p_ensure_log_open is
      variable st : file_open_status;
    begin
      if not v_log_auto or v_log_open then
        return;
      end if;
      if v_log_default then
        if not v_log_started then
          file_open(st, v_log, "tbf_events.jsonl", write_mode);
        else
          file_open(st, v_log, "tbf_events.jsonl", append_mode);
        end if;
      elsif v_log_path_n > 0 then
        if not v_log_started then
          file_open(st, v_log, v_log_path(1 to v_log_path_n), write_mode);
        else
          file_open(st, v_log, v_log_path(1 to v_log_path_n), append_mode);
        end if;
      else
        return;
      end if;
      if st = open_ok then
        v_log_open := true;
        v_log_started := true;
      else
        v_log_auto := false;
      end if;
    end procedure p_ensure_log_open;

    procedure post(src : string; kind : string; value : integer; blob_id : integer; t : time) is
      variable slot : natural;
    begin
      slot := v_count mod c_tbf_evt_cap;
      v_ring(slot).t := t;
      p_store(src, v_ring(slot).src, v_ring(slot).src_n);
      p_store(kind, v_ring(slot).kind, v_ring(slot).kind_n);
      v_ring(slot).value := value;
      v_ring(slot).blob_id := blob_id;
      v_count := v_count + 1;
      if v_log_auto then
        p_ensure_log_open;
        if v_log_open then
          p_write_slot_json(v_log, slot);
          flush(v_log);
        end if;
      end if;
    end procedure post;

    impure function count return natural is
    begin
      return v_count;
    end function count;

    impure function dropped return natural is
    begin
      if v_count <= c_tbf_evt_cap then
        return 0;
      end if;
      return v_count - c_tbf_evt_cap;
    end function dropped;

    procedure get(idx : natural; t_now : time; t : out time; src : out string; kind : out string; value : out integer; blob_id : out integer) is
      variable slot : natural;
    begin
      t := 0 ns;
      value := 0;
      blob_id := 0;
      p_put(src, c_blank, 0);
      p_put(kind, c_blank, 0);
      if not f_in_window(idx) then
        tbf_fail("evt get idx " & f_img(idx) & " outside window at " & f_ns_img(t_now) & " ns");
        return;
      end if;
      slot := idx mod c_tbf_evt_cap;
      t := v_ring(slot).t;
      p_put(src, v_ring(slot).src, v_ring(slot).src_n);
      p_put(kind, v_ring(slot).kind, v_ring(slot).kind_n);
      value := v_ring(slot).value;
      blob_id := v_ring(slot).blob_id;
    end procedure get;

    procedure find(src : string; kind : string; from_idx : natural; idx_found : out natural; found : out boolean) is
    begin
      p_search(src, kind, from_idx, idx_found, found);
    end procedure find;

    procedure expect_seq(names : string; within : time; t_now : time) is
      variable raw        : string(1 to names'length);
      variable i          : natural;
      variable ntok       : natural;
      variable tok        : string(1 to 80);
      variable dot        : natural;
      variable src_s      : string(1 to 80);
      variable kind_s     : string(1 to 80);
      variable src_n      : natural;
      variable kind_n     : natural;
      variable item       : string(1 to 80);
      variable item_n     : natural;
      variable idx_found  : natural;
      variable found      : boolean;
      variable anchor     : time;
      variable have_anchor : boolean;
      variable slot_t     : time;
    begin
      if names'length = 0 then
        check_true(false, "evt seq empty at " & f_ns_img(t_now) & " ns");
        return;
      end if;
      raw := names;
      i := 1;
      have_anchor := false;
      anchor := 0 ns;
      while i <= raw'length loop
        while i <= raw'length and (raw(i) = ' ' or raw(i) = ',') loop
          i := i + 1;
        end loop;
        exit when i > raw'length;
        ntok := 0;
        tok := (others => ' ');
        while i <= raw'length and raw(i) /= ',' loop
          if ntok < tok'length then
            ntok := ntok + 1;
            tok(ntok) := raw(i);
          end if;
          i := i + 1;
        end loop;
        while ntok > 0 and tok(ntok) = ' ' loop
          ntok := ntok - 1;
        end loop;
        item := (others => ' ');
        item_n := ntok;
        if ntok > 0 then
          item(1 to ntok) := tok(1 to ntok);
        end if;
        dot := 0;
        for k in 1 to ntok loop
          if tok(k) = '.' then
            dot := k;
            exit;
          end if;
        end loop;
        src_s := (others => ' ');
        kind_s := (others => ' ');
        src_n := 0;
        kind_n := 0;
        if dot > 1 then
          src_n := dot - 1;
          src_s(1 to src_n) := tok(1 to src_n);
        end if;
        if dot > 0 and dot < ntok then
          kind_n := ntok - dot;
          kind_s(1 to kind_n) := tok(dot + 1 to ntok);
        end if;
        if dot = 0 or item_n = 0 then
          check_true(false, item(1 to item_n) & " at " & f_ns_img(t_now) & " ns");
          return;
        end if;
        p_search(src_s(1 to src_n), kind_s(1 to kind_n), v_cursor, idx_found, found);
        if found then
          slot_t := v_ring(idx_found mod c_tbf_evt_cap).t;
          if have_anchor and within /= time'high and slot_t > anchor + within then
            found := false;
          end if;
        end if;
        if not found then
          check_true(false, item(1 to item_n) & " at " & f_ns_img(t_now) & " ns");
          return;
        end if;
        if not have_anchor then
          anchor := slot_t;
          have_anchor := true;
        end if;
        v_cursor := idx_found + 1;
      end loop;
      check_true(true, "evt seq");
    end procedure expect_seq;

    procedure cursor_reset is
    begin
      v_cursor := f_oldest;
    end procedure cursor_reset;

    impure function delta(src1 : string; kind1 : string; src2 : string; kind2 : string) return time is
      variable i1, i2 : natural;
      variable f1, f2 : boolean;
    begin
      p_search(src1, kind1, f_oldest, i1, f1);
      if not f1 then
        return -1 ns;
      end if;
      p_search(src2, kind2, i1 + 1, i2, f2);
      if not f2 then
        return -1 ns;
      end if;
      return v_ring(i2 mod c_tbf_evt_cap).t - v_ring(i1 mod c_tbf_evt_cap).t;
    end function delta;

    procedure dump is
      variable l    : line;
      variable slot : natural;
      variable idx  : natural;
    begin
      if v_count = 0 then
        return;
      end if;
      idx := f_oldest;
      while idx < v_count loop
        slot := idx mod c_tbf_evt_cap;
        write(l, string'("TBF EVT t_ns="));
        write(l, f_ns_img(v_ring(slot).t));
        write(l, string'(" src="));
        if v_ring(slot).src_n > 0 then
          write(l, v_ring(slot).src(1 to v_ring(slot).src_n));
        end if;
        write(l, string'(" kind="));
        if v_ring(slot).kind_n > 0 then
          write(l, v_ring(slot).kind(1 to v_ring(slot).kind_n));
        end if;
        write(l, string'(" val="));
        write(l, f_img(v_ring(slot).value));
        if v_ring(slot).blob_id /= 0 then
          write(l, string'(" blob_id="));
          write(l, f_img(v_ring(slot).blob_id));
        end if;
        writeline(output, l);
        idx := idx + 1;
      end loop;
    end procedure dump;

    procedure dump_jsonl(path : string) is
      file     f    : text;
      variable st   : file_open_status;
      variable idx  : natural;
      variable same : boolean;
    begin
      same := false;
      if v_log_auto then
        if v_log_default then
          same := (path = "tbf_events.jsonl");
        elsif v_log_path_n > 0 then
          same := (path'length = v_log_path_n and path = v_log_path(1 to v_log_path_n));
        end if;
      end if;
      if same then
        p_close_log;
      end if;
      file_open(st, f, path, write_mode);
      if st /= open_ok then
        tbf_fail("tbf_evt_dump_jsonl: cannot open " & path);
        return;
      end if;
      if v_count = 0 then
        file_close(f);
        if same then
          v_log_started := true;
        end if;
        return;
      end if;
      idx := f_oldest;
      while idx < v_count loop
        p_write_slot_json(f, idx mod c_tbf_evt_cap);
        idx := idx + 1;
      end loop;
      file_close(f);
      if same then
        v_log_started := true;
      end if;
    end procedure dump_jsonl;

    procedure set_jsonl(path : string) is
      variable tmp : string(1 to path'length);
      variable lim : natural;
    begin
      p_close_log;
      v_log_started := false;
      v_log_path := (others => ' ');
      v_log_path_n := 0;
      if path'length = 0 then
        v_log_auto := false;
        v_log_default := false;
      elsif path = "tbf_events.jsonl" then
        v_log_auto := true;
        v_log_default := true;
      else
        v_log_auto := true;
        v_log_default := false;
        tmp := path;
        lim := tmp'length;
        if lim > c_PathMax then
          lim := c_PathMax;
        end if;
        v_log_path(1 to lim) := tmp(1 to lim);
        v_log_path_n := lim;
      end if;
    end procedure set_jsonl;

    procedure flush_log is
    begin
      if v_log_open then
        flush(v_log);
      elsif v_log_auto then
        p_ensure_log_open;
        if v_log_open then
          flush(v_log);
        end if;
      end if;
    end procedure flush_log;

    procedure clear is
    begin
      v_count := 0;
      v_cursor := 0;
    end procedure clear;

  end protected body t_evt;

  shared variable g_evt : t_evt;

  procedure tbf_evt_kick (signal s : out std_logic) is
  begin
    s <= '1', 'Z' after 1 ps;
  end procedure tbf_evt_kick;

  procedure tbf_evt_post(src : string; kind : string; value : integer := 0; blob_id : integer := 0) is
  begin
    g_evt.post(src, kind, value, blob_id, now);
  end procedure tbf_evt_post;

  impure function tbf_evt_count return natural is
  begin
    return g_evt.count;
  end function tbf_evt_count;

  impure function tbf_evt_dropped return natural is
  begin
    return g_evt.dropped;
  end function tbf_evt_dropped;

  procedure tbf_evt_get(idx : natural; t : out time; src : out string; kind : out string; value : out integer) is
    variable blob_id : integer;
  begin
    g_evt.get(idx, now, t, src, kind, value, blob_id);
  end procedure tbf_evt_get;

  procedure tbf_evt_get(idx : natural; t : out time; src : out string; kind : out string; value : out integer; blob_id : out integer) is
  begin
    g_evt.get(idx, now, t, src, kind, value, blob_id);
  end procedure tbf_evt_get;

  procedure tbf_evt_find(src : string; kind : string; from_idx : natural; idx_found : out natural; found : out boolean) is
  begin
    g_evt.find(src, kind, from_idx, idx_found, found);
  end procedure tbf_evt_find;

  procedure tbf_evt_expect_seq(names : string; within : time := time'high) is
  begin
    g_evt.expect_seq(names, within, now);
  end procedure tbf_evt_expect_seq;

  procedure tbf_evt_cursor_reset is
  begin
    g_evt.cursor_reset;
  end procedure tbf_evt_cursor_reset;

  impure function tbf_evt_delta(src1 : string; kind1 : string; src2 : string; kind2 : string) return time is
  begin
    return g_evt.delta(src1, kind1, src2, kind2);
  end function tbf_evt_delta;

  procedure tbf_evt_dump is
  begin
    g_evt.dump;
  end procedure tbf_evt_dump;

  procedure tbf_evt_dump_jsonl(path : string := "tbf_events.jsonl") is
  begin
    g_evt.dump_jsonl(path);
  end procedure tbf_evt_dump_jsonl;

  procedure tbf_evt_set_jsonl(path : string := "tbf_events.jsonl") is
  begin
    g_evt.set_jsonl(path);
  end procedure tbf_evt_set_jsonl;

  procedure tbf_evt_flush is
  begin
    g_evt.flush_log;
  end procedure tbf_evt_flush;

  procedure tbf_evt_clear is
  begin
    g_evt.clear;
  end procedure tbf_evt_clear;

end package body tbf_evt_pkg;
