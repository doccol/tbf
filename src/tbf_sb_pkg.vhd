--------------------------------------------------------------------------------
-- tbf_sb_pkg.vhd
-- Keyed out-of-order scoreboard for pipelined bridges, arbiters and packet
-- paths. Each key has a FIFO of expected beats. observe matches the oldest
-- outstanding beat of that key, compares through check_eq, and records
-- latency (observe time minus expect time).
--
-- `t : time := now` is two overloads. NVC rejects `now` as a default expression.
-- A caller that omits time stamps the beat at the call.
--
-- Declares `shared variable sb : t_sb_ooo;`. Registers with tbf_ctrl on init
-- so tbf_finish reports leftovers (scoreboard_drain) unless check_empty ran
-- or no_drain_at_finish was called.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

use work.tbf_ctrl_pkg.all;
use work.tbf_pkg.all;

package tbf_sb_pkg is

  type t_sb_ooo is protected
    procedure init (name : string);
    procedure clear;
    procedure expect (key : integer; data : std_logic_vector);
    procedure expect (key : integer; data : std_logic_vector; t : time);
    procedure expect (key : integer; data : integer);
    procedure expect (key : integer; data : integer; t : time);
    procedure observe (key : integer; data : std_logic_vector);
    procedure observe (key : integer; data : std_logic_vector; t : time);
    procedure observe (key : integer; data : integer);
    procedure observe (key : integer; data : integer; t : time);
    procedure check_empty (what : string := "");
    procedure no_drain_at_finish;
    procedure report_stats;
    impure function count return natural;
    impure function min_lat return time;
    impure function max_lat return time;
    impure function mean_lat return time;
    impure function outstanding return natural;
  end protected t_sb_ooo;

end package tbf_sb_pkg;

