--------------------------------------------------------------------------------
-- tbf_queue_pkg.vhd
-- In-order queue of std_logic_vector (any width) and a scoreboard on top.
-- Elements live in a singly linked list of access std_logic_vector. A user
-- declares `shared variable q : t_tbf_queue;` / `shared variable sb : t_tbf_sb;`.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

use work.tbf_ctrl_pkg.all;
use work.tbf_pkg.all;

package tbf_queue_pkg is

  type t_tbf_queue is protected
    procedure push (v : std_logic_vector);
    impure function pop return std_logic_vector;
    impure function peek return std_logic_vector;
    impure function size return natural;
    impure function is_empty return boolean;
    procedure clear;
    impure function total_pushed return natural;
  end protected t_tbf_queue;

  type t_tbf_sb is protected
    procedure init (name : string);
    procedure expect (v : std_logic_vector);
    procedure actual (v : std_logic_vector; what : string := "");
    procedure check_empty (what : string := "");
    procedure no_drain_at_finish;
    impure function matched return natural;
    impure function mismatched return natural;
    impure function pending return natural;
  end protected t_tbf_sb;

end package tbf_queue_pkg;

package body tbf_queue_pkg is

  type t_tbf_queue is protected body

    type t_slv_acc is access std_logic_vector;
    type t_node;
    type t_node_ptr is access t_node;
    type t_node is record
      val : t_slv_acc;
      nxt : t_node_ptr;
    end record;

    variable v_head  : t_node_ptr := null;
    variable v_tail  : t_node_ptr := null;
    variable v_size  : natural := 0;
    variable v_total : natural := 0;

    procedure push (v : std_logic_vector) is
      variable n : t_node_ptr;
    begin
      n := new t_node;
      n.val := new std_logic_vector'(v);
      n.nxt := null;
      if v_tail = null then
        v_head := n;
      else
        v_tail.nxt := n;
      end if;
      v_tail := n;
      v_size := v_size + 1;
      v_total := v_total + 1;
    end procedure push;

    -- Purpose: Drop the head node and hand its vector back to the caller.
    impure function f_take return std_logic_vector is
      variable n : t_node_ptr;
      variable r : std_logic_vector(v_head.val'length - 1 downto 0);
    begin
      r := v_head.val.all;
      n := v_head;
      v_head := v_head.nxt;
      if v_head = null then
        v_tail := null;
      end if;
      deallocate(n.val);
      deallocate(n);
      v_size := v_size - 1;
      return r;
    end function f_take;

    impure function pop return std_logic_vector is
    begin
      if v_head = null then
        tbf_fail("queue pop on empty");
        return (0 downto 0 => 'X');
      end if;
      return f_take;
    end function pop;

    impure function peek return std_logic_vector is
    begin
      if v_head = null then
        tbf_fail("queue pop on empty");
        return (0 downto 0 => 'X');
      end if;
      return v_head.val.all;
    end function peek;

    impure function size return natural is
    begin
      return v_size;
    end function size;

    impure function is_empty return boolean is
    begin
      return v_head = null;
    end function is_empty;

    procedure clear is
      variable n : t_node_ptr;
    begin
      while v_head /= null loop
        n := v_head;
        v_head := v_head.nxt;
        deallocate(n.val);
        deallocate(n);
      end loop;
      v_tail := null;
      v_size := 0;
    end procedure clear;

    impure function total_pushed return natural is
    begin
      return v_total;
    end function total_pushed;

  end protected body t_tbf_queue;

  type t_tbf_sb is protected body

    type t_str is access string;

    variable v_q    : t_tbf_queue;
    variable v_name : t_str := null;
    variable v_ok   : natural := 0;
    variable v_bad  : natural := 0;
    variable v_id   : natural := 0;
    variable v_live : boolean := false;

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

    procedure init (name : string) is
    begin
      if v_name /= null then
        deallocate(v_name);
      end if;
      v_name := new string'(name);
      v_q.clear;
      v_ok := 0;
      v_bad := 0;
      if v_live then
        tbf_ctrl.sb_outstanding(v_id, 0);
      else
        p_ensure;
      end if;
    end procedure init;

    impure function f_label (what : string) return string is
    begin
      if v_name = null then
        return what;
      end if;
      if what = "" then
        return v_name.all;
      end if;
      return v_name.all & ":" & what;
    end function f_label;

    impure function f_pop_track return std_logic_vector is
      variable n : natural;
    begin
      n := v_q.size;
      if n > 0 then
        tbf_ctrl.sb_outstanding(v_id, n - 1);
      else
        tbf_ctrl.sb_outstanding(v_id, 0);
      end if;
      return v_q.pop;
    end function f_pop_track;

    procedure expect (v : std_logic_vector) is
    begin
      p_ensure;
      v_q.push(v);
      tbf_ctrl.sb_outstanding(v_id, v_q.size);
    end procedure expect;

    procedure actual (v : std_logic_vector; what : string := "") is
      variable v_fails : natural;
    begin
      p_ensure;
      if v_q.is_empty then
        tbf_ctrl.sb_outstanding(v_id, 0);
        if v_name = null then
          tbf_fail("scoreboard : unexpected item " & tbf_fmt(v));
        else
          tbf_fail("scoreboard " & v_name.all & ": unexpected item " & tbf_fmt(v));
        end if;
        v_bad := v_bad + 1;
        return;
      end if;
      v_fails := tbf_ctrl.fail_count;
      check_eq(v, f_pop_track, f_label(what));
      if tbf_ctrl.fail_count = v_fails then
        v_ok := v_ok + 1;
      else
        v_bad := v_bad + 1;
      end if;
    end procedure actual;

    procedure check_empty (what : string := "") is
      variable n : natural;
    begin
      p_ensure;
      n := v_q.size;
      tbf_ctrl.sb_outstanding(v_id, n);
      tbf_ctrl.sb_drained(v_id);
      if n = 0 then
        return;
      end if;
      if v_name = null then
        tbf_fail("scoreboard : " & integer'image(n) & " expected items never seen");
      elsif what = "" then
        tbf_fail("scoreboard " & v_name.all & ": " & integer'image(n)
          & " expected items never seen");
      else
        tbf_fail("scoreboard " & v_name.all & ": " & integer'image(n)
          & " expected items never seen " & what);
      end if;
    end procedure check_empty;

    impure function matched return natural is
    begin
      return v_ok;
    end function matched;

    impure function mismatched return natural is
    begin
      return v_bad;
    end function mismatched;

    impure function pending return natural is
    begin
      return v_q.size;
    end function pending;

    procedure no_drain_at_finish is
    begin
      p_ensure;
      tbf_ctrl.sb_opt_out(v_id);
    end procedure no_drain_at_finish;

  end protected body t_tbf_sb;

end package body tbf_queue_pkg;
