--------------------------------------------------------------------------------
-- tbf_ep_pkg.vhd
-- Endpoint contract for tbf-flow (library tbf). An endpoint is one or more
-- concurrent procedure calls (see tbf_ep_*_pkg) that share an endpoint name
-- (24 characters kept). The contract has three parts:
--   take_cmd  tbf_ep_pending / tbf_ep_take: the endpoint pulls its next command
--             line from a per-endpoint FIFO. A command line is plain text:
--             "<op> <arg> <arg> ..." with decimal or 0x.. integers and hex
--             byte strings. tbf_ep_token / tbf_ep_int / tbf_ep_bytes parse it.
--   drive     the endpoint drives or samples its pins (its own package).
--   post_evt  tbf_ep_post(name, kind, value) posts name.kind to tbf_evt_pkg.
-- tbf_ep_cmd enqueues a command and returns at once (non-blocking). The rig or
-- a testbench enqueues many commands on many endpoints, then waits with
-- tbf_ep_wait_idle: the endpoints then run concurrently.
-- tbf_ep_busy(name, true/false) lets an endpoint mark that it is mid command, so
-- idle means "queue empty and not busy". tbf_ep_clear_all empties every queue and
-- clears every busy flag (warm-rig reset). Analyse after tbf_evt_pkg.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

