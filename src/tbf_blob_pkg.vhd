--------------------------------------------------------------------------------
-- tbf_blob_pkg.vhd
-- Heap of named byte blobs, identified by a positive id. Payloads can be
-- larger than a text script line, so a 1518-byte Ethernet frame does not have
-- to travel as hex on a `cmd` line. Storage goes through tbf_hal_pkg (the
-- portable in-memory arena, or the C arena when TBF_CAP_BLOB is set).
-- Load and save use `file of character` growing a scratch up to 2 MiB (the HAL
-- file loader uses the same cap). Lengths are tracked for every positive
-- id, growing past the initial 1024 slots. Analyse after the HAL body,
-- library tbf.
--------------------------------------------------------------------------------
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_hal_pkg.all;

package tbf_blob_pkg is

  constant c_tbf_blob_none : integer := 0;
  -- Default HAL slot used by this package.
  constant c_tbf_blob_slot : integer := 0;

  -- Copy data into a new blob and return its id (>= 1). tbf_fail on a bad
  -- payload or a full arena.
  impure function tbf_blob_put (data : t_tbf_u8) return integer;
  procedure tbf_blob_put (data : t_tbf_u8; id : out integer);

  -- Store data at an explicit positive id, replacing any previous payload.
  procedure tbf_blob_put_at (id : integer; data : t_tbf_u8);

  impure function tbf_blob_len (id : integer) return natural;
  -- n is the stored length. status is a TBF_HAL_* code.
  procedure tbf_blob_get (id : integer; data : out t_tbf_u8; n : out natural; status : out integer);

  procedure tbf_blob_save (id : integer; path : string);
  -- Load a file into a new blob and return its id.
  impure function tbf_blob_load (path : string) return integer;
  -- Load a file into an explicit id.
  procedure tbf_blob_load_at (id : integer; path : string);

  procedure tbf_blob_free (id : integer);
  procedure tbf_blob_clear;

  -- True when s is "blob:<positive-int>" (optional surrounding spaces are
  -- not accepted; the token is exact).
  impure function tbf_blob_is_ref (s : string) return boolean;
  impure function tbf_blob_ref_id (s : string) return integer;

end package tbf_blob_pkg;

