--------------------------------------------------------------------------------
-- tbf_mon_pkg.vhd
-- Native observation monitors (Layer 1, no Python) for library tbf.
-- Each monitor is a procedure with signal parameters and internal waits. Put
-- one call directly in an architecture: a VHDL-2008 concurrent procedure call
-- is one process. Monitors never keep the simulation alive: tbf_finish ends it.
-- A registry (capacity c_tbf_mon_cap) maps a monitor name (24 chars kept) to
-- armed / checks / trips. Every monitor is armed from the start. A disarmed
-- monitor neither checks nor trips. A trip posts name.trip to tbf_evt_pkg and
-- calls tbf_fail with "mon <name> <kind>: ..." and the exact trip time.
-- Analyse after tbf_evt_pkg, library tbf.
-- tbf_mon_sig is the signature lockstep twin of lib/debug/rtl/dbg_sig_misr.vhd
-- and folds with the same tbf_sig_pkg. Every rising clk edge with en = '1' is
-- beat j from 0. Beats j >= skip fold into windows of win beats. Each beat is
-- appended to tbf_sig_<name>.log as "j=<j> t_ns=<ns> hex=<bytes>" (little
-- endian, probe(7 downto 0) first, lowercase). Each complete window reports
-- "TBF SIG name=<name> win=<k> sig=<8 uppercase hex> beat0=<first j> t_ns=<ns>".
-- stop >= 0 trips at beat stop. Counting and logging ignore arm state; the
-- trip goes through p_trip. Checks are recorded with p_live once per beat.
-- tbf_mon_wb is one concurrent call on a Wishbone pair (the tbf_wb_pkg
-- record, or the same pins flat). Each rising clk edge flags a control line
-- that is not 0 or 1 (cyc, stb, we, ack, and sel while stb is high), a
-- handshake fault (stb or ack while cyc is low, or addr/we/wdata/sel changing
-- while stb stays high with ack low), and a response timeout (that held stb
-- for timeout rising edges). A pipelined ack with stb low and cyc high is
-- legal and is not a timeout. A disarmed monitor does not check or trip.
-- tbf_mon_axil is one concurrent call on an AXI4-Lite pair (the tbf_axil_pkg
-- record, or the same pins flat). Each rising clk edge flags a control line
-- that is not 0 or 1 (the ten ready/valid bits, and awprot, wstrb, bresp,
-- arprot or rresp while that channel's valid is high), a ready/valid fault
-- (valid drops, or the channel payload changes, while valid was held with
-- ready low), and a stall timeout (that held valid for timeout rising edges).
-- A same-cycle valid and ready handshake is legal. A disarmed monitor does
-- not check or trip.
-- tbf_mon_axis is one concurrent call on an AXI-Stream (flat tvalid, tready,
-- tdata, tlast). Each rising clk edge flags a control line that is not 0 or 1
-- (tvalid, tready, and tlast while tvalid is high), a handshake fault (tvalid
-- drops, or tdata or tlast changes, while tvalid was held with tready low),
-- and a stall timeout (that held tvalid for timeout rising edges). A
-- same-cycle tvalid and tready handshake is legal. A disarmed monitor does
-- not check or trip.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;
use work.tbf_sig_pkg.all;
use work.tbf_wb_pkg.all;
use work.tbf_axil_pkg.all;

package tbf_mon_pkg is

  constant c_tbf_mon_cap : natural := 64;

  procedure tbf_mon_arm (name : string);
  procedure tbf_mon_disarm (name : string);
  -- Disarm every registered monitor. Does not change checks or trips.
  procedure tbf_mon_disarm_all;
  -- Re-arm every registered monitor and zero its checks and trips (warm rig).
  procedure tbf_mon_reset;
  impure function tbf_mon_is_armed (name : string) return boolean;
  impure function tbf_mon_checks (name : string) return natural;
  impure function tbf_mon_trips (name : string) return natural;
  impure function tbf_mon_total_trips return natural;
  procedure tbf_mon_report;

  -- cond = '1' (or true) on a rising clk edge while armed is a trip.
  procedure tbf_mon_forbid (name : string; signal clk : in std_logic; signal cond : in std_logic);
  procedure tbf_mon_forbid (name : string; signal clk : in std_logic; signal cond : in boolean);

  -- After a rising edge of trigger, response must be '1' at a clk edge number
  -- min_cycles..max_cycles counted from the trigger (edge 1 is the first
  -- rising clk edge after the trigger). Triggers during a running window are
  -- ignored.
  procedure tbf_mon_window (
    name : string; signal clk : in std_logic;
    signal trigger : in std_logic; signal response : in std_logic;
    min_cycles : natural; max_cycles : positive);

  -- Time based: a rising edge of response must come within [t_min, t_max]
  -- after a rising edge of trigger. Late trips at exactly trigger + t_max,
  -- early at the early edge.
  procedure tbf_mon_window (
    name : string;
    signal trigger : in std_logic; signal response : in std_logic;
    t_min : time; t_max : time);

  -- Time between consecutive rising edges of sig must lie in [t_min, t_max].
  -- Too short trips at the early edge, too long at exactly last edge + t_max.
  procedure tbf_mon_cycle_time (name : string; signal sig : in std_logic; t_min : time; t_max : time);

  -- sig must not change while qualifier = '1'. A change trips at its time. A
  -- qualifier window that ends with sig unchanged counts as one check.
  procedure tbf_mon_stable (name : string; signal sig : in std_logic_vector; signal qualifier : in std_logic);
  procedure tbf_mon_stable (name : string; signal sig : in std_logic; signal qualifier : in std_logic);

  -- A high pulse on sig must last [t_min, t_max]. Too short trips at the
  -- falling edge, too long at exactly rise + t_max.
  procedure tbf_mon_pulse_width (name : string; signal sig : in std_logic; t_min : time; t_max : time);

  -- In-flight deadline FIFO. Each rising trigger pushes a deadline
  -- (trigger + t_max, or trigger + max_cycles clk edges). Each rising
  -- response pops the oldest. A late pop trips at the deadline; an early
  -- pop trips at the response. A trigger that would exceed depth trips
  -- immediately. Unlike tbf_mon_window, overlapping triggers are queued.
  constant c_tbf_mon_pipe_max : natural := 16;

  procedure tbf_mon_window_pipe (
    name : string; signal clk : in std_logic;
    signal trigger : in std_logic; signal response : in std_logic;
    min_cycles : natural; max_cycles : positive;
    depth : positive := 8);

  procedure tbf_mon_window_pipe (
    name : string;
    signal trigger : in std_logic; signal response : in std_logic;
    t_min : time; t_max : time;
    depth : positive := 8);

  -- After a rising trigger, sig must stay at its value at the trigger for
  -- t_quiet. A change before the window ends trips at the change.
  procedure tbf_mon_quiet_window (
    name : string; signal trigger : in std_logic; signal sig : in std_logic; t_quiet : time);
  procedure tbf_mon_quiet_window (
    name : string; signal trigger : in std_logic; signal sig : in std_logic_vector; t_quiet : time);

  -- Glitch monitor: catches 0 ns delta-cycle glitches (when check_delta is true)
  -- and any pulse shorter than min_width.
  procedure tbf_mon_glitch (
    name : string; signal sig : in std_logic; min_width : time := 0 ns; check_delta : boolean := true);
  procedure tbf_mon_glitch (
    name : string; signal sig : in std_logic_vector; min_width : time := 0 ns; check_delta : boolean := true);

  -- Signature lockstep twin of lib/debug/rtl/dbg_sig_misr.vhd (same tbf_sig_pkg fold).
  -- Every rising clk edge with en = '1' is beat j (from 0). Beats j >= skip fold into windows of
  -- win beats. Each beat is appended to tbf_sig_<name>.log as "j=<j> t_ns=<ns> hex=<bytes>"
  -- (bytes little endian, probe(7 downto 0) first, 2 lowercase hex digits per byte, sig_nbytes(probe'length) bytes).
  -- Each complete window prints (report) "TBF SIG name=<name> win=<k> sig=<8 UPPERCASE hex> beat0=<first beat j of the window> t_ns=<time of that first beat in ns>".
  -- stop >= 0 trips "mon <name> sig: lockstep divergence at beat <stop> (window <k>)" at the time of beat stop
  -- (k = (stop - skip) / win when stop >= skip, else 0). Counting and logging ignore arm state; the trip uses p_trip.
  procedure tbf_mon_sig (name : string; signal clk : in std_logic; signal en : in std_logic;
                         signal probe : in std_logic_vector; win : positive; skip : natural; stop : integer);

  -- Wishbone classic/pipelined observer. timeout is the number of rising clk
  -- edges a stb may stay high with cyc high and ack low before a timeout trip.
  -- The record overload is the one-liner; it calls the flat-pin overload.
  procedure tbf_mon_wb (
    name : string; signal clk : in std_logic;
    signal cyc : in std_logic; signal stb : in std_logic; signal we : in std_logic;
    signal addr : in std_logic_vector; signal wdata : in std_logic_vector;
    signal sel : in std_logic_vector; signal ack : in std_logic;
    timeout : positive := 64);

  procedure tbf_mon_wb (
    name : string; signal clk : in std_logic;
    signal m2s : in t_tbf_wb_m2s; signal s2m : in t_tbf_wb_s2m;
    timeout : positive := 64);

  -- AXI4-Lite ready/valid observer. timeout is the number of rising clk edges
  -- a channel valid may stay high with its ready low before a timeout trip.
  -- The record overload is the one-liner; it calls the flat-pin overload.
  procedure tbf_mon_axil (
    name : string; signal clk : in std_logic;
    signal awvalid : in std_logic; signal awready : in std_logic;
    signal awaddr : in std_logic_vector; signal awprot : in std_logic_vector;
    signal wvalid : in std_logic; signal wready : in std_logic;
    signal wdata : in std_logic_vector; signal wstrb : in std_logic_vector;
    signal bvalid : in std_logic; signal bready : in std_logic;
    signal bresp : in std_logic_vector;
    signal arvalid : in std_logic; signal arready : in std_logic;
    signal araddr : in std_logic_vector; signal arprot : in std_logic_vector;
    signal rvalid : in std_logic; signal rready : in std_logic;
    signal rdata : in std_logic_vector; signal rresp : in std_logic_vector;
    timeout : positive := 64);

  procedure tbf_mon_axil (
    name : string; signal clk : in std_logic;
    signal m2s : in t_tbf_axil_m2s; signal s2m : in t_tbf_axil_s2m;
    timeout : positive := 64);

  -- AXI-Stream ready/valid observer. timeout is the number of rising clk
  -- edges tvalid may stay high with tready low before a timeout trip.
  -- tdata and tlast must stay put for that hold. Flat pins are the one-liner.
  procedure tbf_mon_axis (
    name : string; signal clk : in std_logic;
    signal tvalid : in std_logic; signal tready : in std_logic;
    signal tdata : in std_logic_vector; signal tlast : in std_logic;
    timeout : positive := 64);

end package tbf_mon_pkg;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;
use work.tbf_sig_pkg.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_wb_pkg.all;
use tbf.tbf_axil_pkg.all;

package body tbf_mon_pkg is

  constant c_Name : natural := 24;

  type t_mon is protected
    impure function find (name : string) return natural;
    procedure set_armed (idx : natural; a : boolean);
    impure function armed (idx : natural) return boolean;
    procedure add_check (idx : natural);
    procedure add_trip (idx : natural);
    impure function checks (idx : natural) return natural;
    impure function trips (idx : natural) return natural;
    impure function total_trips return natural;
    impure function count return natural;
    impure function name_at (idx : natural) return string;
    procedure reset_all;
  end protected t_mon;

  type t_mon is protected body
    type t_names is array (0 to c_tbf_mon_cap - 1) of string(1 to c_Name);
    type t_nat is array (0 to c_tbf_mon_cap - 1) of natural;
    type t_bool is array (0 to c_tbf_mon_cap - 1) of boolean;
    variable v_names : t_names;
    variable v_len   : t_nat := (others => 0);
    variable v_chk   : t_nat := (others => 0);
    variable v_trip  : t_nat := (others => 0);
    variable v_arm   : t_bool := (others => true);
    variable v_n     : natural := 0;

    impure function find (name : string) return natural is
      variable k : natural;
      variable key : string(1 to c_Name) := (others => ' ');
    begin
      k := name'length;
      if k > c_Name then
        k := c_Name;
      end if;
      for i in 1 to k loop
        key(i) := name(name'left + i - 1);
      end loop;
      for i in 0 to v_n - 1 loop
        if v_len(i) = k and v_names(i) = key then
          return i;
        end if;
      end loop;
      if v_n >= c_tbf_mon_cap then
        report "tbf_mon_pkg: registry full (" & integer'image(c_tbf_mon_cap) & " monitors)" severity failure;
        return 0;
      end if;
      v_names(v_n) := key;
      v_len(v_n) := k;
      v_n := v_n + 1;
      return v_n - 1;
    end function find;

    procedure set_armed (idx : natural; a : boolean) is
    begin
      v_arm(idx) := a;
    end procedure set_armed;

    impure function armed (idx : natural) return boolean is
    begin
      return v_arm(idx);
    end function armed;

    procedure add_check (idx : natural) is
    begin
      v_chk(idx) := v_chk(idx) + 1;
    end procedure add_check;

    procedure add_trip (idx : natural) is
    begin
      v_trip(idx) := v_trip(idx) + 1;
    end procedure add_trip;

    impure function checks (idx : natural) return natural is
    begin
      return v_chk(idx);
    end function checks;

    impure function trips (idx : natural) return natural is
    begin
      return v_trip(idx);
    end function trips;

    impure function total_trips return natural is
      variable s : natural := 0;
    begin
      for i in 0 to v_n - 1 loop
        s := s + v_trip(i);
      end loop;
      return s;
    end function total_trips;

    impure function count return natural is
    begin
      return v_n;
    end function count;

    impure function name_at (idx : natural) return string is
    begin
      return v_names(idx)(1 to v_len(idx));
    end function name_at;

    procedure reset_all is
    begin
      for i in 0 to v_n - 1 loop
        v_arm(i) := true;
        v_chk(i) := 0;
        v_trip(i) := 0;
      end loop;
    end procedure reset_all;
  end protected body t_mon;

  shared variable g_mon : t_mon;

  procedure tbf_mon_arm (name : string) is
  begin
    g_mon.set_armed(g_mon.find(name), true);
  end procedure tbf_mon_arm;

  procedure tbf_mon_disarm (name : string) is
  begin
    g_mon.set_armed(g_mon.find(name), false);
  end procedure tbf_mon_disarm;

  procedure tbf_mon_disarm_all is
  begin
    for i in 0 to g_mon.count - 1 loop
      g_mon.set_armed(i, false);
    end loop;
  end procedure tbf_mon_disarm_all;

  procedure tbf_mon_reset is
  begin
    g_mon.reset_all;
  end procedure tbf_mon_reset;

  impure function tbf_mon_is_armed (name : string) return boolean is
  begin
    return g_mon.armed(g_mon.find(name));
  end function tbf_mon_is_armed;

  impure function tbf_mon_checks (name : string) return natural is
  begin
    return g_mon.checks(g_mon.find(name));
  end function tbf_mon_checks;

  impure function tbf_mon_trips (name : string) return natural is
  begin
    return g_mon.trips(g_mon.find(name));
  end function tbf_mon_trips;

  impure function tbf_mon_total_trips return natural is
  begin
    return g_mon.total_trips;
  end function tbf_mon_total_trips;

  procedure tbf_mon_report is
  begin
    for i in 0 to g_mon.count - 1 loop
      report "TBF MON name=" & g_mon.name_at(i) & " checks=" & integer'image(g_mon.checks(i))
        & " trips=" & integer'image(g_mon.trips(i)) & " armed=" & boolean'image(g_mon.armed(i));
    end loop;
  end procedure tbf_mon_report;

  -- One evaluated check on an armed monitor.
  impure function p_live (idx : natural) return boolean is
  begin
    if g_mon.armed(idx) then
      g_mon.add_check(idx);
      return true;
    end if;
    return false;
  end function p_live;

  function f_t (t : time) return string is
  begin
    return tbf_str(t) & " ns";
  end function f_t;

  procedure p_trip (idx : natural; name : string; kind : string; msg : string; value : integer := 0) is
  begin
    g_mon.add_trip(idx);
    tbf_evt_post(name, "trip", value);
    tbf_fail("mon " & name & " " & kind & ": " & msg & " (tripped at " & f_t(now) & ")");
  end procedure p_trip;

  procedure tbf_mon_forbid (name : string; signal clk : in std_logic; signal cond : in std_logic) is
    constant idx : natural := g_mon.find(name);
  begin
    loop
      wait until rising_edge(clk);
      if p_live(idx) and cond = '1' then
        p_trip(idx, name, "forbid", "forbidden condition is '1'");
      end if;
    end loop;
  end procedure tbf_mon_forbid;

  procedure tbf_mon_forbid (name : string; signal clk : in std_logic; signal cond : in boolean) is
    constant idx : natural := g_mon.find(name);
  begin
    loop
      wait until rising_edge(clk);
      if p_live(idx) and cond then
        p_trip(idx, name, "forbid", "forbidden condition is true");
      end if;
    end loop;
  end procedure tbf_mon_forbid;

  procedure tbf_mon_window (
    name : string; signal clk : in std_logic;
    signal trigger : in std_logic; signal response : in std_logic;
    min_cycles : natural; max_cycles : positive
  ) is
    constant idx : natural := g_mon.find(name);
    variable t0  : time;
    variable n   : natural;
    variable ok  : boolean;
  begin
    loop
      wait until rising_edge(trigger);
      t0 := now;
      if g_mon.armed(idx) then
        ok := false;
        n := 0;
        while n < max_cycles and not ok loop
          wait until rising_edge(clk);
          n := n + 1;
          if response = '1' then
            ok := true;
          end if;
        end loop;
        if p_live(idx) then
          if not ok then
            p_trip(idx, name, "window", "'response' not seen within " & integer'image(max_cycles)
              & " cycles of 'trigger' (trigger at " & f_t(t0) & ")", max_cycles);
          elsif n < min_cycles then
            p_trip(idx, name, "window", "'response' after " & integer'image(n) & " cycles, earlier than "
              & integer'image(min_cycles) & " (trigger at " & f_t(t0) & ")", n);
          end if;
        end if;
      end if;
    end loop;
  end procedure tbf_mon_window;

  procedure tbf_mon_window (
    name : string;
    signal trigger : in std_logic; signal response : in std_logic;
    t_min : time; t_max : time
  ) is
    constant idx : natural := g_mon.find(name);
    variable t0  : time;
  begin
    loop
      wait until rising_edge(trigger);
      t0 := now;
      wait until rising_edge(response) for t_max;
      if rising_edge(response) then
        if p_live(idx) and now - t0 < t_min then
          p_trip(idx, name, "window", "'response' " & f_t(now - t0) & " after 'trigger', earlier than "
            & f_t(t_min) & " (trigger at " & f_t(t0) & ")");
        end if;
      elsif p_live(idx) then
        p_trip(idx, name, "window", "'response' not seen within " & f_t(t_max)
          & " of 'trigger' (trigger at " & f_t(t0) & ")");
      end if;
    end loop;
  end procedure tbf_mon_window;

  procedure tbf_mon_cycle_time (name : string; signal sig : in std_logic; t_min : time; t_max : time) is
    constant idx : natural := g_mon.find(name);
    variable last : time;
  begin
    wait until rising_edge(sig);
    last := now;
    loop
      wait until rising_edge(sig) for t_max;
      if rising_edge(sig) then
        if p_live(idx) and now - last < t_min then
          p_trip(idx, name, "cycle_time", "period " & f_t(now - last) & " is shorter than " & f_t(t_min));
        end if;
        last := now;
      else
        if p_live(idx) then
          p_trip(idx, name, "cycle_time", "no edge within " & f_t(t_max) & " of the edge at " & f_t(last));
        end if;
        wait until rising_edge(sig);
        last := now;
      end if;
    end loop;
  end procedure tbf_mon_cycle_time;

  procedure tbf_mon_stable (name : string; signal sig : in std_logic_vector; signal qualifier : in std_logic) is
    constant idx : natural := g_mon.find(name);
    variable t0  : time;
  begin
    loop
      if qualifier /= '1' then
        wait until qualifier = '1';
      end if;
      t0 := now;
      loop
        wait on sig, qualifier;
        if qualifier /= '1' then
          if p_live(idx) then
            null;
          end if;
          exit;
        elsif sig'event then
          if p_live(idx) then
            p_trip(idx, name, "stable", "signal changed while qualified (qualifier since " & f_t(t0) & ")");
          end if;
          wait until qualifier /= '1';
          exit;
        end if;
      end loop;
    end loop;
  end procedure tbf_mon_stable;

  procedure tbf_mon_stable (name : string; signal sig : in std_logic; signal qualifier : in std_logic) is
    constant idx : natural := g_mon.find(name);
    variable t0  : time;
  begin
    loop
      if qualifier /= '1' then
        wait until qualifier = '1';
      end if;
      t0 := now;
      loop
        wait on sig, qualifier;
        if qualifier /= '1' then
          if p_live(idx) then
            null;
          end if;
          exit;
        elsif sig'event then
          if p_live(idx) then
            p_trip(idx, name, "stable", "signal changed while qualified (qualifier since " & f_t(t0) & ")");
          end if;
          wait until qualifier /= '1';
          exit;
        end if;
      end loop;
    end loop;
  end procedure tbf_mon_stable;

  procedure tbf_mon_pulse_width (name : string; signal sig : in std_logic; t_min : time; t_max : time) is
    constant idx : natural := g_mon.find(name);
    variable t0  : time;
  begin
    loop
      wait until rising_edge(sig);
      t0 := now;
      wait until falling_edge(sig) for t_max;
      if falling_edge(sig) then
        if p_live(idx) and now - t0 < t_min then
          p_trip(idx, name, "pulse_width", "pulse " & f_t(now - t0) & " is shorter than " & f_t(t_min)
            & " (rise at " & f_t(t0) & ")");
        end if;
      else
        if p_live(idx) then
          p_trip(idx, name, "pulse_width", "pulse longer than " & f_t(t_max) & " (rise at " & f_t(t0) & ")");
        end if;
        wait until falling_edge(sig);
      end if;
    end loop;
  end procedure tbf_mon_pulse_width;


  procedure tbf_mon_window_pipe (
    name : string; signal clk : in std_logic;
    signal trigger : in std_logic; signal response : in std_logic;
    min_cycles : natural; max_cycles : positive;
    depth : positive := 8
  ) is
    constant idx : natural := g_mon.find(name);
    type t_cyc is array (0 to c_tbf_mon_pipe_max - 1) of natural;
    type t_t0  is array (0 to c_tbf_mon_pipe_max - 1) of time;
    variable n    : natural := 0;
    variable cyc  : t_cyc;
    variable t0   : t_t0;
  begin
    if depth > c_tbf_mon_pipe_max then
      tbf_fail("tbf_mon_window_pipe depth exceeds c_tbf_mon_pipe_max");
      wait;
    end if;
    loop
      wait until rising_edge(clk) or rising_edge(trigger) or rising_edge(response);
      if rising_edge(clk) then
        for i in 0 to n - 1 loop
          cyc(i) := cyc(i) + 1;
        end loop;
        if n > 0 and cyc(0) >= max_cycles then
          -- Deadline on this clk edge: response must already be '1'.
          if response /= '1' then
            if p_live(idx) then
              p_trip(idx, name, "window_pipe", "'response' not seen within " & integer'image(max_cycles)
                & " cycles of 'trigger' (trigger at " & f_t(t0(0)) & ")", max_cycles);
            end if;
            for i in 0 to n - 2 loop
              cyc(i) := cyc(i + 1);
              t0(i) := t0(i + 1);
            end loop;
            n := n - 1;
          end if;
        end if;
      end if;
      if rising_edge(response) or (rising_edge(clk) and n > 0 and response = '1' and cyc(0) >= min_cycles) then
        -- Pop on a rising response, or on the clk edge where response is already high
        -- and the oldest entry has reached min_cycles (clocked protocol).
        if rising_edge(response) or (rising_edge(clk) and response = '1' and n > 0) then
          if n > 0 and (rising_edge(response) or cyc(0) >= min_cycles) then
            if p_live(idx) and cyc(0) < min_cycles then
              p_trip(idx, name, "window_pipe", "'response' after " & integer'image(cyc(0))
                & " cycles, earlier than " & integer'image(min_cycles)
                & " (trigger at " & f_t(t0(0)) & ")", cyc(0));
            end if;
            if n > 0 then
              for i in 0 to n - 2 loop
                cyc(i) := cyc(i + 1);
                t0(i) := t0(i + 1);
              end loop;
              n := n - 1;
            end if;
          end if;
        end if;
      end if;
      if rising_edge(trigger) then
        if g_mon.armed(idx) then
          if n >= depth then
            if p_live(idx) then
              p_trip(idx, name, "window_pipe", "in-flight FIFO full (depth " & integer'image(depth) & ")");
            end if;
          else
            cyc(n) := 0;
            t0(n) := now;
            n := n + 1;
          end if;
        end if;
      end if;
    end loop;
  end procedure tbf_mon_window_pipe;

  procedure tbf_mon_window_pipe (
    name : string;
    signal trigger : in std_logic; signal response : in std_logic;
    t_min : time; t_max : time;
    depth : positive := 8
  ) is
    constant idx : natural := g_mon.find(name);
    type t_t0 is array (0 to c_tbf_mon_pipe_max - 1) of time;
    variable n      : natural := 0;
    variable t0     : t_t0;
    variable remain : time;
    variable popped : boolean;
  begin
    if depth > c_tbf_mon_pipe_max then
      tbf_fail("tbf_mon_window_pipe depth exceeds c_tbf_mon_pipe_max");
      wait;
    end if;
    loop
      if n = 0 then
        wait until rising_edge(trigger) or rising_edge(response);
      else
        remain := (t0(0) + t_max) - now;
        if remain < 0 ns then
          remain := 0 ns;
        end if;
        wait until rising_edge(trigger) or rising_edge(response) for remain;
      end if;
      popped := false;
      if n > 0 and now >= t0(0) + t_max and not rising_edge(response) then
        if p_live(idx) then
          p_trip(idx, name, "window_pipe", "'response' not seen within " & f_t(t_max)
            & " of 'trigger' (trigger at " & f_t(t0(0)) & ")");
        end if;
        for i in 0 to n - 2 loop
          t0(i) := t0(i + 1);
        end loop;
        n := n - 1;
        popped := true;
      end if;
      if rising_edge(response) and not popped then
        if n = 0 then
          null;
        else
          if p_live(idx) and now - t0(0) < t_min then
            p_trip(idx, name, "window_pipe", "'response' " & f_t(now - t0(0))
              & " after 'trigger', earlier than " & f_t(t_min)
              & " (trigger at " & f_t(t0(0)) & ")");
          end if;
          for i in 0 to n - 2 loop
            t0(i) := t0(i + 1);
          end loop;
          n := n - 1;
        end if;
      end if;
      if rising_edge(trigger) then
        if g_mon.armed(idx) then
          if n >= depth then
            if p_live(idx) then
              p_trip(idx, name, "window_pipe", "in-flight FIFO full (depth " & integer'image(depth) & ")");
            end if;
          else
            t0(n) := now;
            n := n + 1;
          end if;
        end if;
      end if;
    end loop;
  end procedure tbf_mon_window_pipe;

  procedure tbf_mon_quiet_window (
    name : string; signal trigger : in std_logic; signal sig : in std_logic; t_quiet : time
  ) is
    constant idx : natural := g_mon.find(name);
    variable start : std_logic;
    variable t0    : time;
  begin
    loop
      wait until rising_edge(trigger);
      if g_mon.armed(idx) then
        start := sig;
        t0 := now;
        wait on sig for t_quiet;
        if p_live(idx) and sig /= start and now - t0 < t_quiet then
          p_trip(idx, name, "quiet_window", "sig changed during quiet window (trigger at " & f_t(t0) & ")");
        end if;
      end if;
    end loop;
  end procedure tbf_mon_quiet_window;

  procedure tbf_mon_quiet_window (
    name : string; signal trigger : in std_logic; signal sig : in std_logic_vector; t_quiet : time
  ) is
    constant idx : natural := g_mon.find(name);
    variable start : std_logic_vector(sig'range);
    variable t0    : time;
  begin
    loop
      wait until rising_edge(trigger);
      if g_mon.armed(idx) then
        start := sig;
        t0 := now;
        wait on sig for t_quiet;
        if p_live(idx) and sig /= start and now - t0 < t_quiet then
          p_trip(idx, name, "quiet_window", "sig changed during quiet window (trigger at " & f_t(t0) & ")");
        end if;
      end if;
    end loop;
  end procedure tbf_mon_quiet_window;

  procedure tbf_mon_glitch (
    name : string; signal sig : in std_logic; min_width : time := 0 ns; check_delta : boolean := true
  ) is
    constant idx : natural := g_mon.find(name);
    variable prev         : std_logic := sig;
    variable cur          : std_logic;
    variable t0           : time;
    variable delta_glitch : boolean;
    variable delta_cnt    : natural;
    variable rem_t        : time;
    variable ok_drop      : boolean;
  begin
    prev := sig;
    loop
      wait on sig;
      next when sig = prev;
      cur := sig;
      t0 := now;
      delta_glitch := false;
      delta_cnt := 0;
      if check_delta then
        for d in 1 to 16 loop
          wait for 0 ns;
          if sig /= cur then
            delta_glitch := true;
            delta_cnt := d;
            cur := sig;
          end if;
        end loop;
      end if;
      if delta_glitch then
        if p_live(idx) then
          p_trip(idx, name, "glitch",
            "delta-cycle glitch (0 ns, " & integer'image(delta_cnt) & " deltas) at " & f_t(t0));
        end if;
      elsif min_width > 0 ns then
        ok_drop := true;
        rem_t := min_width;
        loop
          wait on sig for rem_t;
          if now >= t0 + min_width then
            if sig /= cur and (now - t0) < min_width then
              ok_drop := false;
            end if;
            exit;
          end if;
          if sig /= cur then
            ok_drop := false;
            exit;
          end if;
          rem_t := (t0 + min_width) - now;
        end loop;
        if not ok_drop then
          if p_live(idx) then
            p_trip(idx, name, "glitch",
              "pulse width " & f_t(now - t0) & " shorter than " & f_t(min_width)
              & " (started at " & f_t(t0) & ")");
          end if;
        elsif p_live(idx) then
          null;
        end if;
      elsif p_live(idx) then
        null;
      end if;
      prev := sig;
    end loop;
  end procedure tbf_mon_glitch;

  procedure tbf_mon_glitch (
    name : string; signal sig : in std_logic_vector; min_width : time := 0 ns; check_delta : boolean := true
  ) is
    constant idx : natural := g_mon.find(name);
    variable prev         : std_logic_vector(sig'range) := sig;
    variable cur          : std_logic_vector(sig'range);
    variable t0           : time;
    variable delta_glitch : boolean;
    variable delta_cnt    : natural;
    variable rem_t        : time;
    variable ok_drop      : boolean;
  begin
    prev := sig;
    loop
      wait on sig;
      next when sig = prev;
      cur := sig;
      t0 := now;
      delta_glitch := false;
      delta_cnt := 0;
      if check_delta then
        for d in 1 to 16 loop
          wait for 0 ns;
          if sig /= cur then
            delta_glitch := true;
            delta_cnt := d;
            cur := sig;
          end if;
        end loop;
      end if;
      if delta_glitch then
        if p_live(idx) then
          p_trip(idx, name, "glitch",
            "delta-cycle glitch (0 ns, " & integer'image(delta_cnt) & " deltas) at " & f_t(t0));
        end if;
      elsif min_width > 0 ns then
        ok_drop := true;
        rem_t := min_width;
        loop
          wait on sig for rem_t;
          if now >= t0 + min_width then
            if sig /= cur and (now - t0) < min_width then
              ok_drop := false;
            end if;
            exit;
          end if;
          if sig /= cur then
            ok_drop := false;
            exit;
          end if;
          rem_t := (t0 + min_width) - now;
        end loop;
        if not ok_drop then
          if p_live(idx) then
            p_trip(idx, name, "glitch",
              "pulse width " & f_t(now - t0) & " shorter than " & f_t(min_width)
              & " (started at " & f_t(t0) & ")");
          end if;
        elsif p_live(idx) then
          null;
        end if;
      elsif p_live(idx) then
        null;
      end if;
      prev := sig;
    end loop;
  end procedure tbf_mon_glitch;

  function f_hex_digit (n : natural; upper : boolean) return character is
    constant lo : string(1 to 16) := "0123456789abcdef";
    constant up : string(1 to 16) := "0123456789ABCDEF";
  begin
    if upper then
      return up(n + 1);
    end if;
    return lo(n + 1);
  end function f_hex_digit;

  -- Little-endian zero-padded bytes, same normalisation as sig_fold.
  function f_probe_hex (probe : std_logic_vector) return string is
    constant nb : positive := sig_nbytes(probe'length);
    variable p : std_logic_vector(probe'length - 1 downto 0) := probe;
    variable v : std_logic_vector(8 * nb - 1 downto 0) := (others => '0');
    variable s : string(1 to 2 * nb);
    variable nib : natural;
  begin
    for i in v'range loop
      if i < p'length then
        v(i) := p(i);
      end if;
    end loop;
    for i in 0 to nb - 1 loop
      nib := to_integer(unsigned(v(8 * i + 7 downto 8 * i + 4)));
      s(2 * i + 1) := f_hex_digit(nib, false);
      nib := to_integer(unsigned(v(8 * i + 3 downto 8 * i)));
      s(2 * i + 2) := f_hex_digit(nib, false);
    end loop;
    return s;
  end function f_probe_hex;

  function f_sig_hex (crc : std_logic_vector(31 downto 0)) return string is
    variable fin : std_logic_vector(31 downto 0);
    variable s : string(1 to 8);
    variable nib : natural;
  begin
    fin := sig_final(crc);
    for i in 0 to 7 loop
      nib := to_integer(unsigned(fin(31 - 4 * i downto 28 - 4 * i)));
      s(i + 1) := f_hex_digit(nib, true);
    end loop;
    return s;
  end function f_sig_hex;

  impure function f_ns_cap return natural is
    variable t : time;
  begin
    t := now;
    if t > 2_147_483_647 ns then
      return 2_147_483_647;
    end if;
    return integer(t / 1 ns);
  end function f_ns_cap;

  procedure tbf_mon_sig (
    name : string; signal clk : in std_logic; signal en : in std_logic;
    signal probe : in std_logic_vector; win : positive; skip : natural; stop : integer
  ) is
    constant idx : natural := g_mon.find(name);
    file f : text;
    variable status : file_open_status;
    variable j : natural := 0;
    variable crc : std_logic_vector(31 downto 0) := c_SIG_INIT;
    variable n_in : natural := 0;
    variable beat0 : natural := 0;
    variable t0 : natural := 0;
    variable k_count : natural := 0;
    variable k_stop : natural := 0;
    variable l : line;
    variable nb : positive;
  begin
    file_open(status, f, "tbf_sig_" & name & ".log", write_mode);
    if status /= open_ok then
      report "tbf_mon_sig " & name & ": cannot open tbf_sig_" & name & ".log" severity failure;
      wait;
    end if;
    loop
      wait until rising_edge(clk);
      if en = '1' then
        nb := sig_nbytes(probe'length);
        write(l, string'("j="));
        write(l, integer'image(j));
        write(l, string'(" t_ns="));
        write(l, integer'image(f_ns_cap));
        write(l, string'(" hex="));
        write(l, f_probe_hex(probe));
        writeline(f, l);
        if stop >= 0 and j = stop then
          if stop >= skip then
            k_stop := (stop - skip) / win;
          else
            k_stop := 0;
          end if;
          p_trip(idx, name, "sig", "lockstep divergence at beat " & integer'image(stop)
            & " (window " & integer'image(k_stop) & ")");
        end if;
        if j >= skip then
          if n_in = 0 then
            beat0 := j;
            t0 := f_ns_cap;
          end if;
          crc := sig_fold(crc, probe, nb);
          n_in := n_in + 1;
          if n_in = win then
            report "TBF SIG name=" & name & " win=" & integer'image(k_count) & " sig=" & f_sig_hex(crc)
              & " beat0=" & integer'image(beat0) & " t_ns=" & integer'image(t0);
            k_count := k_count + 1;
            crc := c_SIG_INIT;
            n_in := 0;
          end if;
        end if;
        if p_live(idx) then
          null;
        end if;
        j := j + 1;
      end if;
    end loop;
  end procedure tbf_mon_sig;

  -- '0'/'L' and '1'/'H' are driven levels. Anything else (X, U, Z, W, -) is not.
  function f_norm (s : std_ulogic) return std_ulogic is
  begin
    case s is
      when '0' | 'L' => return '0';
      when '1' | 'H' => return '1';
      when others => return s;
    end case;
  end function f_norm;

  function f_bad (s : std_ulogic) return boolean is
  begin
    case s is
      when '0' | '1' | 'L' | 'H' => return false;
      when others => return true;
    end case;
  end function f_bad;

  function f_bad (s : std_logic_vector) return boolean is
  begin
    for i in s'range loop
      if f_bad(s(i)) then
        return true;
      end if;
    end loop;
    return false;
  end function f_bad;

  function f_high (s : std_ulogic) return boolean is
  begin
    case s is
      when '1' | 'H' => return true;
      when others => return false;
    end case;
  end function f_high;

  function f_changed (a : std_ulogic; b : std_ulogic) return boolean is
  begin
    return std_ulogic'pos(f_norm(a)) /= std_ulogic'pos(f_norm(b));
  end function f_changed;

  function f_changed (a : std_logic_vector; b : std_logic_vector) return boolean is
    alias aa : std_logic_vector(a'length - 1 downto 0) is a;
    alias bb : std_logic_vector(b'length - 1 downto 0) is b;
  begin
    if a'length /= b'length then
      return true;
    end if;
    for i in aa'range loop
      if f_changed(aa(i), bb(i)) then
        return true;
      end if;
    end loop;
    return false;
  end function f_changed;

  procedure tbf_mon_wb (
    name : string; signal clk : in std_logic;
    signal cyc : in std_logic; signal stb : in std_logic; signal we : in std_logic;
    signal addr : in std_logic_vector; signal wdata : in std_logic_vector;
    signal sel : in std_logic_vector; signal ack : in std_logic;
    timeout : positive := 64
  ) is
    constant idx : natural := g_mon.find(name);
    variable held   : boolean := false;
    variable h_we   : std_logic := '0';
    variable h_addr : std_logic_vector(addr'range);
    variable h_data : std_logic_vector(wdata'range);
    variable h_sel  : std_logic_vector(sel'range);
    variable stall  : natural := 0;
    variable t_hold : time := 0 ns;
  begin
    loop
      wait until rising_edge(clk);
      if not p_live(idx) then
        held := false;
        stall := 0;
      elsif f_bad(cyc) then
        p_trip(idx, name, "x", "cyc is X or U");
        held := false;
        stall := 0;
      elsif f_bad(stb) then
        p_trip(idx, name, "x", "stb is X or U");
        held := false;
        stall := 0;
      elsif f_bad(we) then
        p_trip(idx, name, "x", "we is X or U");
        held := false;
        stall := 0;
      elsif f_bad(ack) then
        p_trip(idx, name, "x", "ack is X or U");
        held := false;
        stall := 0;
      elsif f_high(stb) and f_bad(sel) then
        p_trip(idx, name, "x", "sel is X or U while stb is '1'");
        held := false;
        stall := 0;
      elsif f_high(stb) and not f_high(cyc) then
        p_trip(idx, name, "handshake", "stb is '1' while cyc is not '1'");
        held := false;
        stall := 0;
      elsif f_high(ack) and not f_high(cyc) then
        p_trip(idx, name, "handshake", "ack is '1' while cyc is not '1'");
        held := false;
        stall := 0;
      elsif f_high(stb) and f_high(cyc) and not f_high(ack) then
        if held and (f_changed(we, h_we) or f_changed(addr, h_addr)
                     or f_changed(wdata, h_data) or f_changed(sel, h_sel)) then
          p_trip(idx, name, "handshake", "request changed while stb held without ack");
          stall := 1;
          t_hold := now;
        else
          stall := stall + 1;
          if stall = 1 then
            t_hold := now;
          end if;
          if stall = timeout then
            p_trip(idx, name, "timeout", "'ack' not seen within " & integer'image(timeout)
              & " cycles of a held stb (stb at " & f_t(t_hold) & ")", timeout);
          end if;
        end if;
        h_we := we;
        h_addr := addr;
        h_data := wdata;
        h_sel := sel;
        held := true;
      else
        stall := 0;
        held := false;
      end if;
    end loop;
  end procedure tbf_mon_wb;

  procedure tbf_mon_wb (
    name : string; signal clk : in std_logic;
    signal m2s : in t_tbf_wb_m2s; signal s2m : in t_tbf_wb_s2m;
    timeout : positive := 64
  ) is
  begin
    tbf_mon_wb(name, clk, m2s.cyc, m2s.stb, m2s.we, m2s.addr, m2s.wdata, m2s.sel, s2m.ack, timeout);
  end procedure tbf_mon_wb;

  procedure tbf_mon_axil (
    name : string; signal clk : in std_logic;
    signal awvalid : in std_logic; signal awready : in std_logic;
    signal awaddr : in std_logic_vector; signal awprot : in std_logic_vector;
    signal wvalid : in std_logic; signal wready : in std_logic;
    signal wdata : in std_logic_vector; signal wstrb : in std_logic_vector;
    signal bvalid : in std_logic; signal bready : in std_logic;
    signal bresp : in std_logic_vector;
    signal arvalid : in std_logic; signal arready : in std_logic;
    signal araddr : in std_logic_vector; signal arprot : in std_logic_vector;
    signal rvalid : in std_logic; signal rready : in std_logic;
    signal rdata : in std_logic_vector; signal rresp : in std_logic_vector;
    timeout : positive := 64
  ) is
    constant idx : natural := g_mon.find(name);
    variable hit : boolean := false;
    variable aw_held : boolean := false;
    variable w_held  : boolean := false;
    variable b_held  : boolean := false;
    variable ar_held : boolean := false;
    variable r_held  : boolean := false;
    variable aw_stall : natural := 0;
    variable w_stall  : natural := 0;
    variable b_stall  : natural := 0;
    variable ar_stall : natural := 0;
    variable r_stall  : natural := 0;
    variable aw_t0 : time := 0 ns;
    variable w_t0  : time := 0 ns;
    variable b_t0  : time := 0 ns;
    variable ar_t0 : time := 0 ns;
    variable r_t0  : time := 0 ns;
    variable aw_hprot : std_logic_vector(awprot'range);
    variable aw_haddr : std_logic_vector(awaddr'range);
    variable w_hstrb  : std_logic_vector(wstrb'range);
    variable w_hdata  : std_logic_vector(wdata'range);
    variable b_hresp  : std_logic_vector(bresp'range);
    variable b_hdup   : std_logic_vector(bresp'range);
    variable ar_hprot : std_logic_vector(arprot'range);
    variable ar_haddr : std_logic_vector(araddr'range);
    variable r_hresp  : std_logic_vector(rresp'range);
    variable r_hdata  : std_logic_vector(rdata'range);

    procedure p_clear is
    begin
      aw_held := false; w_held := false; b_held := false; ar_held := false; r_held := false;
      aw_stall := 0; w_stall := 0; b_stall := 0; ar_stall := 0; r_stall := 0;
    end procedure p_clear;

    -- One AXI channel. ctrl is the qualifier checked for X/U while valid is
    -- high (prot, strb or resp). data is the payload watched for stability
    -- only (addr or wdata/rdata). Both must stay put while valid is held
    -- with ready low, and valid itself must stay high until ready.
    procedure p_chan (
      vlabel : string; rlabel : string; clabel : string;
      signal valid : in std_logic; signal ready : in std_logic;
      signal ctrl : in std_logic_vector; signal data : in std_logic_vector;
      variable held : inout boolean;
      variable hctrl : inout std_logic_vector; variable hdata : inout std_logic_vector;
      variable stall : inout natural; variable t0 : inout time
    ) is
    begin
      if hit then
        return;
      elsif f_bad(valid) then
        p_trip(idx, name, "x", vlabel & " is X or U");
        hit := true;
        held := false;
        stall := 0;
      elsif f_bad(ready) then
        p_trip(idx, name, "x", rlabel & " is X or U");
        hit := true;
        held := false;
        stall := 0;
      elsif f_high(valid) and f_bad(ctrl) then
        p_trip(idx, name, "x", clabel & " is X or U while " & vlabel & " is '1'");
        hit := true;
        held := false;
        stall := 0;
      elsif held then
        if not f_high(valid) then
          p_trip(idx, name, "handshake", vlabel & " dropped before " & rlabel);
          hit := true;
          held := false;
          stall := 0;
        elsif f_changed(ctrl, hctrl) or f_changed(data, hdata) then
          p_trip(idx, name, "handshake", "payload changed while " & vlabel
            & " held without " & rlabel);
          hit := true;
          stall := 1;
          t0 := now;
          hctrl := ctrl;
          hdata := data;
        elsif not f_high(ready) then
          stall := stall + 1;
          if stall = timeout then
            p_trip(idx, name, "timeout", "'" & rlabel & "' not seen within "
              & integer'image(timeout) & " cycles of a held " & vlabel
              & " (" & vlabel & " at " & f_t(t0) & ")", timeout);
            hit := true;
          end if;
          hctrl := ctrl;
          hdata := data;
        else
          held := false;
          stall := 0;
        end if;
      elsif f_high(valid) and not f_high(ready) then
        held := true;
        stall := 1;
        t0 := now;
        hctrl := ctrl;
        hdata := data;
        if stall = timeout then
          p_trip(idx, name, "timeout", "'" & rlabel & "' not seen within "
            & integer'image(timeout) & " cycles of a held " & vlabel
            & " (" & vlabel & " at " & f_t(t0) & ")", timeout);
          hit := true;
        end if;
      else
        held := false;
        stall := 0;
      end if;
    end procedure p_chan;
  begin
    loop
      wait until rising_edge(clk);
      hit := false;
      if not p_live(idx) then
        p_clear;
      else
        p_chan("awvalid", "awready", "awprot", awvalid, awready, awprot, awaddr,
          aw_held, aw_hprot, aw_haddr, aw_stall, aw_t0);
        p_chan("wvalid", "wready", "wstrb", wvalid, wready, wstrb, wdata,
          w_held, w_hstrb, w_hdata, w_stall, w_t0);
        p_chan("bvalid", "bready", "bresp", bvalid, bready, bresp, bresp,
          b_held, b_hresp, b_hdup, b_stall, b_t0);
        p_chan("arvalid", "arready", "arprot", arvalid, arready, arprot, araddr,
          ar_held, ar_hprot, ar_haddr, ar_stall, ar_t0);
        p_chan("rvalid", "rready", "rresp", rvalid, rready, rresp, rdata,
          r_held, r_hresp, r_hdata, r_stall, r_t0);
      end if;
    end loop;
  end procedure tbf_mon_axil;

  procedure tbf_mon_axil (
    name : string; signal clk : in std_logic;
    signal m2s : in t_tbf_axil_m2s; signal s2m : in t_tbf_axil_s2m;
    timeout : positive := 64
  ) is
  begin
    tbf_mon_axil(name, clk,
      m2s.awvalid, s2m.awready, m2s.awaddr, m2s.awprot,
      m2s.wvalid, s2m.wready, m2s.wdata, m2s.wstrb,
      s2m.bvalid, m2s.bready, s2m.bresp,
      m2s.arvalid, s2m.arready, m2s.araddr, m2s.arprot,
      s2m.rvalid, m2s.rready, s2m.rdata, s2m.rresp,
      timeout);
  end procedure tbf_mon_axil;

  procedure tbf_mon_axis (
    name : string; signal clk : in std_logic;
    signal tvalid : in std_logic; signal tready : in std_logic;
    signal tdata : in std_logic_vector; signal tlast : in std_logic;
    timeout : positive := 64
  ) is
    constant idx : natural := g_mon.find(name);
    variable held   : boolean := false;
    variable h_data : std_logic_vector(tdata'range);
    variable h_last : std_logic := '0';
    variable stall  : natural := 0;
    variable t0     : time := 0 ns;
  begin
    loop
      wait until rising_edge(clk);
      if not p_live(idx) then
        held := false;
        stall := 0;
      elsif f_bad(tvalid) then
        p_trip(idx, name, "x", "tvalid is X or U");
        held := false;
        stall := 0;
      elsif f_bad(tready) then
        p_trip(idx, name, "x", "tready is X or U");
        held := false;
        stall := 0;
      elsif f_high(tvalid) and f_bad(tlast) then
        p_trip(idx, name, "x", "tlast is X or U while tvalid is '1'");
        held := false;
        stall := 0;
      elsif held then
        if not f_high(tvalid) then
          p_trip(idx, name, "handshake", "tvalid dropped before tready");
          held := false;
          stall := 0;
        elsif f_changed(tdata, h_data) or f_changed(tlast, h_last) then
          if f_changed(tdata, h_data) and f_changed(tlast, h_last) then
            p_trip(idx, name, "handshake",
              "tdata and tlast changed while tvalid held without tready");
          elsif f_changed(tdata, h_data) then
            p_trip(idx, name, "handshake",
              "tdata changed while tvalid held without tready");
          else
            p_trip(idx, name, "handshake",
              "tlast changed while tvalid held without tready");
          end if;
          stall := 1;
          t0 := now;
          h_data := tdata;
          h_last := tlast;
        elsif not f_high(tready) then
          stall := stall + 1;
          if stall = timeout then
            p_trip(idx, name, "timeout", "'tready' not seen within " & integer'image(timeout)
              & " cycles of a held tvalid (tvalid at " & f_t(t0) & ")", timeout);
          end if;
          h_data := tdata;
          h_last := tlast;
        else
          held := false;
          stall := 0;
        end if;
      elsif f_high(tvalid) and not f_high(tready) then
        held := true;
        stall := 1;
        t0 := now;
        h_data := tdata;
        h_last := tlast;
        if stall = timeout then
          p_trip(idx, name, "timeout", "'tready' not seen within " & integer'image(timeout)
            & " cycles of a held tvalid (tvalid at " & f_t(t0) & ")", timeout);
        end if;
      else
        held := false;
        stall := 0;
      end if;
    end loop;
  end procedure tbf_mon_axis;

end package body tbf_mon_pkg;
