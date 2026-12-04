--------------------------------------------------------------------------------
-- integer_array_pkg.vhd
-- Thin vunit_lib integer_array_t shim. Not a copy of VUnit.
-- Uses a handle record backed by a package-level protected pool so
-- `variable a : integer_array_t := new_1d;` works across GHDL, NVC, and Questa.
-- Out-of-bounds get/set calls tbf_fail.
-- Visible through vunit_context. Analyse into library vunit_lib before the
-- context file.
--------------------------------------------------------------------------------
package integer_array_pkg is
  type integer_array_t is record
    id : natural;
  end record integer_array_t;

  constant null_integer_array : integer_array_t := (id => 0);

  impure function new_1d(
    length    : natural := 0;
    bit_width : natural := 32;
    is_signed : boolean := true
  ) return integer_array_t;

  impure function new_2d(
    width     : natural := 0;
    height    : natural := 0;
    bit_width : natural := 32;
    is_signed : boolean := true
  ) return integer_array_t;

  impure function length(arr : integer_array_t) return natural;
  impure function width(arr : integer_array_t) return natural;
  impure function height(arr : integer_array_t) return natural;
  impure function bit_width(arr : integer_array_t) return natural;
  impure function is_signed(arr : integer_array_t) return boolean;

  impure function get(arr : integer_array_t; idx : natural) return integer;
  impure function get(arr : integer_array_t; x : natural; y : natural) return integer;

  procedure set(arr : integer_array_t; idx : natural; value : integer);
  procedure set(arr : integer_array_t; x : natural; y : natural; value : integer);

  procedure append(arr : integer_array_t; value : integer);
  procedure deallocate(variable arr : inout integer_array_t);
end package integer_array_pkg;

library tbf;
use tbf.tbf_pkg.all;

