--------------------------------------------------------------------------------
-- tbf_gen_queue_pkg.vhd
-- VHDL-2008 generic typed FIFO queue (library tbf).
-- Instantiate in a testbench architecture or package for any record/type:
--   package my_q_pkg is new tbf.tbf_gen_queue_pkg
--     generic map (t_elem => t_my_txn, c_default => c_my_txn_zero);
--   shared variable q : my_q_pkg.t_gen_queue;
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

use work.tbf_pkg.all;

package tbf_gen_queue_pkg is
  generic (
    type t_elem;
    c_default : t_elem
  );

  type t_gen_queue is protected
    procedure push (item : t_elem);
    procedure pop (item : out t_elem; ok : out boolean);
    impure function pop return t_elem;
    impure function peek return t_elem;
    impure function count return natural;
    impure function empty return boolean;
    procedure clear;
  end protected t_gen_queue;

end package tbf_gen_queue_pkg;

package body tbf_gen_queue_pkg is

  type t_gen_queue is protected body
    type t_node;
    type t_node_ptr is access t_node;
    type t_node is record
      val : t_elem;
      nxt : t_node_ptr;
    end record t_node;

    variable v_head : t_node_ptr := null;
    variable v_tail : t_node_ptr := null;
    variable v_cnt  : natural := 0;

    procedure push (item : t_elem) is
      variable v_n : t_node_ptr;
    begin
      v_n := new t_node'(val => item, nxt => null);
      if v_tail = null then
        v_head := v_n;
        v_tail := v_n;
      else
        v_tail.nxt := v_n;
        v_tail     := v_n;
      end if;
      v_cnt := v_cnt + 1;
    end procedure push;

    procedure pop (item : out t_elem; ok : out boolean) is
      variable v_n : t_node_ptr;
    begin
      if v_head = null then
        item := c_default;
        ok   := false;
        return;
      end if;
      v_n    := v_head;
      item   := v_n.val;
      v_head := v_n.nxt;
      if v_head = null then
        v_tail := null;
      end if;
      v_cnt := v_cnt - 1;
      deallocate(v_n);
      ok := true;
    end procedure pop;

    impure function pop return t_elem is
      variable v_item : t_elem;
      variable v_ok   : boolean;
    begin
      pop(v_item, v_ok);
      if not v_ok then
        tbf_fail("tbf_gen_queue_pkg: pop from empty queue");
      end if;
      return v_item;
    end function pop;

    impure function peek return t_elem is
    begin
      if v_head = null then
        tbf_fail("tbf_gen_queue_pkg: peek on empty queue");
        return c_default;
      end if;
      return v_head.val;
    end function peek;

    impure function count return natural is
    begin
      return v_cnt;
    end function count;

    impure function empty return boolean is
    begin
      return v_cnt = 0;
    end function empty;

    procedure clear is
      variable v_n : t_node_ptr;
    begin
      while v_head /= null loop
        v_n    := v_head;
        v_head := v_n.nxt;
        deallocate(v_n);
      end loop;
      v_tail := null;
      v_cnt  := 0;
    end procedure clear;
  end protected body t_gen_queue;

end package body tbf_gen_queue_pkg;
