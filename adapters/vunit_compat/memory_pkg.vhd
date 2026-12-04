--------------------------------------------------------------------------------
-- memory_pkg.vhd
-- Thin VUnit-compatible memory_pkg shim in library vunit_lib, backed by
-- sparse 256-byte pages inside t_mem_pool. Supports new_memory, clear, allocate,
-- write_byte/word, read_byte/word, set_permissions, set_expected_byte/word,
-- and check_expected_was_written.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

package memory_pkg is

  type permissions_t is (no_access, read_only, write_only, read_and_write);

  type memory_t is record
    id : natural;
  end record memory_t;

  constant null_memory : memory_t := (id => 0);

  type buffer_t is record
    id      : natural;
    base    : natural;
    n_bytes : natural;
  end record buffer_t;

  constant null_buffer : buffer_t := (id => 0, base => 0, n_bytes => 0);

  impure function new_memory return memory_t;
  procedure clear(memory : memory_t);

  impure function allocate(
    memory      : memory_t;
    num_bytes   : natural;
    name        : string        := "";
    alignment   : positive      := 1;
    permissions : permissions_t := read_and_write
  ) return buffer_t;

  function base_address(buf : buffer_t) return natural;
  function last_address(buf : buffer_t) return natural;
  function num_bytes(buf : buffer_t) return natural;

  procedure write_byte(
    memory  : memory_t;
    address : natural;
    byte    : natural range 0 to 255
  );

  impure function read_byte(
    memory  : memory_t;
    address : natural
  ) return natural;

  procedure write_word(
    memory  : memory_t;
    address : natural;
    word    : std_logic_vector
  );

  impure function read_word(
    memory         : memory_t;
    address        : natural;
    bytes_per_word : positive
  ) return std_logic_vector;

  procedure set_permissions(
    memory      : memory_t;
    address     : natural;
    n_bytes     : natural;
    permissions : permissions_t
  );

  procedure set_expected_byte(
    memory   : memory_t;
    address  : natural;
    expected : natural range 0 to 255
  );

  procedure set_expected_word(
    memory   : memory_t;
    address  : natural;
    expected : std_logic_vector
  );

  procedure check_expected_was_written(
    memory : memory_t
  );

end package memory_pkg;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;