package body integer_array_pkg is

  type t_int_arr_pool is protected
    impure function alloc(
      w         : natural;
      h         : natural;
      bw        : natural;
      is_s      : boolean
    ) return natural;
    impure function a_len(id : natural) return natural;
    impure function a_width(id : natural) return natural;
    impure function a_height(id : natural) return natural;
    impure function a_bw(id : natural) return natural;
    impure function a_signed(id : natural) return boolean;
    impure function a_get(id : natural; idx : natural) return integer;
    procedure a_set(id : natural; idx : natural; val : integer);
    procedure a_append(id : natural; val : integer);
    procedure a_free(id : natural);
  end protected t_int_arr_pool;

  type t_int_arr_pool is protected body
    type t_data is array (natural range <>) of integer;
    type t_data_ptr is access t_data;

    type t_slot is record
      alive     : boolean;
      data      : t_data_ptr;
      len       : natural;
      cap       : natural;
      w         : natural;
      h         : natural;
      bw        : natural;
      is_signed : boolean;
    end record t_slot;

    type t_slot_arr is array (natural range <>) of t_slot;
    type t_slot_arr_ptr is access t_slot_arr;

    variable v_slots : t_slot_arr_ptr := null;
    variable v_count : natural := 0;

    procedure p_grow_slots is
      variable v_new_cap : natural;
      variable v_new_arr : t_slot_arr_ptr;
    begin
      if v_slots = null then
        v_new_cap := 8;
        v_slots := new t_slot_arr(1 to v_new_cap);
        for i in 1 to v_new_cap loop
          v_slots(i) := (alive => false, data => null, len => 0, cap => 0,
                         w => 0, h => 0, bw => 32, is_signed => true);
        end loop;
      elsif v_count >= v_slots'high then
        v_new_cap := v_slots'high * 2;
        v_new_arr := new t_slot_arr(1 to v_new_cap);
        for i in 1 to v_slots'high loop
          v_new_arr(i) := v_slots(i);
        end loop;
        for i in v_slots'high + 1 to v_new_cap loop
          v_new_arr(i) := (alive => false, data => null, len => 0, cap => 0,
                           w => 0, h => 0, bw => 32, is_signed => true);
        end loop;
        deallocate(v_slots);
        v_slots := v_new_arr;
      end if;
    end procedure p_grow_slots;

    impure function p_valid(id : natural) return boolean is
    begin
      return v_slots /= null and id >= 1 and id <= v_count and v_slots(id).alive;
    end function p_valid;

    impure function alloc(
      w    : natural;
      h    : natural;
      bw   : natural;
      is_s : boolean
    ) return natural is
      constant c_total : natural := w * h;
      variable v_cap   : natural := c_total;
      variable v_buf   : t_data_ptr := null;
    begin
      p_grow_slots;
      v_count := v_count + 1;
      if v_cap > 0 then
        v_buf := new t_data(0 to v_cap - 1);
        for i in 0 to v_cap - 1 loop
          v_buf(i) := 0;
        end loop;
      end if;
      v_slots(v_count) := (
        alive     => true,
        data      => v_buf,
        len       => c_total,
        cap       => v_cap,
        w         => w,
        h         => h,
        bw        => bw,
        is_signed => is_s
      );
      return v_count;
    end function alloc;

    impure function a_len(id : natural) return natural is
    begin
      if not p_valid(id) then
        return 0;
      end if;
      return v_slots(id).len;
    end function a_len;

    impure function a_width(id : natural) return natural is
    begin
      if not p_valid(id) then
        return 0;
      end if;
      return v_slots(id).w;
    end function a_width;

    impure function a_height(id : natural) return natural is
    begin
      if not p_valid(id) then
        return 0;
      end if;
      return v_slots(id).h;
    end function a_height;

    impure function a_bw(id : natural) return natural is
    begin
      if not p_valid(id) then
        return 32;
      end if;
      return v_slots(id).bw;
    end function a_bw;

    impure function a_signed(id : natural) return boolean is
    begin
      if not p_valid(id) then
        return true;
      end if;
      return v_slots(id).is_signed;
    end function a_signed;

    impure function a_get(id : natural; idx : natural) return integer is
    begin
      if not p_valid(id) or idx >= v_slots(id).len then
        tbf_fail("integer_array_pkg: get index " & integer'image(idx) & " out of bounds");
        return 0;
      end if;
      return v_slots(id).data(idx);
    end function a_get;

    procedure a_set(id : natural; idx : natural; val : integer) is
    begin
      if not p_valid(id) or idx >= v_slots(id).len then
        tbf_fail("integer_array_pkg: set index " & integer'image(idx) & " out of bounds");
        return;
      end if;
      v_slots(id).data(idx) := val;
    end procedure a_set;

    procedure a_append(id : natural; val : integer) is
      variable v_new_cap : natural;
      variable v_new_buf : t_data_ptr;
    begin
      if not p_valid(id) then
        tbf_fail("integer_array_pkg: append to uninitialized array");
        return;
      end if;
      if v_slots(id).len >= v_slots(id).cap then
        if v_slots(id).cap = 0 then
          v_new_cap := 8;
        else
          v_new_cap := v_slots(id).cap * 2;
        end if;
        v_new_buf := new t_data(0 to v_new_cap - 1);
        for i in 0 to v_slots(id).len - 1 loop
          v_new_buf(i) := v_slots(id).data(i);
        end loop;
        for i in v_slots(id).len to v_new_cap - 1 loop
          v_new_buf(i) := 0;
        end loop;
        if v_slots(id).data /= null then
          deallocate(v_slots(id).data);
        end if;
        v_slots(id).data := v_new_buf;
        v_slots(id).cap := v_new_cap;
      end if;
      v_slots(id).data(v_slots(id).len) := val;
      v_slots(id).len := v_slots(id).len + 1;
      v_slots(id).w := v_slots(id).len;
      v_slots(id).h := 1;
    end procedure a_append;

    procedure a_free(id : natural) is
    begin
      if not p_valid(id) then
        return;
      end if;
      if v_slots(id).data /= null then
        deallocate(v_slots(id).data);
      end if;
      v_slots(id).alive := false;
      v_slots(id).len := 0;
      v_slots(id).cap := 0;
      v_slots(id).w := 0;
      v_slots(id).h := 0;
    end procedure a_free;
  end protected body t_int_arr_pool;

  shared variable v_pool : t_int_arr_pool;

  impure function new_1d(
    length    : natural := 0;
    bit_width : natural := 32;
    is_signed : boolean := true
  ) return integer_array_t is
  begin
    return (id => v_pool.alloc(length, 1, bit_width, is_signed));
  end function new_1d;

  impure function new_2d(
    width     : natural := 0;
    height    : natural := 0;
    bit_width : natural := 32;
    is_signed : boolean := true
  ) return integer_array_t is
  begin
    return (id => v_pool.alloc(width, height, bit_width, is_signed));
  end function new_2d;

  impure function length(arr : integer_array_t) return natural is
  begin
    return v_pool.a_len(arr.id);
  end function length;

  impure function width(arr : integer_array_t) return natural is
  begin
    return v_pool.a_width(arr.id);
  end function width;

  impure function height(arr : integer_array_t) return natural is
  begin
    return v_pool.a_height(arr.id);
  end function height;

  impure function bit_width(arr : integer_array_t) return natural is
  begin
    return v_pool.a_bw(arr.id);
  end function bit_width;

  impure function is_signed(arr : integer_array_t) return boolean is
  begin
    return v_pool.a_signed(arr.id);
  end function is_signed;

  impure function get(arr : integer_array_t; idx : natural) return integer is
  begin
    return v_pool.a_get(arr.id, idx);
  end function get;

  impure function get(arr : integer_array_t; x : natural; y : natural) return integer is
    constant c_w : natural := v_pool.a_width(arr.id);
  begin
    if x >= c_w then
      tbf_fail("integer_array_pkg: get x=" & integer'image(x) & " out of bounds");
      return 0;
    end if;
    return v_pool.a_get(arr.id, y * c_w + x);
  end function get;

  procedure set(arr : integer_array_t; idx : natural; value : integer) is
  begin
    v_pool.a_set(arr.id, idx, value);
  end procedure set;

  procedure set(arr : integer_array_t; x : natural; y : natural; value : integer) is
    constant c_w : natural := v_pool.a_width(arr.id);
  begin
    if x >= c_w then
      tbf_fail("integer_array_pkg: set x=" & integer'image(x) & " out of bounds");
      return;
    end if;
    v_pool.a_set(arr.id, y * c_w + x, value);
  end procedure set;

  procedure append(arr : integer_array_t; value : integer) is
  begin
    v_pool.a_append(arr.id, value);
  end procedure append;

  procedure deallocate(variable arr : inout integer_array_t) is
  begin
    v_pool.a_free(arr.id);
    arr := null_integer_array;
  end procedure deallocate;

end package body integer_array_pkg;