package tbf_ep_pkg is

  constant c_tbf_ep_cap : natural := 32;

  procedure tbf_ep_cmd (name : string; line : string);
  impure function tbf_ep_pending (name : string) return natural;
  impure function tbf_ep_take (name : string) return string;
  procedure tbf_ep_busy (name : string; b : boolean);
  impure function tbf_ep_is_idle (name : string) return boolean;
  impure function tbf_ep_all_idle return boolean;
  procedure tbf_ep_wait_idle (name : string; timeout : time; poll : time := 10 ns);
  procedure tbf_ep_wait_all_idle (timeout : time; poll : time := 10 ns);
  procedure tbf_ep_clear_all;

  -- Doorbell pulses. A driver writes '1' then 'Z' so concurrent kicks from
  -- several processes resolve to '1' rather than 'X'. A package procedure
  -- may not assign a package signal (IEEE 1076-2008 10.5.2.2); tbf_ep_kick
  -- / tbf_ep_done therefore take the signal as a formal. Concurrent
  -- procedure calls in an architecture pass tbf_ep_kick_sig / tbf_ep_done_sig
  -- as the actual (legal). wait_idle waits on tbf_ep_done_sig; workers may
  -- wait on tbf_ep_kick_sig. The poll parameter on wait_idle is a missed-
  -- pulse fallback, not the primary wake source.
  signal tbf_ep_kick_sig : std_logic := 'Z';
  signal tbf_ep_done_sig : std_logic := 'Z';
  procedure tbf_ep_pulse (signal s : out std_logic);
  procedure tbf_ep_kick (signal s : out std_logic);
  procedure tbf_ep_done (signal s : out std_logic);
  -- Block until this endpoint has a pending command, then return on a rising
  -- clk edge (so drivers stay synchronous). Wakes on tbf_ep_kick_sig or clk.
  procedure tbf_ep_wait_pending (name : string; signal clk : in std_logic);
  procedure tbf_ep_post (name : string; kind : string; value : integer := 0; blob_id : integer := 0);

  -- Token n (0 based, blank separated) of a command line, "" when absent.
  function tbf_ep_token (line : string; n : natural) return string;
  -- Token n as an integer: decimal, or hex with a 0x prefix. dflt when absent.
  impure function tbf_ep_int (line : string; n : natural; dflt : integer := 0) return integer;
  -- Parse a 64-bit time duration string ("100ms", "1.5us", "5s", or bare ns integer).
  impure function tbf_parse_time_str (tok : string; dflt : time := 0 ns) return time;
  -- Token n as a 64-bit time duration; dflt when absent.
  impure function tbf_ep_time (line : string; n : natural; dflt : time := 0 ns) return time;
  -- Token n as hex bytes, first pair is the leftmost byte. Empty token gives a null vector.
  impure function tbf_ep_bytes (line : string; n : natural) return std_logic_vector;
  -- Inverse of tbf_ep_bytes: lower-case hex string of v (v'length multiple of 4).
  function tbf_ep_hex (v : std_logic_vector) return string;

end package tbf_ep_pkg;

library ieee;
use ieee.numeric_std.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;

package body tbf_ep_pkg is

  constant c_Name : natural := 24;

  type t_ep is protected
    impure function find (name : string) return natural;
    procedure push (idx : natural; line : string);
    impure function size (idx : natural) return natural;
    impure function take (idx : natural) return string;
    procedure set_busy (idx : natural; b : boolean);
    impure function busy (idx : natural) return boolean;
    impure function count return natural;
    procedure clear_all;
  end protected t_ep;

  type t_ep is protected body
    type t_str_acc is access string;
    type t_node;
    type t_node_ptr is access t_node;
    type t_node is record
      val : t_str_acc;
      nxt : t_node_ptr;
    end record;
    type t_names is array (0 to c_tbf_ep_cap - 1) of string(1 to c_Name);
    type t_nat is array (0 to c_tbf_ep_cap - 1) of natural;
    type t_bool is array (0 to c_tbf_ep_cap - 1) of boolean;
    type t_head is array (0 to c_tbf_ep_cap - 1) of t_node_ptr;

    variable v_names : t_names;
    variable v_len   : t_nat := (others => 0);
    variable v_size  : t_nat := (others => 0);
    variable v_busy  : t_bool := (others => false);
    variable v_head  : t_head := (others => null);
    variable v_tail  : t_head := (others => null);
    variable v_n     : natural := 0;

    impure function find (name : string) return natural is
      variable k   : natural;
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
      if v_n >= c_tbf_ep_cap then
        report "tbf_ep_pkg: endpoint registry full (" & integer'image(c_tbf_ep_cap) & ")" severity failure;
        return 0;
      end if;
      v_names(v_n) := key;
      v_len(v_n) := k;
      v_n := v_n + 1;
      return v_n - 1;
    end function find;

    procedure push (idx : natural; line : string) is
      variable n : t_node_ptr;
    begin
      n := new t_node;
      n.val := new string'(line);
      n.nxt := null;
      if v_tail(idx) = null then
        v_head(idx) := n;
      else
        v_tail(idx).nxt := n;
      end if;
      v_tail(idx) := n;
      v_size(idx) := v_size(idx) + 1;
    end procedure push;

    impure function size (idx : natural) return natural is
    begin
      return v_size(idx);
    end function size;

    -- Precondition: the queue is not empty.
    impure function f_take (idx : natural) return string is
      variable n : t_node_ptr := v_head(idx);
      variable r : string(1 to n.val'length);
    begin
      r := n.val.all;
      v_head(idx) := n.nxt;
      if v_head(idx) = null then
        v_tail(idx) := null;
      end if;
      v_size(idx) := v_size(idx) - 1;
      deallocate(n.val);
      deallocate(n);
      return r;
    end function f_take;

    impure function take (idx : natural) return string is
    begin
      if v_head(idx) = null then
        return "";
      end if;
      return f_take(idx);
    end function take;

    procedure set_busy (idx : natural; b : boolean) is
    begin
      v_busy(idx) := b;
    end procedure set_busy;

    impure function busy (idx : natural) return boolean is
    begin
      return v_busy(idx);
    end function busy;

    impure function count return natural is
    begin
      return v_n;
    end function count;

    procedure clear_all is
      variable n : t_node_ptr;
    begin
      for i in 0 to v_n - 1 loop
        while v_head(i) /= null loop
          n := v_head(i);
          v_head(i) := n.nxt;
          deallocate(n.val);
          deallocate(n);
        end loop;
        v_tail(i) := null;
        v_size(i) := 0;
        v_busy(i) := false;
      end loop;
    end procedure clear_all;
  end protected body t_ep;

  shared variable g_ep : t_ep;

  procedure tbf_ep_pulse (signal s : out std_logic) is
  begin
    s <= '1', 'Z' after 1 ps;
  end procedure tbf_ep_pulse;

  procedure tbf_ep_kick (signal s : out std_logic) is
  begin
    tbf_ep_pulse(s);
  end procedure tbf_ep_kick;

  procedure tbf_ep_done (signal s : out std_logic) is
  begin
    tbf_ep_pulse(s);
  end procedure tbf_ep_done;

  procedure tbf_ep_cmd (name : string; line : string) is
  begin
    g_ep.push(g_ep.find(name), line);
  end procedure tbf_ep_cmd;

  impure function tbf_ep_pending (name : string) return natural is
  begin
    return g_ep.size(g_ep.find(name));
  end function tbf_ep_pending;

  impure function tbf_ep_take (name : string) return string is
  begin
    return g_ep.take(g_ep.find(name));
  end function tbf_ep_take;

  procedure tbf_ep_busy (name : string; b : boolean) is
  begin
    g_ep.set_busy(g_ep.find(name), b);
  end procedure tbf_ep_busy;

  impure function tbf_ep_is_idle (name : string) return boolean is
    constant idx : natural := g_ep.find(name);
  begin
    return g_ep.size(idx) = 0 and not g_ep.busy(idx);
  end function tbf_ep_is_idle;

  impure function tbf_ep_all_idle return boolean is
  begin
    for i in 0 to g_ep.count - 1 loop
      if g_ep.size(i) /= 0 or g_ep.busy(i) then
        return false;
      end if;
    end loop;
    return true;
  end function tbf_ep_all_idle;

  procedure tbf_ep_wait_idle (name : string; timeout : time; poll : time := 10 ns) is
    constant t_end : time := now + timeout;
    variable slice : time;
  begin
    while not tbf_ep_is_idle(name) loop
      if now >= t_end then
        tbf_fail("endpoint " & name & " not idle after " & tbf_str(timeout) & " ns");
        return;
      end if;
      slice := t_end - now;
      if poll > 0 ns and poll < slice then
        slice := poll;
      end if;
      wait until tbf_ep_done_sig = '1' for slice;
    end loop;
  end procedure tbf_ep_wait_idle;

  procedure tbf_ep_wait_all_idle (timeout : time; poll : time := 10 ns) is
    constant t_end : time := now + timeout;
    variable slice : time;
  begin
    while not tbf_ep_all_idle loop
      if now >= t_end then
        tbf_fail("endpoints not idle after " & tbf_str(timeout) & " ns");
        return;
      end if;
      slice := t_end - now;
      if poll > 0 ns and poll < slice then
        slice := poll;
      end if;
      wait until tbf_ep_done_sig = '1' for slice;
    end loop;
  end procedure tbf_ep_wait_all_idle;

  procedure tbf_ep_wait_pending (name : string; signal clk : in std_logic) is
  begin
    loop
      if tbf_ep_pending(name) > 0 then
        if not rising_edge(clk) then
          wait until rising_edge(clk);
        end if;
        return;
      end if;
      wait until rising_edge(clk) or tbf_ep_kick_sig = '1';
    end loop;
  end procedure tbf_ep_wait_pending;

  procedure tbf_ep_clear_all is
  begin
    g_ep.clear_all;
  end procedure tbf_ep_clear_all;

  procedure tbf_ep_post (name : string; kind : string; value : integer := 0; blob_id : integer := 0) is
  begin
    tbf_evt_post(name, kind, value, blob_id);
  end procedure tbf_ep_post;

  function tbf_ep_token (line : string; n : natural) return string is
    variable k     : natural := 0;
    variable i     : integer := line'left;
    variable start : integer;
  begin
    while i <= line'right loop
      while i <= line'right and (line(i) = ' ' or line(i) = ht) loop
        i := i + 1;
      end loop;
      exit when i > line'right;
      start := i;
      while i <= line'right and line(i) /= ' ' and line(i) /= ht loop
        i := i + 1;
      end loop;
      if k = n then
        return line(start to i - 1);
      end if;
      k := k + 1;
    end loop;
    return "";
  end function tbf_ep_token;

  function f_digit (c : character) return integer is
  begin
    case c is
      when '0' to '9' => return character'pos(c) - character'pos('0');
      when 'a' to 'f' => return character'pos(c) - character'pos('a') + 10;
      when 'A' to 'F' => return character'pos(c) - character'pos('A') + 10;
      when others     => return -1;
    end case;
  end function f_digit;

  impure function tbf_ep_int (line : string; n : natural; dflt : integer := 0) return integer is
    constant tok : string := tbf_ep_token(line, n);
    variable v   : integer := 0;
    variable neg : boolean := false;
    variable d   : integer;
    variable s   : integer;
  begin
    if tok'length = 0 then
      return dflt;
    end if;
    if tok'length > 2 and tok(tok'left) = '0' and (tok(tok'left + 1) = 'x' or tok(tok'left + 1) = 'X') then
      for i in tok'left + 2 to tok'right loop
        d := f_digit(tok(i));
        if d < 0 then
          tbf_fail("tbf_ep_int: bad hex token '" & tok & "'");
          return dflt;
        end if;
        v := v * 16 + d;
      end loop;
      return v;
    end if;
    s := tok'left;
    if tok(s) = '-' then
      neg := true;
      s := s + 1;
    end if;
    for i in s to tok'right loop
      d := f_digit(tok(i));
      if d < 0 or d > 9 then
        tbf_fail("tbf_ep_int: bad decimal token '" & tok & "'");
        return dflt;
      end if;
      v := v * 10 + d;
    end loop;
    if neg then
      return -v;
    end if;
    return v;
  end function tbf_ep_int;

  function f_low (c : character) return character is
  begin
    if c >= 'A' and c <= 'Z' then
      return character'val(character'pos(c) - character'pos('A') + character'pos('a'));
    end if;
    return c;
  end function f_low;

  impure function tbf_parse_time_str (tok : string; dflt : time := 0 ns) return time is
    variable s       : string(1 to tok'length);
    variable lo      : natural := 1;
    variable hi      : natural := tok'length;
    variable num_hi  : natural;
    variable unit_lo : natural;
    variable unit_t  : time := 1 ns;
    variable acc     : time := 0 ns;
    variable frac_t  : time := 0 ns;
    variable scale   : time := 1 ns;
    variable seen_pt : boolean := false;
    variable any_dig : boolean := false;
    variable d       : integer;
    variable ulen    : natural;
    variable ustr    : string(1 to 4) := "    ";
  begin
    if tok'length = 0 then
      return dflt;
    end if;
    s := tok;
    while lo <= hi and (s(lo) = ' ' or s(lo) = ht) loop
      lo := lo + 1;
    end loop;
    while hi >= lo and (s(hi) = ' ' or s(hi) = ht) loop
      hi := hi - 1;
    end loop;
    if lo > hi then
      return dflt;
    end if;
    if s(lo) = '+' then
      lo := lo + 1;
    end if;
    if lo > hi then
      tbf_fail("tbf_ep_time: bad time token '" & tok & "'");
      return dflt;
    end if;
    num_hi := lo - 1;
    while num_hi < hi loop
      exit when (s(num_hi + 1) < '0' or s(num_hi + 1) > '9') and s(num_hi + 1) /= '.';
      num_hi := num_hi + 1;
    end loop;
    if num_hi < lo then
      tbf_fail("tbf_ep_time: bad time token '" & tok & "'");
      return dflt;
    end if;
    unit_lo := num_hi + 1;
    while unit_lo <= hi and (s(unit_lo) = ' ' or s(unit_lo) = ht) loop
      unit_lo := unit_lo + 1;
    end loop;
    if unit_lo <= hi then
      ulen := hi - unit_lo + 1;
      if ulen > 4 then
        tbf_fail("tbf_ep_time: bad unit in '" & tok & "'");
        return dflt;
      end if;
      for i in 1 to ulen loop
        ustr(i) := f_low(s(unit_lo + i - 1));
      end loop;
      if ulen = 2 and ustr(1 to 2) = "fs" then
        unit_t := 1 fs;
      elsif ulen = 2 and ustr(1 to 2) = "ps" then
        unit_t := 1 ps;
      elsif ulen = 2 and ustr(1 to 2) = "ns" then
        unit_t := 1 ns;
      elsif ulen = 2 and ustr(1 to 2) = "us" then
        unit_t := 1 us;
      elsif ulen = 2 and ustr(1 to 2) = "ms" then
        unit_t := 1 ms;
      elsif (ulen = 1 and ustr(1 to 1) = "s") or (ulen = 3 and ustr(1 to 3) = "sec") then
        unit_t := 1 sec;
      else
        tbf_fail("tbf_ep_time: bad unit in '" & tok & "'");
        return dflt;
      end if;
    else
      unit_t := 1 ns;
    end if;
    scale := unit_t;
    for i in lo to num_hi loop
      if s(i) = '.' then
        if seen_pt then
          tbf_fail("tbf_ep_time: bad time token '" & tok & "'");
          return dflt;
        end if;
        seen_pt := true;
      else
        d := f_digit(s(i));
        if d < 0 or d > 9 then
          tbf_fail("tbf_ep_time: bad time token '" & tok & "'");
          return dflt;
        end if;
        any_dig := true;
        if not seen_pt then
          acc := acc * 10 + d * unit_t;
        else
          scale := scale / 10;
          frac_t := frac_t + d * scale;
        end if;
      end if;
    end loop;
    if not any_dig then
      tbf_fail("tbf_ep_time: bad time token '" & tok & "'");
      return dflt;
    end if;
    return acc + frac_t;
  end function tbf_parse_time_str;

  impure function tbf_ep_time (line : string; n : natural; dflt : time := 0 ns) return time is
    constant tok : string := tbf_ep_token(line, n);
  begin
    if tok'length = 0 then
      return dflt;
    end if;
    return tbf_parse_time_str(tok, dflt);
  end function tbf_ep_time;

  impure function tbf_ep_bytes (line : string; n : natural) return std_logic_vector is
    constant tok : string := tbf_ep_token(line, n);
    variable r   : std_logic_vector(tok'length * 4 - 1 downto 0);
    variable d   : integer;
    variable p   : natural := 0;
  begin
    for i in tok'range loop
      d := f_digit(tok(i));
      if d < 0 then
        tbf_fail("tbf_ep_bytes: bad hex token '" & tok & "'");
        d := 0;
      end if;
      r(r'left - 4 * p downto r'left - 4 * p - 3) := std_logic_vector(to_unsigned(d, 4));
      p := p + 1;
    end loop;
    return r;
  end function tbf_ep_bytes;

  function tbf_ep_hex (v : std_logic_vector) return string is
    constant hexd : string(1 to 16) := "0123456789abcdef";
    constant nib  : natural := v'length / 4;
    variable r    : string(1 to nib);
    variable x    : std_logic_vector(v'length - 1 downto 0);
    variable k    : natural;
  begin
    x := v;
    for i in 0 to nib - 1 loop
      k := to_integer(unsigned(x(x'left - 4 * i downto x'left - 4 * i - 3)));
      r(i + 1) := hexd(k + 1);
    end loop;
    return r;
  end function tbf_ep_hex;

end package body tbf_ep_pkg;