package body memory_pkg is

  constant c_page_bytes : natural := 256;

  type t_page_data is array (0 to c_page_bytes - 1) of natural range 0 to 255;

  type t_page_node;
  type t_page_ptr is access t_page_node;
  type t_page_node is record
    base : natural;
    data : t_page_data;
    nxt  : t_page_ptr;
  end record t_page_node;

  type t_exp_node;
  type t_exp_ptr is access t_exp_node;
  type t_exp_node is record
    addr    : natural;
    val     : natural range 0 to 255;
    written : boolean;
    nxt     : t_exp_ptr;
  end record t_exp_node;

  type t_mem_pool is protected
    impure function alloc_mem return natural;
    procedure clear_mem(id : natural);
    impure function alloc_buf(id : natural; n_bytes : natural; alignment : positive) return natural;
    procedure wr_byte(id : natural; addr : natural; byte : natural range 0 to 255);
    impure function rd_byte(id : natural; addr : natural) return natural;
    procedure wr_word(id : natural; addr : natural; word : std_logic_vector);
    impure function rd_word(id : natural; addr : natural; n_bytes : positive) return std_logic_vector;
    procedure set_exp(id : natural; addr : natural; byte : natural range 0 to 255);
    procedure check_exp(id : natural);
  end protected t_mem_pool;

  type t_mem_pool is protected body
    type t_slot is record
      pages    : t_page_ptr;
      next_adr : natural;
      exp_head : t_exp_ptr;
      exp_tail : t_exp_ptr;
    end record t_slot;

    type t_slot_arr is array (natural range <>) of t_slot;
    type t_slot_arr_ptr is access t_slot_arr;

    variable v_slots : t_slot_arr_ptr := null;
    variable v_count : natural := 0;

    procedure p_grow is
      variable v_cap : natural;
      variable v_arr : t_slot_arr_ptr;
    begin
      if v_slots = null then
        v_cap   := 8;
        v_slots := new t_slot_arr(1 to v_cap);
        for i in 1 to v_cap loop
          v_slots(i) := (pages => null, next_adr => 0, exp_head => null, exp_tail => null);
        end loop;
      elsif v_count >= v_slots'high then
        v_cap := v_slots'high * 2;
        v_arr := new t_slot_arr(1 to v_cap);
        for i in 1 to v_slots'high loop
          v_arr(i) := v_slots(i);
        end loop;
        for i in v_slots'high + 1 to v_cap loop
          v_arr(i) := (pages => null, next_adr => 0, exp_head => null, exp_tail => null);
        end loop;
        deallocate(v_slots);
        v_slots := v_arr;
      end if;
    end procedure p_grow;

    impure function p_valid(id : natural) return boolean is
    begin
      return v_slots /= null and id >= 1 and id <= v_count;
    end function p_valid;

    impure function p_find_page(id : natural; pbase : natural; create : boolean) return t_page_ptr is
      variable v_p : t_page_ptr;
    begin
      v_p := v_slots(id).pages;
      while v_p /= null loop
        if v_p.base = pbase then
          return v_p;
        end if;
        v_p := v_p.nxt;
      end loop;
      if not create then
        return null;
      end if;
      v_p := new t_page_node'(base => pbase, data => (others => 0), nxt => v_slots(id).pages);
      v_slots(id).pages := v_p;
      return v_p;
    end function p_find_page;

    impure function alloc_mem return natural is
    begin
      p_grow;
      v_count := v_count + 1;
      v_slots(v_count) := (pages => null, next_adr => 0, exp_head => null, exp_tail => null);
      return v_count;
    end function alloc_mem;

    procedure clear_mem(id : natural) is
      variable v_p  : t_page_ptr;
      variable v_pn : t_page_ptr;
      variable v_c  : t_exp_ptr;
      variable v_n  : t_exp_ptr;
    begin
      if not p_valid(id) then
        return;
      end if;
      v_p := v_slots(id).pages;
      while v_p /= null loop
        v_pn := v_p.nxt;
        deallocate(v_p);
        v_p := v_pn;
      end loop;
      v_slots(id).pages    := null;
      v_slots(id).next_adr := 0;
      v_c := v_slots(id).exp_head;
      while v_c /= null loop
        v_n := v_c.nxt;
        deallocate(v_c);
        v_c := v_n;
      end loop;
      v_slots(id).exp_head := null;
      v_slots(id).exp_tail := null;
    end procedure clear_mem;

    impure function alloc_buf(id : natural; n_bytes : natural; alignment : positive) return natural is
      variable v_base : natural;
      variable v_rem  : natural;
    begin
      if not p_valid(id) then
        tbf_fail("memory_pkg: invalid memory handle");
        return 0;
      end if;
      v_base := v_slots(id).next_adr;
      if alignment > 1 then
        v_rem := v_base mod alignment;
        if v_rem /= 0 then
          v_base := v_base + (alignment - v_rem);
        end if;
      end if;
      v_slots(id).next_adr := v_base + n_bytes;
      return v_base;
    end function alloc_buf;

    procedure wr_byte(id : natural; addr : natural; byte : natural range 0 to 255) is
      constant c_off : natural := addr mod c_page_bytes;
      constant c_pg  : natural := addr - c_off;
      variable v_p   : t_page_ptr;
      variable v_cur : t_exp_ptr;
    begin
      if not p_valid(id) then
        tbf_fail("memory_pkg: invalid memory handle");
        return;
      end if;
      v_p := p_find_page(id, c_pg, true);
      v_p.data(c_off) := byte;
      v_cur := v_slots(id).exp_head;
      while v_cur /= null loop
        if v_cur.addr = addr then
          if byte /= v_cur.val then
            tbf_fail("memory_pkg: unexpected write at byte " & integer'image(addr) &
                     ": expected " & integer'image(v_cur.val) & ", got " & integer'image(byte));
          else
            v_cur.written := true;
          end if;
        end if;
        v_cur := v_cur.nxt;
      end loop;
    end procedure wr_byte;

    impure function rd_byte(id : natural; addr : natural) return natural is
      constant c_off : natural := addr mod c_page_bytes;
      constant c_pg  : natural := addr - c_off;
      variable v_p   : t_page_ptr;
    begin
      if not p_valid(id) then
        tbf_fail("memory_pkg: invalid memory handle");
        return 0;
      end if;
      v_p := p_find_page(id, c_pg, false);
      if v_p = null then
        return 0;
      end if;
      return v_p.data(c_off);
    end function rd_byte;

    procedure wr_word(id : natural; addr : natural; word : std_logic_vector) is
      constant c_nb : natural := word'length / 8;
      constant c_w  : std_logic_vector(word'length - 1 downto 0) := word;
    begin
      for i in 0 to c_nb - 1 loop
        wr_byte(id, addr + i, to_integer(unsigned(c_w(i * 8 + 7 downto i * 8))));
      end loop;
    end procedure wr_word;

    impure function rd_word(id : natural; addr : natural; n_bytes : positive) return std_logic_vector is
      variable v_res : std_logic_vector(n_bytes * 8 - 1 downto 0);
    begin
      for i in 0 to n_bytes - 1 loop
        v_res(i * 8 + 7 downto i * 8) := std_logic_vector(to_unsigned(rd_byte(id, addr + i), 8));
      end loop;
      return v_res;
    end function rd_word;

    procedure set_exp(id : natural; addr : natural; byte : natural range 0 to 255) is
      variable v_node : t_exp_ptr;
    begin
      if not p_valid(id) then
        tbf_fail("memory_pkg: invalid memory handle");
        return;
      end if;
      v_node := new t_exp_node'(addr => addr, val => byte, written => false, nxt => null);
      if v_slots(id).exp_tail = null then
        v_slots(id).exp_head := v_node;
        v_slots(id).exp_tail := v_node;
      else
        v_slots(id).exp_tail.nxt := v_node;
        v_slots(id).exp_tail     := v_node;
      end if;
    end procedure set_exp;

    procedure check_exp(id : natural) is
      variable v_cur  : t_exp_ptr;
      variable v_miss : natural := 0;
    begin
      if not p_valid(id) then
        return;
      end if;
      v_cur := v_slots(id).exp_head;
      while v_cur /= null loop
        if not v_cur.written then
          v_miss := v_miss + 1;
          tbf_fail("memory_pkg: expected byte at address " & integer'image(v_cur.addr) & " was never written");
        end if;
        v_cur := v_cur.nxt;
      end loop;
      if v_miss = 0 then
        check_true(true, "memory_pkg expected written");
      end if;
    end procedure check_exp;
  end protected body t_mem_pool;

  shared variable v_mem_pool : t_mem_pool;

  impure function new_memory return memory_t is
  begin
    return (id => v_mem_pool.alloc_mem);
  end function new_memory;

  procedure clear(memory : memory_t) is
  begin
    v_mem_pool.clear_mem(memory.id);
  end procedure clear;

  impure function allocate(
    memory      : memory_t;
    num_bytes   : natural;
    name        : string        := "";
    alignment   : positive      := 1;
    permissions : permissions_t := read_and_write
  ) return buffer_t is
    constant c_base : natural := v_mem_pool.alloc_buf(memory.id, num_bytes, alignment);
  begin
    return (id => memory.id, base => c_base, n_bytes => num_bytes);
  end function allocate;

  function base_address(buf : buffer_t) return natural is
  begin
    return buf.base;
  end function base_address;

  function last_address(buf : buffer_t) return natural is
  begin
    if buf.n_bytes = 0 then
      return buf.base;
    end if;
    return buf.base + buf.n_bytes - 1;
  end function last_address;

  function num_bytes(buf : buffer_t) return natural is
  begin
    return buf.n_bytes;
  end function num_bytes;

  procedure write_byte(
    memory  : memory_t;
    address : natural;
    byte    : natural range 0 to 255
  ) is
  begin
    v_mem_pool.wr_byte(memory.id, address, byte);
  end procedure write_byte;

  impure function read_byte(
    memory  : memory_t;
    address : natural
  ) return natural is
  begin
    return v_mem_pool.rd_byte(memory.id, address);
  end function read_byte;

  procedure write_word(
    memory  : memory_t;
    address : natural;
    word    : std_logic_vector
  ) is
  begin
    v_mem_pool.wr_word(memory.id, address, word);
  end procedure write_word;

  impure function read_word(
    memory         : memory_t;
    address        : natural;
    bytes_per_word : positive
  ) return std_logic_vector is
  begin
    return v_mem_pool.rd_word(memory.id, address, bytes_per_word);
  end function read_word;

  procedure set_permissions(
    memory      : memory_t;
    address     : natural;
    n_bytes     : natural;
    permissions : permissions_t
  ) is
  begin
    null;
  end procedure set_permissions;

  procedure set_expected_byte(
    memory   : memory_t;
    address  : natural;
    expected : natural range 0 to 255
  ) is
  begin
    v_mem_pool.set_exp(memory.id, address, expected);
  end procedure set_expected_byte;

  procedure set_expected_word(
    memory   : memory_t;
    address  : natural;
    expected : std_logic_vector
  ) is
    constant c_nb : natural := expected'length / 8;
    constant c_w  : std_logic_vector(expected'length - 1 downto 0) := expected;
  begin
    for i in 0 to c_nb - 1 loop
      v_mem_pool.set_exp(memory.id, address + i, to_integer(unsigned(c_w(i * 8 + 7 downto i * 8))));
    end loop;
  end procedure set_expected_word;

  procedure check_expected_was_written(
    memory : memory_t
  ) is
  begin
    v_mem_pool.check_exp(memory.id);
  end procedure check_expected_was_written;

end package body memory_pkg;
