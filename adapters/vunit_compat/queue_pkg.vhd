--------------------------------------------------------------------------------
-- queue_pkg.vhd
-- Thin vunit_lib queue_t shim. Not a copy of VUnit.
-- Uses a handle record backed by a package-level protected pool so
-- `constant q : queue_t := new_queue;` works across GHDL, NVC, and Questa.
-- Popping from an empty queue calls tbf_fail.
-- Visible through vunit_context. Analyse into library vunit_lib before the
-- context file.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

package queue_pkg is
  type queue_t is record
    id : natural;
  end record queue_t;

  constant null_queue : queue_t := (id => 0);

  impure function new_queue return queue_t;
  impure function length(queue : queue_t) return natural;
  impure function is_empty(queue : queue_t) return boolean;
  procedure flush(queue : queue_t);

  procedure push(queue : queue_t; value : integer);
  impure function pop_integer(queue : queue_t) return integer;
  impure function pop(queue : queue_t) return integer;

  procedure push(queue : queue_t; value : boolean);
  impure function pop_boolean(queue : queue_t) return boolean;
  impure function pop(queue : queue_t) return boolean;

  procedure push(queue : queue_t; value : std_logic);
  impure function pop_std_ulogic(queue : queue_t) return std_logic;

  procedure push(queue : queue_t; value : std_logic_vector);
  impure function pop_std_ulogic_vector(queue : queue_t) return std_logic_vector;
  impure function pop(queue : queue_t) return std_logic_vector;

  procedure push(queue : queue_t; value : unsigned);
  impure function pop_unsigned(queue : queue_t) return unsigned;

  procedure push(queue : queue_t; value : signed);
  impure function pop_signed(queue : queue_t) return signed;

  procedure push(queue : queue_t; value : string);
  impure function pop_string(queue : queue_t) return string;

  procedure push_byte(queue : queue_t; value : natural range 0 to 255);
  impure function pop_byte(queue : queue_t) return natural;
end package queue_pkg;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;