package body tbf_sb_pkg is

  type t_sb_ooo is protected body

    type t_slv_acc is access std_logic_vector;
    type t_str is access string;

    type t_exp;
    type t_exp_ptr is access t_exp;
    type t_exp is record
      data : t_slv_acc;
      t    : time;
      nxt  : t_exp_ptr;
    end record;

    type t_key;
    type t_key_ptr is access t_key;
    type t_key is record
      key  : integer;
      head : t_exp_ptr;
      tail : t_exp_ptr;
      n    : natural;
      nxt  : t_key_ptr;
    end record;

    constant c_Show : natural := 8;

    variable v_keys : t_key_ptr := null;
    variable v_name : t_str := null;
    variable v_pend : natural := 0;
    variable v_id   : natural := 0;
    variable v_live : boolean := false;
    variable v_nlat : natural := 0;
    variable v_sum  : time := 0 ns;
    variable v_min  : time := 0 ns;
    variable v_max  : time := 0 ns;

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

    procedure p_free_all is
      variable k  : t_key_ptr;
      variable kn : t_key_ptr;
      variable e  : t_exp_ptr;
      variable en : t_exp_ptr;
    begin
      k := v_keys;
      while k /= null loop
        e := k.head;
        while e /= null loop
          en := e.nxt;
          if e.data /= null then
            deallocate(e.data);
          end if;
          deallocate(e);
          e := en;
        end loop;
        kn := k.nxt;
        deallocate(k);
        k := kn;
      end loop;
      v_keys := null;
      v_pend := 0;
    end procedure p_free_all;

    procedure clear is
    begin
      p_free_all;
      if v_live then
        tbf_ctrl.sb_outstanding(v_id, 0);
      end if;
    end procedure clear;

    procedure init (name : string) is
    begin
      if v_name /= null then
        deallocate(v_name);
      end if;
      v_name := new string'(name);
      p_free_all;
      v_nlat := 0;
      v_sum := 0 ns;
      v_min := 0 ns;
      v_max := 0 ns;
      if v_live then
        tbf_ctrl.sb_outstanding(v_id, 0);
      else
        p_ensure;
      end if;
    end procedure init;

    impure function f_label (key : integer) return string is
    begin
      if v_name = null then
        return "key " & integer'image(key);
      end if;
      return v_name.all & " key " & integer'image(key);
    end function f_label;

    procedure p_note (n : natural) is
    begin
      p_ensure;
      tbf_ctrl.sb_outstanding(v_id, n);
    end procedure p_note;

    procedure p_lat (lat : time) is
    begin
      if v_nlat = 0 then
        v_min := lat;
        v_max := lat;
      else
        if lat < v_min then
          v_min := lat;
        end if;
        if lat > v_max then
          v_max := lat;
        end if;
      end if;
      v_sum := v_sum + lat;
      v_nlat := v_nlat + 1;
    end procedure p_lat;

    procedure p_push (key : integer; data : std_logic_vector; t : time) is
      variable k    : t_key_ptr;
      variable prev : t_key_ptr;
      variable e    : t_exp_ptr;
    begin
      p_ensure;
      prev := null;
      k := v_keys;
      while k /= null loop
        if k.key = key then
          exit;
        end if;
        prev := k;
        k := k.nxt;
      end loop;
      if k = null then
        k := new t_key;
        k.key := key;
        k.head := null;
        k.tail := null;
        k.n := 0;
        k.nxt := null;
        if prev = null then
          v_keys := k;
        else
          prev.nxt := k;
        end if;
      end if;
      e := new t_exp;
      e.data := new std_logic_vector'(data);
      e.t := t;
      e.nxt := null;
      if k.tail = null then
        k.head := e;
      else
        k.tail.nxt := e;
      end if;
      k.tail := e;
      k.n := k.n + 1;
      v_pend := v_pend + 1;
      p_note(v_pend);
    end procedure p_push;

    procedure expect (key : integer; data : std_logic_vector; t : time) is
    begin
      p_push(key, data, t);
    end procedure expect;

    procedure expect (key : integer; data : std_logic_vector) is
    begin
      p_push(key, data, now);
    end procedure expect;

    procedure expect (key : integer; data : integer; t : time) is
      constant c_Bits : std_logic_vector(31 downto 0) := std_logic_vector(to_signed(data, 32));
    begin
      p_push(key, c_Bits, t);
    end procedure expect;

    procedure expect (key : integer; data : integer) is
    begin
      expect(key, data, now);
    end procedure expect;

    procedure p_observe (key : integer; data : std_logic_vector; t : time) is
      variable k    : t_key_ptr;
      variable prev : t_key_ptr;
      variable e    : t_exp_ptr;
      variable expb : std_logic_vector(data'length - 1 downto 0);
      variable lat  : time;
      variable wide : boolean;
    begin
      p_ensure;
      prev := null;
      k := v_keys;
      while k /= null loop
        if k.key = key then
          exit;
        end if;
        prev := k;
        k := k.nxt;
      end loop;
      if k = null or k.head = null or k.head.data = null then
        p_note(v_pend);
        if v_name = null then
          tbf_fail("scoreboard : unexpected key " & integer'image(key));
        else
          tbf_fail("scoreboard " & v_name.all & ": unexpected key " & integer'image(key));
        end if;
        return;
      end if;
      e := k.head;
      lat := t - e.t;
      wide := e.data.all'length /= data'length;
      if not wide then
        expb := e.data.all;
      end if;
      k.head := e.nxt;
      if k.head = null then
        k.tail := null;
      end if;
      k.n := k.n - 1;
      v_pend := v_pend - 1;
      if k.n = 0 then
        if prev = null then
          v_keys := k.nxt;
        else
          prev.nxt := k.nxt;
        end if;
        deallocate(k);
      end if;
      p_note(v_pend);
      p_lat(lat);
      if wide then
        check_eq(data, e.data.all, f_label(key));
        deallocate(e.data);
        deallocate(e);
      else
        deallocate(e.data);
        deallocate(e);
        check_eq(data, expb, f_label(key));
      end if;
    end procedure p_observe;

    procedure observe (key : integer; data : std_logic_vector; t : time) is
    begin
      p_observe(key, data, t);
    end procedure observe;

    procedure observe (key : integer; data : std_logic_vector) is
    begin
      p_observe(key, data, now);
    end procedure observe;

    procedure observe (key : integer; data : integer; t : time) is
      constant c_Bits : std_logic_vector(31 downto 0) := std_logic_vector(to_signed(data, 32));
    begin
      p_observe(key, c_Bits, t);
    end procedure observe;

    procedure observe (key : integer; data : integer) is
    begin
      observe(key, data, now);
    end procedure observe;

    procedure check_empty (what : string := "") is
      variable nshow : natural := 0;
      variable msg   : line;
      variable k     : t_key_ptr;
    begin
      p_ensure;
      p_note(v_pend);
      tbf_ctrl.sb_drained(v_id);
      if v_pend = 0 then
        return;
      end if;
      if v_name = null then
        write(msg, string'("scoreboard : "));
      else
        write(msg, string'("scoreboard " & v_name.all & ": "));
      end if;
      write(msg, integer'image(v_pend));
      write(msg, string'(" expected items never seen keys"));
      k := v_keys;
      while k /= null and nshow < c_Show loop
        write(msg, string'(" "));
        write(msg, integer'image(k.key));
        nshow := nshow + 1;
        k := k.nxt;
      end loop;
      if k /= null then
        write(msg, string'(" ..."));
      end if;
      if what /= "" then
        write(msg, string'(" "));
        write(msg, what);
      end if;
      tbf_fail(msg.all);
      deallocate(msg);
    end procedure check_empty;

    procedure no_drain_at_finish is
    begin
      p_ensure;
      tbf_ctrl.sb_opt_out(v_id);
    end procedure no_drain_at_finish;

    impure function count return natural is
    begin
      return v_nlat;
    end function count;

    impure function min_lat return time is
    begin
      return v_min;
    end function min_lat;

    impure function max_lat return time is
    begin
      return v_max;
    end function max_lat;

    impure function mean_lat return time is
    begin
      if v_nlat = 0 then
        return 0 ns;
      end if;
      return v_sum / v_nlat;
    end function mean_lat;

    impure function outstanding return natural is
    begin
      return v_pend;
    end function outstanding;

    procedure report_stats is
      variable msg : line;
    begin
      if v_name = null then
        write(msg, string'("sb"));
      else
        write(msg, string'("sb " & v_name.all));
      end if;
      write(msg, string'(" count="));
      write(msg, integer'image(v_nlat));
      write(msg, string'(" min="));
      write(msg, time'image(v_min));
      write(msg, string'(" max="));
      write(msg, time'image(v_max));
      write(msg, string'(" mean="));
      write(msg, time'image(mean_lat));
      write(msg, string'(" outstanding="));
      write(msg, integer'image(v_pend));
      tbf_info(msg.all);
      deallocate(msg);
    end procedure report_stats;

  end protected body t_sb_ooo;

end package body tbf_sb_pkg;
