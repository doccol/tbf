--------------------------------------------------------------------------------
-- tbf_hal_mem_pkg.vhd
-- In-memory blob arena used by both HAL bodies as the portable backend.
-- Not a user-facing package. Analyse after tbf_hal_pkg, library tbf.
--------------------------------------------------------------------------------
use work.tbf_hal_pkg.all;

package tbf_hal_mem_pkg is

  procedure tbf_hal_mem_write_f64 (slot : integer; blob_id : integer; buf : real_vector; status : out integer);
  procedure tbf_hal_mem_read_f64  (slot : integer; blob_id : integer; buf : out real_vector; n : out integer; status : out integer);
  procedure tbf_hal_mem_write_i32 (slot : integer; blob_id : integer; buf : integer_vector; status : out integer);
  procedure tbf_hal_mem_read_i32  (slot : integer; blob_id : integer; buf : out integer_vector; n : out integer; status : out integer);
  procedure tbf_hal_mem_write_u8  (slot : integer; blob_id : integer; buf : t_tbf_u8; status : out integer);
  procedure tbf_hal_mem_read_u8   (slot : integer; blob_id : integer; buf : out t_tbf_u8; n : out integer; status : out integer);
  procedure tbf_hal_mem_free (slot : integer; blob_id : integer);
  procedure tbf_hal_mem_clear (slot : integer);

  procedure tbf_hal_file_save_u8 (path : string; buf : t_tbf_u8; status : out integer);
  procedure tbf_hal_file_load_u8 (path : string; buf : out t_tbf_u8; n : out integer; status : out integer);

end package tbf_hal_mem_pkg;

use std.textio.all;
use work.tbf_hal_pkg.all;