package body queue_pkg is

  type t_queue_pool is protected
    impure function alloc return natural;
    impure function q_len(id : natural) return natural;
    procedure q_flush(id : natural);
    procedure q_push_int(id : natural; v : integer);
    impure function q_pop_int(id : natural) return integer;
    procedure q_push_str(id : natural; s : string);
    impure function q_pop_str(id : natural) return string;
  end protected t_queue_pool;

  type t_queue_pool is protected body
    type t_str_acc is access string;

    type t_item_node;
    type t_item_ptr is access t_item_node;
    type t_item_node is record
      ival : integer;
      sval : t_str_acc;
      nxt  : t_item_ptr;
    end record t_item_node;

    type t_q_slot is record
      head : t_item_ptr;
      tail : t_item_ptr;
      len  : natural;
    end record t_q_slot;

    type t_q_arr is array (natural range <>) of t_q_slot;
    type t_q_arr_ptr is access t_q_arr;

    variable v_slots : t_q_arr_ptr := null;
    variable v_count : natural := 0;

    procedure p_grow is
      variable v_new_cap : natural;
      variable v_new_arr : t_q_arr_ptr;
    begin
      if v_slots = null then
        v_new_cap := 8;
        v_slots := new t_q_arr(1 to v_new_cap);
        for i in 1 to v_new_cap loop
          v_slots(i) := (head => null, tail => null, len => 0);
        end loop;
      elsif v_count >= v_slots'high then
        v_new_cap := v_slots'high * 2;
        v_new_arr := new t_q_arr(1 to v_new_cap);
        for i in 1 to v_slots'high loop
          v_new_arr(i) := v_slots(i);
        end loop;
        for i in v_slots'high + 1 to v_new_cap loop
          v_new_arr(i) := (head => null, tail => null, len => 0);
        end loop;
        deallocate(v_slots);
        v_slots := v_new_arr;
      end if;
    end procedure p_grow;

    impure function p_valid(id : natural) return boolean is
    begin
      return v_slots /= null and id >= 1 and id <= v_count;
    end function p_valid;

    impure function alloc return natural is
    begin
      p_grow;
      v_count := v_count + 1;
      v_slots(v_count) := (head => null, tail => null, len => 0);
      return v_count;
    end function alloc;

    impure function q_len(id : natural) return natural is
    begin
      if not p_valid(id) then
        return 0;
      end if;
      return v_slots(id).len;
    end function q_len;

    procedure q_flush(id : natural) is
      variable v_cur : t_item_ptr;
      variable v_nxt : t_item_ptr;
    begin
      if not p_valid(id) then
        return;
      end if;
      v_cur := v_slots(id).head;
      while v_cur /= null loop
        v_nxt := v_cur.nxt;
        if v_cur.sval /= null then
          deallocate(v_cur.sval);
        end if;
        deallocate(v_cur);
        v_cur := v_nxt;
      end loop;
      v_slots(id).head := null;
      v_slots(id).tail := null;
      v_slots(id).len := 0;
    end procedure q_flush;

    procedure p_enqueue(id : natural; ival : integer; variable sval : inout t_str_acc) is
      variable v_node : t_item_ptr;
    begin
      if not p_valid(id) then
        tbf_fail("queue_pkg: push to uninitialized queue");
        return;
      end if;
      v_node := new t_item_node'(ival => ival, sval => sval, nxt => null);
      sval := null;
      if v_slots(id).tail = null then
        v_slots(id).head := v_node;
        v_slots(id).tail := v_node;
      else
        v_slots(id).tail.nxt := v_node;
        v_slots(id).tail := v_node;
      end if;
      v_slots(id).len := v_slots(id).len + 1;
    end procedure p_enqueue;

    procedure q_push_int(id : natural; v : integer) is
      variable v_null : t_str_acc := null;
    begin
      p_enqueue(id, v, v_null);
    end procedure q_push_int;

    impure function q_pop_int(id : natural) return integer is
      variable v_node : t_item_ptr;
      variable v_res  : integer;
    begin
      if not p_valid(id) or v_slots(id).head = null then
        tbf_fail("queue_pkg: pop from empty queue");
        return 0;
      end if;
      v_node := v_slots(id).head;
      v_res := v_node.ival;
      v_slots(id).head := v_node.nxt;
      if v_slots(id).head = null then
        v_slots(id).tail := null;
      end if;
      v_slots(id).len := v_slots(id).len - 1;
      if v_node.sval /= null then
        deallocate(v_node.sval);
      end if;
      deallocate(v_node);
      return v_res;
    end function q_pop_int;

    procedure q_push_str(id : natural; s : string) is
      variable v_copy : t_str_acc;
    begin
      v_copy := new string'(s);
      p_enqueue(id, s'length, v_copy);
    end procedure q_push_str;

    variable v_pop_tmp : t_str_acc := null;

    impure function p_copy_and_free return string is
      constant c_res : string(1 to v_pop_tmp'length) := v_pop_tmp.all;
    begin
      deallocate(v_pop_tmp);
      return c_res;
    end function p_copy_and_free;

    impure function q_pop_str(id : natural) return string is
      variable v_node : t_item_ptr;
    begin
      if not p_valid(id) or v_slots(id).head = null then
        tbf_fail("queue_pkg: pop from empty queue");
        return "";
      end if;
      v_node := v_slots(id).head;
      v_slots(id).head := v_node.nxt;
      if v_slots(id).head = null then
        v_slots(id).tail := null;
      end if;
      v_slots(id).len := v_slots(id).len - 1;
      v_pop_tmp := v_node.sval;
      deallocate(v_node);
      if v_pop_tmp = null then
        return "";
      end if;
      return p_copy_and_free;
    end function q_pop_str;
  end protected body t_queue_pool;

  shared variable v_pool : t_queue_pool;

  function p_char_to_sl(c : character) return std_logic is
  begin
    case c is
      when 'U' => return 'U';
      when 'X' => return 'X';
      when '0' => return '0';
      when '1' => return '1';
      when 'Z' => return 'Z';
      when 'W' => return 'W';
      when 'L' => return 'L';
      when 'H' => return 'H';
      when '-' => return '-';
      when others => return 'X';
    end case;
  end function p_char_to_sl;

  function p_str_to_slv(s : string) return std_logic_vector is
    variable v_res : std_logic_vector(s'length - 1 downto 0);
  begin
    for i in s'range loop
      v_res(s'length - 1 - (i - s'left)) := p_char_to_sl(s(i));
    end loop;
    return v_res;
  end function p_str_to_slv;

  impure function new_queue return queue_t is
  begin
    return (id => v_pool.alloc);
  end function new_queue;

  impure function length(queue : queue_t) return natural is
  begin
    return v_pool.q_len(queue.id);
  end function length;

  impure function is_empty(queue : queue_t) return boolean is
  begin
    return v_pool.q_len(queue.id) = 0;
  end function is_empty;

  procedure flush(queue : queue_t) is
  begin
    v_pool.q_flush(queue.id);
  end procedure flush;

  procedure push(queue : queue_t; value : integer) is
  begin
    v_pool.q_push_int(queue.id, value);
  end procedure push;

  impure function pop_integer(queue : queue_t) return integer is
  begin
    return v_pool.q_pop_int(queue.id);
  end function pop_integer;

  impure function pop(queue : queue_t) return integer is
  begin
    return v_pool.q_pop_int(queue.id);
  end function pop;

  procedure push(queue : queue_t; value : boolean) is
  begin
    if value then
      v_pool.q_push_int(queue.id, 1);
    else
      v_pool.q_push_int(queue.id, 0);
    end if;
  end procedure push;

  impure function pop_boolean(queue : queue_t) return boolean is
  begin
    return v_pool.q_pop_int(queue.id) /= 0;
  end function pop_boolean;

  impure function pop(queue : queue_t) return boolean is
  begin
    return v_pool.q_pop_int(queue.id) /= 0;
  end function pop;

  procedure push(queue : queue_t; value : std_logic) is
  begin
    v_pool.q_push_str(queue.id, to_string(value));
  end procedure push;

  impure function pop_std_ulogic(queue : queue_t) return std_logic is
    constant c_s : string := v_pool.q_pop_str(queue.id);
  begin
    if c_s'length = 0 then
      return 'U';
    end if;
    return p_char_to_sl(c_s(c_s'left));
  end function pop_std_ulogic;

  procedure push(queue : queue_t; value : std_logic_vector) is
  begin
    v_pool.q_push_str(queue.id, to_string(value));
  end procedure push;

  impure function pop_std_ulogic_vector(queue : queue_t) return std_logic_vector is
    constant c_s : string := v_pool.q_pop_str(queue.id);
  begin
    return p_str_to_slv(c_s);
  end function pop_std_ulogic_vector;

  impure function pop(queue : queue_t) return std_logic_vector is
  begin
    return pop_std_ulogic_vector(queue);
  end function pop;

  procedure push(queue : queue_t; value : unsigned) is
  begin
    v_pool.q_push_str(queue.id, to_string(value));
  end procedure push;

  impure function pop_unsigned(queue : queue_t) return unsigned is
    constant c_s : string := v_pool.q_pop_str(queue.id);
  begin
    return unsigned(p_str_to_slv(c_s));
  end function pop_unsigned;

  procedure push(queue : queue_t; value : signed) is
  begin
    v_pool.q_push_str(queue.id, to_string(value));
  end procedure push;

  impure function pop_signed(queue : queue_t) return signed is
    constant c_s : string := v_pool.q_pop_str(queue.id);
  begin
    return signed(p_str_to_slv(c_s));
  end function pop_signed;

  procedure push(queue : queue_t; value : string) is
  begin
    v_pool.q_push_str(queue.id, value);
  end procedure push;

  impure function pop_string(queue : queue_t) return string is
  begin
    return v_pool.q_pop_str(queue.id);
  end function pop_string;

  procedure push_byte(queue : queue_t; value : natural range 0 to 255) is
  begin
    v_pool.q_push_int(queue.id, value);
  end procedure push_byte;

  impure function pop_byte(queue : queue_t) return natural is
    constant c_v : integer := v_pool.q_pop_int(queue.id);
  begin
    if c_v < 0 then
      return 0;
    elsif c_v > 255 then
      return 255;
    end if;
    return c_v;
  end function pop_byte;

end package body queue_pkg;