package body tbf_blob_pkg is

  -- F1 tbf_shm_read_* returns min(dest, blob) and OK, so a 1-byte probe
  -- cannot recover the stored length. Track it here on put/load/free.
  -- The table grows past the initial 1024 slots; a fixed cap used to
  -- drop lengths for id > 1024 and the F1 probe then reported 1.
  -- F1 has no shm free either: a freed id is marked c_len_freed so its
  -- length stays 0 and a read reports NOBLOB instead of the stale bytes.
  constant c_len_init : integer := 1024;
  constant c_len_freed : integer := -1;
  constant c_scratch_max : integer := 2 * 1024 * 1024; -- 2 MiB
  type t_len_arr is array (natural range <>) of integer;
  type t_len_ptr is access t_len_arr;

  type t_ids is protected
    impure function next_id return integer;
    procedure note (id : integer);
    procedure set_len (id : integer; n : natural);
    impure function get_len (id : integer) return natural;
    impure function is_freed (id : integer) return boolean;
    procedure clear_id (id : integer);
    procedure reset;
  end protected t_ids;

  type t_ids is protected body
    variable v_next : integer := 1;
    variable v_len : t_len_ptr := null;

    procedure grow_to (id : integer) is
      variable n : integer;
      variable p : t_len_ptr;
    begin
      if id < 1 then
        return;
      end if;
      if v_len = null then
        n := c_len_init;
        if id > n then
          n := id;
        end if;
        v_len := new t_len_arr(1 to n);
        for i in v_len'range loop
          v_len(i) := 0;
        end loop;
        return;
      end if;
      if id <= v_len'high then
        return;
      end if;
      n := v_len'high;
      while n < id loop
        if n > 1073741823 then
          n := id;
          exit;
        end if;
        n := n * 2;
      end loop;
      if n < id then
        n := id;
      end if;
      p := new t_len_arr(1 to n);
      for i in p'range loop
        p(i) := 0;
      end loop;
      p(1 to v_len'high) := v_len.all;
      deallocate(v_len);
      v_len := p;
    end procedure grow_to;

    impure function next_id return integer is
      variable id : integer;
    begin
      id := v_next;
      v_next := v_next + 1;
      if v_next <= 0 then
        v_next := 1;
      end if;
      return id;
    end function next_id;
    procedure note (id : integer) is
    begin
      if id >= v_next then
        v_next := id + 1;
        if v_next <= 0 then
          v_next := 1;
        end if;
      end if;
    end procedure note;
    procedure set_len (id : integer; n : natural) is
    begin
      if id >= 1 then
        grow_to(id);
        v_len(id) := n;
      end if;
      note(id);
    end procedure set_len;
    impure function get_len (id : integer) return natural is
    begin
      if v_len /= null and id >= 1 and id <= v_len'high and v_len(id) > 0 then
        return v_len(id);
      end if;
      return 0;
    end function get_len;
    impure function is_freed (id : integer) return boolean is
    begin
      return v_len /= null and id >= 1 and id <= v_len'high and v_len(id) = c_len_freed;
    end function is_freed;
    procedure clear_id (id : integer) is
    begin
      -- Mark ids this package handed out or tracks; a stray huge id is
      -- not worth growing the table for (bounded at 1 Mi entries).
      if id >= 1 and ((v_len /= null and id <= v_len'high) or id < v_next or id <= 1048576) then
        grow_to(id);
        v_len(id) := c_len_freed;
      end if;
    end procedure clear_id;
    procedure reset is
    begin
      v_next := 1;
      if v_len /= null then
        deallocate(v_len);
        v_len := null;
      end if;
    end procedure reset;
  end protected body t_ids;

  shared variable g_ids : t_ids;

  procedure tbf_blob_put (data : t_tbf_u8; id : out integer) is
    variable st : integer;
    variable nid : integer;
  begin
    id := c_tbf_blob_none;
    if data'length = 0 then
      tbf_fail("tbf_blob_put: empty payload");
      return;
    end if;
    nid := g_ids.next_id;
    tbf_hal_write_u8(c_tbf_blob_slot, nid, data, st);
    if st /= TBF_HAL_OK then
      tbf_fail("tbf_blob_put: HAL status " & tbf_str(st));
      return;
    end if;
    g_ids.set_len(nid, data'length);
    id := nid;
  end procedure tbf_blob_put;

  impure function tbf_blob_put (data : t_tbf_u8) return integer is
    variable id : integer;
  begin
    tbf_blob_put(data, id);
    return id;
  end function tbf_blob_put;

  procedure tbf_blob_put_at (id : integer; data : t_tbf_u8) is
    variable st : integer;
  begin
    if id <= 0 then
      tbf_fail("tbf_blob_put_at: id must be positive");
      return;
    end if;
    if data'length = 0 then
      tbf_fail("tbf_blob_put_at: empty payload");
      return;
    end if;
    tbf_hal_write_u8(c_tbf_blob_slot, id, data, st);
    if st /= TBF_HAL_OK then
      tbf_fail("tbf_blob_put_at: HAL status " & tbf_str(st));
      return;
    end if;
    g_ids.set_len(id, data'length);
  end procedure tbf_blob_put_at;

  procedure tbf_blob_get (id : integer; data : out t_tbf_u8; n : out natural; status : out integer) is
    variable st : integer;
    variable cnt : integer;
  begin
    n := 0;
    status := TBF_HAL_ERR_ARG;
    if id <= 0 then
      return;
    end if;
    if g_ids.is_freed(id) then
      status := TBF_HAL_ERR_NOBLOB;
      return;
    end if;
    tbf_hal_read_u8(c_tbf_blob_slot, id, data, cnt, st);
    n := 0;
    if cnt > 0 then
      n := cnt;
    end if;
    status := st;
  end procedure tbf_blob_get;

  impure function tbf_blob_len (id : integer) return natural is
    variable buf : t_tbf_u8(0 to 0);
    variable n : integer := 0;
    variable st : integer;
    variable known : natural;
  begin
    if id <= 0 or g_ids.is_freed(id) then
      return 0;
    end if;
    known := g_ids.get_len(id);
    if known > 0 then
      return known;
    end if;
    -- Fallback for a blob written only through the HAL. Portable returns
    -- NOSPACE and the real length; F1 truncates and returns OK with n=1.
    tbf_hal_read_u8(c_tbf_blob_slot, id, buf, n, st);
    if st = TBF_HAL_ERR_NOSPACE and n > 0 then
      return n;
    end if;
    if st = TBF_HAL_OK and n > 0 then
      return n;
    end if;
    return 0;
  end function tbf_blob_len;

  procedure tbf_blob_save (id : integer; path : string) is
    variable n : natural;
    variable st : integer;
    type t_acc is access t_tbf_u8;
    variable p : t_acc;
  begin
    n := tbf_blob_len(id);
    if n = 0 then
      tbf_fail("tbf_blob_save: unknown or empty blob " & tbf_str(id));
      return;
    end if;
    p := new t_tbf_u8(0 to n - 1);
    tbf_blob_get(id, p.all, n, st);
    if st /= TBF_HAL_OK then
      deallocate(p);
      tbf_fail("tbf_blob_save: HAL status " & tbf_str(st));
      return;
    end if;
    tbf_hal_save_u8(path, p.all, st);
    deallocate(p);
    if st /= TBF_HAL_OK then
      tbf_fail("tbf_blob_save: cannot write " & path);
    end if;
  end procedure tbf_blob_save;

  procedure tbf_blob_load_at (id : integer; path : string) is
    type t_acc is access t_tbf_u8;
    variable p : t_acc;
    variable n : integer;
    variable st : integer;
  begin
    if id <= 0 then
      tbf_fail("tbf_blob_load_at: id must be positive");
      return;
    end if;
    -- Start at 64 KiB and grow up to 2 MiB when the HAL reports the real
    -- length with TBF_HAL_ERR_NOSPACE. Do not allocate 2 MiB up front:
    -- NVC's default heap cannot hold two 2 MiB t_tbf_u8 arrays.
    p := new t_tbf_u8(0 to 65535);
    tbf_hal_load_u8(path, p.all, n, st);
    if st = TBF_HAL_ERR_NOSPACE and n > p.all'length and n <= c_scratch_max then
      deallocate(p);
      p := new t_tbf_u8(0 to n - 1);
      tbf_hal_load_u8(path, p.all, n, st);
    end if;
    if st /= TBF_HAL_OK then
      deallocate(p);
      tbf_fail("tbf_blob_load: cannot read " & path & " status " & tbf_str(st));
      return;
    end if;
    tbf_blob_put_at(id, p(0 to n - 1));
    deallocate(p);
  end procedure tbf_blob_load_at;

  impure function tbf_blob_load (path : string) return integer is
    variable id : integer;
    type t_acc is access t_tbf_u8;
    variable p : t_acc;
    variable n : integer;
    variable st : integer;
  begin
    p := new t_tbf_u8(0 to 65535);
    tbf_hal_load_u8(path, p.all, n, st);
    if st = TBF_HAL_ERR_NOSPACE and n > p.all'length and n <= c_scratch_max then
      deallocate(p);
      p := new t_tbf_u8(0 to n - 1);
      tbf_hal_load_u8(path, p.all, n, st);
    end if;
    if st /= TBF_HAL_OK then
      deallocate(p);
      tbf_fail("tbf_blob_load: cannot read " & path & " status " & tbf_str(st));
      return c_tbf_blob_none;
    end if;
    id := tbf_blob_put(p(0 to n - 1));
    deallocate(p);
    return id;
  end function tbf_blob_load;

  procedure tbf_blob_free (id : integer) is
  begin
    if id > 0 then
      tbf_hal_free(c_tbf_blob_slot, id);
      g_ids.clear_id(id);
    end if;
  end procedure tbf_blob_free;

  procedure tbf_blob_clear is
  begin
    tbf_hal_clear(c_tbf_blob_slot);
    g_ids.reset;
  end procedure tbf_blob_clear;

  impure function tbf_blob_is_ref (s : string) return boolean is
  begin
    return tbf_blob_ref_id(s) > 0;
  end function tbf_blob_is_ref;

  impure function tbf_blob_ref_id (s : string) return integer is
    variable tmp : string(1 to s'length);
    variable v : integer := 0;
    variable any : boolean := false;
  begin
    if s'length < 6 then
      return 0;
    end if;
    tmp := s;
    if tmp(1 to 5) /= "blob:" then
      return 0;
    end if;
    for i in 6 to tmp'length loop
      if tmp(i) < '0' or tmp(i) > '9' then
        return 0;
      end if;
      v := v * 10 + (character'pos(tmp(i)) - character'pos('0'));
      any := true;
      if v <= 0 then
        return 0;
      end if;
    end loop;
    if not any then
      return 0;
    end if;
    return v;
  end function tbf_blob_ref_id;

end package body tbf_blob_pkg;