package body tbf_hal_mem_pkg is

  constant c_kind_u8  : integer := 1;
  constant c_kind_i32 : integer := 2;
  constant c_kind_f64 : integer := 3;
  constant c_max_n    : natural := 262144;
  constant c_file_max : natural := 2 * 1024 * 1024; -- 2 MiB, matches tbf_blob_pkg scratch
  -- The entry table starts at c_cap_init and doubles when full, so a long
  -- flow can keep more than 1024 blobs live (it used to return NOSPACE).
  constant c_cap_init : natural := 1024;

  type t_u8_acc is access t_tbf_u8;
  type t_i32_acc is access integer_vector;
  type t_f64_acc is access real_vector;

  type t_ent is record
    used : boolean;
    slot : integer;
    id   : integer;
    kind : integer;
    n    : natural;
    u8   : t_u8_acc;
    i32  : t_i32_acc;
    f64  : t_f64_acc;
  end record;

  type t_tab is array (natural range <>) of t_ent;
  type t_tab_acc is access t_tab;

  type t_arena is protected
    procedure write_f64 (slot : integer; blob_id : integer; buf : real_vector; status : out integer);
    procedure read_f64  (slot : integer; blob_id : integer; buf : out real_vector; n : out integer; status : out integer);
    procedure write_i32 (slot : integer; blob_id : integer; buf : integer_vector; status : out integer);
    procedure read_i32  (slot : integer; blob_id : integer; buf : out integer_vector; n : out integer; status : out integer);
    procedure write_u8  (slot : integer; blob_id : integer; buf : t_tbf_u8; status : out integer);
    procedure read_u8   (slot : integer; blob_id : integer; buf : out t_tbf_u8; n : out integer; status : out integer);
    procedure free (slot : integer; blob_id : integer);
    procedure clear (slot : integer);
  end protected t_arena;

  type t_arena is protected body

    variable v_tab : t_tab_acc := new t_tab'(0 to c_cap_init - 1 =>
      (used => false, slot => 0, id => 0, kind => 0, n => 0,
      u8 => null, i32 => null, f64 => null));
    variable v_cap : natural := c_cap_init;

    -- Double the table. Entries keep their index, so ids already stored
    -- stay where f_find looks for them.
    procedure p_grow is
      variable nt : t_tab_acc;
    begin
      nt := new t_tab'(0 to 2 * v_cap - 1 =>
        (used => false, slot => 0, id => 0, kind => 0, n => 0,
          u8 => null, i32 => null, f64 => null));
      for i in 0 to v_cap - 1 loop
        nt(i) := v_tab(i);
      end loop;
      deallocate(v_tab);
      v_tab := nt;
      v_cap := 2 * v_cap;
    end procedure p_grow;

    procedure p_drop (i : natural) is
    begin
      if v_tab(i).u8 /= null then
        deallocate(v_tab(i).u8);
        v_tab(i).u8 := null;
      end if;
      if v_tab(i).i32 /= null then
        deallocate(v_tab(i).i32);
        v_tab(i).i32 := null;
      end if;
      if v_tab(i).f64 /= null then
        deallocate(v_tab(i).f64);
        v_tab(i).f64 := null;
      end if;
      v_tab(i).used := false;
      v_tab(i).n := 0;
      v_tab(i).kind := 0;
    end procedure p_drop;

    impure function f_find (slot : integer; blob_id : integer) return integer is
    begin
      for i in 0 to v_cap - 1 loop
        if v_tab(i).used and v_tab(i).slot = slot and v_tab(i).id = blob_id then
          return i;
        end if;
      end loop;
      return -1;
    end function f_find;

    impure function f_claim (slot : integer; blob_id : integer) return integer is
      variable i : integer;
    begin
      i := f_find(slot, blob_id);
      if i >= 0 then
        p_drop(i);
        return i;
      end if;
      for k in 0 to v_cap - 1 loop
        if not v_tab(k).used then
          return k;
        end if;
      end loop;
      i := v_cap;
      p_grow;
      return i;
    end function f_claim;

    procedure write_f64 (slot : integer; blob_id : integer; buf : real_vector; status : out integer) is
      variable i : integer;
      variable acc : t_f64_acc;
    begin
      status := TBF_HAL_ERR_ARG;
      if blob_id <= 0 or buf'length < 1 or buf'length > c_max_n then
        return;
      end if;
      i := f_claim(slot, blob_id);
      if i < 0 then
        status := TBF_HAL_ERR_NOSPACE;
        return;
      end if;
      acc := new real_vector(0 to buf'length - 1);
      for k in 0 to buf'length - 1 loop
        acc(k) := buf(buf'low + k);
      end loop;
      v_tab(i).used := true;
      v_tab(i).slot := slot;
      v_tab(i).id := blob_id;
      v_tab(i).kind := c_kind_f64;
      v_tab(i).n := buf'length;
      v_tab(i).f64 := acc;
      status := TBF_HAL_OK;
    end procedure write_f64;

    procedure read_f64 (slot : integer; blob_id : integer; buf : out real_vector; n : out integer; status : out integer) is
      variable i : integer;
      variable take : natural;
    begin
      n := 0;
      status := TBF_HAL_ERR_NOBLOB;
      if blob_id <= 0 then
        status := TBF_HAL_ERR_ARG;
        return;
      end if;
      i := f_find(slot, blob_id);
      if i < 0 then
        return;
      end if;
      if v_tab(i).kind /= c_kind_f64 then
        status := TBF_HAL_ERR_ARG;
        return;
      end if;
      n := v_tab(i).n;
      if buf'length < v_tab(i).n then
        status := TBF_HAL_ERR_NOSPACE;
        return;
      end if;
      take := v_tab(i).n;
      for k in 0 to take - 1 loop
        buf(buf'low + k) := v_tab(i).f64(k);
      end loop;
      status := TBF_HAL_OK;
    end procedure read_f64;

    procedure write_i32 (slot : integer; blob_id : integer; buf : integer_vector; status : out integer) is
      variable i : integer;
      variable acc : t_i32_acc;
    begin
      status := TBF_HAL_ERR_ARG;
      if blob_id <= 0 or buf'length < 1 or buf'length > c_max_n then
        return;
      end if;
      i := f_claim(slot, blob_id);
      if i < 0 then
        status := TBF_HAL_ERR_NOSPACE;
        return;
      end if;
      acc := new integer_vector(0 to buf'length - 1);
      for k in 0 to buf'length - 1 loop
        acc(k) := buf(buf'low + k);
      end loop;
      v_tab(i).used := true;
      v_tab(i).slot := slot;
      v_tab(i).id := blob_id;
      v_tab(i).kind := c_kind_i32;
      v_tab(i).n := buf'length;
      v_tab(i).i32 := acc;
      status := TBF_HAL_OK;
    end procedure write_i32;

    procedure read_i32 (slot : integer; blob_id : integer; buf : out integer_vector; n : out integer; status : out integer) is
      variable i : integer;
      variable take : natural;
    begin
      n := 0;
      status := TBF_HAL_ERR_NOBLOB;
      if blob_id <= 0 then
        status := TBF_HAL_ERR_ARG;
        return;
      end if;
      i := f_find(slot, blob_id);
      if i < 0 then
        return;
      end if;
      if v_tab(i).kind /= c_kind_i32 then
        status := TBF_HAL_ERR_ARG;
        return;
      end if;
      n := v_tab(i).n;
      if buf'length < v_tab(i).n then
        status := TBF_HAL_ERR_NOSPACE;
        return;
      end if;
      take := v_tab(i).n;
      for k in 0 to take - 1 loop
        buf(buf'low + k) := v_tab(i).i32(k);
      end loop;
      status := TBF_HAL_OK;
    end procedure read_i32;

    procedure write_u8 (slot : integer; blob_id : integer; buf : t_tbf_u8; status : out integer) is
      variable i : integer;
      variable acc : t_u8_acc;
    begin
      status := TBF_HAL_ERR_ARG;
      if blob_id <= 0 or buf'length < 1 or buf'length > c_max_n then
        return;
      end if;
      i := f_claim(slot, blob_id);
      if i < 0 then
        status := TBF_HAL_ERR_NOSPACE;
        return;
      end if;
      acc := new t_tbf_u8(0 to buf'length - 1);
      for k in 0 to buf'length - 1 loop
        acc(k) := buf(buf'low + k);
      end loop;
      v_tab(i).used := true;
      v_tab(i).slot := slot;
      v_tab(i).id := blob_id;
      v_tab(i).kind := c_kind_u8;
      v_tab(i).n := buf'length;
      v_tab(i).u8 := acc;
      status := TBF_HAL_OK;
    end procedure write_u8;

    procedure read_u8 (slot : integer; blob_id : integer; buf : out t_tbf_u8; n : out integer; status : out integer) is
      variable i : integer;
      variable take : natural;
    begin
      n := 0;
      status := TBF_HAL_ERR_NOBLOB;
      if blob_id <= 0 then
        status := TBF_HAL_ERR_ARG;
        return;
      end if;
      i := f_find(slot, blob_id);
      if i < 0 then
        return;
      end if;
      if v_tab(i).kind /= c_kind_u8 then
        status := TBF_HAL_ERR_ARG;
        return;
      end if;
      n := v_tab(i).n;
      if buf'length < v_tab(i).n then
        status := TBF_HAL_ERR_NOSPACE;
        return;
      end if;
      take := v_tab(i).n;
      for k in 0 to take - 1 loop
        buf(buf'low + k) := v_tab(i).u8(k);
      end loop;
      status := TBF_HAL_OK;
    end procedure read_u8;

    procedure free (slot : integer; blob_id : integer) is
      variable i : integer;
    begin
      i := f_find(slot, blob_id);
      if i >= 0 then
        p_drop(i);
      end if;
    end procedure free;

    procedure clear (slot : integer) is
    begin
      for i in 0 to v_cap - 1 loop
        if v_tab(i).used and v_tab(i).slot = slot then
          p_drop(i);
        end if;
      end loop;
    end procedure clear;

  end protected body t_arena;

  shared variable g_arena : t_arena;

  procedure tbf_hal_mem_write_f64 (slot : integer; blob_id : integer; buf : real_vector; status : out integer) is
  begin
    g_arena.write_f64(slot, blob_id, buf, status);
  end procedure tbf_hal_mem_write_f64;

  procedure tbf_hal_mem_read_f64 (slot : integer; blob_id : integer; buf : out real_vector; n : out integer; status : out integer) is
  begin
    g_arena.read_f64(slot, blob_id, buf, n, status);
  end procedure tbf_hal_mem_read_f64;

  procedure tbf_hal_mem_write_i32 (slot : integer; blob_id : integer; buf : integer_vector; status : out integer) is
  begin
    g_arena.write_i32(slot, blob_id, buf, status);
  end procedure tbf_hal_mem_write_i32;

  procedure tbf_hal_mem_read_i32 (slot : integer; blob_id : integer; buf : out integer_vector; n : out integer; status : out integer) is
  begin
    g_arena.read_i32(slot, blob_id, buf, n, status);
  end procedure tbf_hal_mem_read_i32;

  procedure tbf_hal_mem_write_u8 (slot : integer; blob_id : integer; buf : t_tbf_u8; status : out integer) is
  begin
    g_arena.write_u8(slot, blob_id, buf, status);
  end procedure tbf_hal_mem_write_u8;

  procedure tbf_hal_mem_read_u8 (slot : integer; blob_id : integer; buf : out t_tbf_u8; n : out integer; status : out integer) is
  begin
    g_arena.read_u8(slot, blob_id, buf, n, status);
  end procedure tbf_hal_mem_read_u8;

  procedure tbf_hal_mem_free (slot : integer; blob_id : integer) is
  begin
    g_arena.free(slot, blob_id);
  end procedure tbf_hal_mem_free;

  procedure tbf_hal_mem_clear (slot : integer) is
  begin
    g_arena.clear(slot);
  end procedure tbf_hal_mem_clear;

  procedure tbf_hal_file_save_u8 (path : string; buf : t_tbf_u8; status : out integer) is
    type t_bin is file of character;
    file f : t_bin;
    variable st : file_open_status;
  begin
    status := TBF_HAL_ERR_ARG;
    if path'length = 0 or buf'length < 1 then
      return;
    end if;
    file_open(st, f, path, write_mode);
    if st /= open_ok then
      status := TBF_HAL_ERR_IO;
      return;
    end if;
    for i in 0 to buf'length - 1 loop
      write(f, character'val(buf(buf'low + i)));
    end loop;
    file_close(f);
    status := TBF_HAL_OK;
  end procedure tbf_hal_file_save_u8;

  procedure tbf_hal_file_load_u8 (path : string; buf : out t_tbf_u8; n : out integer; status : out integer) is
    type t_bin is file of character;
    file f : t_bin;
    variable st : file_open_status;
    variable c : character;
    variable cnt : integer := 0;
    variable cap : integer;
    variable acc, tmp : t_u8_acc;
  begin
    n := 0;
    status := TBF_HAL_ERR_ARG;
    if path'length = 0 then
      return;
    end if;
    file_open(st, f, path, read_mode);
    if st /= open_ok then
      status := TBF_HAL_ERR_IO;
      return;
    end if;
    -- Grow from 64 KiB rather than allocating the 2 MiB cap up front
    -- (NVC's default 16 MiB heap stores each t_tbf_u8 in several bytes).
    cap := 65536;
    if cap > c_file_max then
      cap := c_file_max;
    end if;
    acc := new t_tbf_u8(0 to cap - 1);
    while not endfile(f) loop
      if cnt >= cap then
        if cap >= c_file_max then
          n := cnt;
          deallocate(acc);
          file_close(f);
          status := TBF_HAL_ERR_NOSPACE;
          return;
        end if;
        cap := cap * 2;
        if cap > c_file_max then
          cap := c_file_max;
        end if;
        tmp := new t_tbf_u8(0 to cap - 1);
        for i in 0 to cnt - 1 loop
          tmp(i) := acc(i);
        end loop;
        deallocate(acc);
        acc := tmp;
      end if;
      read(f, c);
      acc(cnt) := character'pos(c);
      cnt := cnt + 1;
    end loop;
    file_close(f);
    n := cnt;
    if cnt = 0 then
      deallocate(acc);
      status := TBF_HAL_ERR_ARG;
      return;
    end if;
    if buf'length < cnt then
      deallocate(acc);
      status := TBF_HAL_ERR_NOSPACE;
      return;
    end if;
    for i in 0 to cnt - 1 loop
      buf(buf'low + i) := acc(i);
    end loop;
    deallocate(acc);
    status := TBF_HAL_OK;
  end procedure tbf_hal_file_load_u8;

end package body tbf_hal_mem_pkg;
