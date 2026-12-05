--------------------------------------------------------------------------------
-- tbf_hal_nvc_body.vhd
-- VHPIDIRECT body of tbf_hal_pkg. Binds to the tbf_abi_v1 symbols exported
-- by fork NVC (see docs/reference/TBF_ABI.md): tbf_abi_version, tbf_abi_caps,
-- tbf_abi_wall_ns, and tbf_shm_*. When a capability bit is 0, the call
-- falls back to tbf_hal_mem_pkg / file of character. Analyse after
-- tbf_hal_mem_pkg, library tbf. The CLI compiles this body only for fork
-- NVC when --accel on is given, or auto when the binary reports --tbf-abi.
-- Never analyse it against a binary that lacks the symbols.
--------------------------------------------------------------------------------
use work.tbf_hal_mem_pkg.all;

package body tbf_hal_pkg is

  type t_tbf_i64 is range -9223372036854775807 - 1 to 9223372036854775807;
  constant c_2_32 : t_tbf_i64 := 4294967296;
  constant c_2_31 : t_tbf_i64 := 2147483648;

  -- F1 C status codes (docs/reference/TBF_ABI.md). The public HAL codes differ.
  constant c_C_NOT_ATTACHED : integer := -2;
  constant c_C_BAD_ARG      : integer := -3;
  constant c_C_NO_SPACE     : integer := -4;
  constant c_C_TIMEOUT      : integer := -5;
  constant c_C_IO           : integer := -6;
  constant c_C_BAD_MAGIC    : integer := -7;

  function tbf_abi_version return integer;
  attribute foreign of tbf_abi_version : function is "VHPIDIRECT tbf_abi_version";
  function tbf_abi_version return integer is
  begin
    return 0;
  end function tbf_abi_version;

  function tbf_abi_caps return t_tbf_i64;
  attribute foreign of tbf_abi_caps : function is "VHPIDIRECT tbf_abi_caps";
  function tbf_abi_caps return t_tbf_i64 is
  begin
    return 0;
  end function tbf_abi_caps;

  function tbf_abi_wall_ns return t_tbf_i64;
  attribute foreign of tbf_abi_wall_ns : function is "VHPIDIRECT tbf_abi_wall_ns";
  function tbf_abi_wall_ns return t_tbf_i64 is
  begin
    return 0;
  end function tbf_abi_wall_ns;

  function tbf_ckpt_enter (tag : string) return integer;
  attribute foreign of tbf_ckpt_enter : function is "VHPIDIRECT tbf_ckpt_enter";
  function tbf_ckpt_enter (tag : string) return integer is
  begin
    return TBF_HAL_ERR_CAP;
  end function tbf_ckpt_enter;

  -- VHPIDIRECT binding to tbf_abi_v1 tbf_fault_load. The VHDL name differs
  -- from the public wrapper so the capability check can run first.
  function tbf_fault_load_c (spec_json : string) return integer;
  attribute foreign of tbf_fault_load_c : function is "VHPIDIRECT tbf_fault_load";
  function tbf_fault_load_c (spec_json : string) return integer is
  begin
    return TBF_HAL_ERR_CAP;
  end function tbf_fault_load_c;

  function tbf_shm_attach (name : string; slot : integer) return integer;
  attribute foreign of tbf_shm_attach : function is "VHPIDIRECT tbf_shm_attach";
  function tbf_shm_attach (name : string; slot : integer) return integer is
  begin
    return TBF_HAL_ERR_CAP;
  end function tbf_shm_attach;

  function tbf_shm_write_f64 (slot : integer; blob_id : integer; buf : real_vector) return integer;
  attribute foreign of tbf_shm_write_f64 : function is "VHPIDIRECT tbf_shm_write_f64";
  function tbf_shm_write_f64 (slot : integer; blob_id : integer; buf : real_vector) return integer is
  begin
    return TBF_HAL_ERR_CAP;
  end function tbf_shm_write_f64;

  function tbf_shm_read_f64 (slot : integer; blob_id : integer; buf : real_vector) return integer;
  attribute foreign of tbf_shm_read_f64 : function is "VHPIDIRECT tbf_shm_read_f64";
  function tbf_shm_read_f64 (slot : integer; blob_id : integer; buf : real_vector) return integer is
  begin
    return TBF_HAL_ERR_CAP;
  end function tbf_shm_read_f64;

  function tbf_shm_write_i32 (slot : integer; blob_id : integer; buf : integer_vector) return integer;
  attribute foreign of tbf_shm_write_i32 : function is "VHPIDIRECT tbf_shm_write_i32";
  function tbf_shm_write_i32 (slot : integer; blob_id : integer; buf : integer_vector) return integer is
  begin
    return TBF_HAL_ERR_CAP;
  end function tbf_shm_write_i32;

  function tbf_shm_read_i32 (slot : integer; blob_id : integer; buf : integer_vector) return integer;
  attribute foreign of tbf_shm_read_i32 : function is "VHPIDIRECT tbf_shm_read_i32";
  function tbf_shm_read_i32 (slot : integer; blob_id : integer; buf : integer_vector) return integer is
  begin
    return TBF_HAL_ERR_CAP;
  end function tbf_shm_read_i32;

  function tbf_shm_write_u8 (slot : integer; blob_id : integer; buf : string) return integer;
  attribute foreign of tbf_shm_write_u8 : function is "VHPIDIRECT tbf_shm_write_u8";
  function tbf_shm_write_u8 (slot : integer; blob_id : integer; buf : string) return integer is
  begin
    return TBF_HAL_ERR_CAP;
  end function tbf_shm_write_u8;

  function tbf_shm_read_u8 (slot : integer; blob_id : integer; buf : string) return integer;
  attribute foreign of tbf_shm_read_u8 : function is "VHPIDIRECT tbf_shm_read_u8";
  function tbf_shm_read_u8 (slot : integer; blob_id : integer; buf : string) return integer is
  begin
    return TBF_HAL_ERR_CAP;
  end function tbf_shm_read_u8;

  function f_u32_to_int (u : t_tbf_i64) return integer is
  begin
    if u >= c_2_31 then
      return integer(u - c_2_31) - 2147483647 - 1;
    end if;
    return integer(u);
  end function f_u32_to_int;

  procedure p_split64 (v : t_tbf_i64; lo : out integer; hi : out integer) is
    variable x : t_tbf_i64;
  begin
    -- caps and wall_ns are non-negative. A negative value is reported as 0, 0.
    if v < 0 then
      lo := 0;
      hi := 0;
      return;
    end if;
    x := v;
    hi := f_u32_to_int(x / c_2_32);
    lo := f_u32_to_int(x rem c_2_32);
  end procedure p_split64;

  function f_map_write (rc : integer) return integer is
  begin
    if rc >= 0 then
      return TBF_HAL_OK;
    elsif rc = c_C_NOT_ATTACHED then
      return TBF_HAL_ERR_NOSLOT;
    elsif rc = c_C_BAD_ARG then
      return TBF_HAL_ERR_ARG;
    elsif rc = c_C_NO_SPACE then
      return TBF_HAL_ERR_NOSPACE;
    elsif rc = c_C_BAD_MAGIC then
      return TBF_HAL_ERR_VERSION;
    else
      return TBF_HAL_ERR_IO;
    end if;
  end function f_map_write;

  -- Reads of a missing blob come back as C BAD_ARG. After the VHDL side has
  -- already rejected id <= 0, map that to NOBLOB so the HAL contract holds.
  -- Existing rigs do not call attach. If this slot is not yet attached,
  -- open the default mapping and retry once. Do not attach when the slot
  -- is already attached to a caller-chosen name.
  procedure p_attach_default (slot : integer; rc : inout integer) is
    variable att : integer;
  begin
    if rc /= c_C_NOT_ATTACHED then
      return;
    end if;
    att := tbf_shm_attach("tbf_hal", slot);
    rc := att;
  end procedure p_attach_default;

  function f_map_read (rc : integer) return integer is
  begin
    if rc >= 0 then
      return TBF_HAL_OK;
    elsif rc = c_C_BAD_ARG then
      return TBF_HAL_ERR_NOBLOB;
    else
      return f_map_write(rc);
    end if;
  end function f_map_read;

  function f_u8_to_string (buf : t_tbf_u8) return string is
    variable s : string(1 to buf'length);
    variable k : natural := 1;
  begin
    for i in buf'range loop
      s(k) := character'val(buf(i));
      k := k + 1;
    end loop;
    return s;
  end function f_u8_to_string;

  procedure tbf_hal_caps (lo : out integer; hi : out integer) is
  begin
    p_split64(tbf_abi_caps, lo, hi);
  end procedure tbf_hal_caps;

  impure function tbf_hal_caps return integer is
    variable lo, hi : integer;
  begin
    p_split64(tbf_abi_caps, lo, hi);
    if lo < 0 then
      return (lo + 1) + 2147483647;
    end if;
    return lo;
  end function tbf_hal_caps;

  impure function tbf_hal_has (bit_index : natural) return boolean is
    variable caps : t_tbf_i64;
    variable p : t_tbf_i64;
  begin
    -- t_tbf_i64 is signed: 2**63 overflows (max is 2**63-1). Bit 63 is the
    -- sign bit and cannot be set on a non-negative caps word anyway.
    if bit_index > 62 then
      return false;
    end if;
    caps := tbf_abi_caps;
    if caps < 0 then
      return false;
    end if;
    p := 1;
    for i in 1 to bit_index loop
      p := p * 2;
    end loop;
    return (caps / p) rem 2 = 1;
  end function tbf_hal_has;

  procedure tbf_hal_wall_ns (lo : out integer; hi : out integer) is
  begin
    if tbf_hal_has(TBF_CAP_WALL) then
      p_split64(tbf_abi_wall_ns, lo, hi);
    else
      lo := 0;
      hi := 0;
    end if;
  end procedure tbf_hal_wall_ns;

  procedure tbf_hal_attach (name : string; slot : integer; status : out integer) is
    variable rc : integer;
  begin
    if tbf_hal_has(TBF_CAP_SHM) then
      rc := tbf_shm_attach(name, slot);
      status := f_map_write(rc);
    else
      status := TBF_HAL_OK;
    end if;
  end procedure tbf_hal_attach;

  procedure tbf_hal_write_f64 (slot : integer; blob_id : integer; buf : real_vector; status : out integer) is
    variable rc : integer;
  begin
    if blob_id <= 0 then
      status := TBF_HAL_ERR_ARG;
      return;
    end if;
    if tbf_hal_has(TBF_CAP_SHM) or tbf_hal_has(TBF_CAP_BLOB) then
      rc := tbf_shm_write_f64(slot, blob_id, buf);
      if rc = c_C_NOT_ATTACHED then
        p_attach_default(slot, rc);
        if rc >= 0 then
          rc := tbf_shm_write_f64(slot, blob_id, buf);
        end if;
      end if;
      if rc /= TBF_HAL_ERR_CAP then
        status := f_map_write(rc);
        return;
      end if;
    end if;
    tbf_hal_mem_write_f64(slot, blob_id, buf, status);
  end procedure tbf_hal_write_f64;

  procedure tbf_hal_read_f64 (slot : integer; blob_id : integer; buf : out real_vector; n : out integer; status : out integer) is
    variable rc : integer;
    variable tmp : real_vector(buf'range);
  begin
    n := 0;
    if blob_id <= 0 then
      status := TBF_HAL_ERR_ARG;
      return;
    end if;
    if tbf_hal_has(TBF_CAP_SHM) or tbf_hal_has(TBF_CAP_BLOB) then
      tmp := (others => 0.0);
      rc := tbf_shm_read_f64(slot, blob_id, tmp);
      if rc = c_C_NOT_ATTACHED then
        p_attach_default(slot, rc);
        if rc >= 0 then
          rc := tbf_shm_read_f64(slot, blob_id, tmp);
        end if;
      end if;
      if rc /= TBF_HAL_ERR_CAP then
        status := f_map_read(rc);
        if rc >= 0 then
          buf := tmp;
          n := rc;
        end if;
        return;
      end if;
    end if;
    tbf_hal_mem_read_f64(slot, blob_id, buf, n, status);
  end procedure tbf_hal_read_f64;

  procedure tbf_hal_write_i32 (slot : integer; blob_id : integer; buf : integer_vector; status : out integer) is
    variable rc : integer;
  begin
    if blob_id <= 0 then
      status := TBF_HAL_ERR_ARG;
      return;
    end if;
    if tbf_hal_has(TBF_CAP_SHM) or tbf_hal_has(TBF_CAP_BLOB) then
      rc := tbf_shm_write_i32(slot, blob_id, buf);
      if rc = c_C_NOT_ATTACHED then
        p_attach_default(slot, rc);
        if rc >= 0 then
          rc := tbf_shm_write_i32(slot, blob_id, buf);
        end if;
      end if;
      if rc /= TBF_HAL_ERR_CAP then
        status := f_map_write(rc);
        return;
      end if;
    end if;
    tbf_hal_mem_write_i32(slot, blob_id, buf, status);
  end procedure tbf_hal_write_i32;

  procedure tbf_hal_read_i32 (slot : integer; blob_id : integer; buf : out integer_vector; n : out integer; status : out integer) is
    variable rc : integer;
    variable tmp : integer_vector(buf'range);
  begin
    n := 0;
    if blob_id <= 0 then
      status := TBF_HAL_ERR_ARG;
      return;
    end if;
    if tbf_hal_has(TBF_CAP_SHM) or tbf_hal_has(TBF_CAP_BLOB) then
      tmp := (others => 0);
      rc := tbf_shm_read_i32(slot, blob_id, tmp);
      if rc = c_C_NOT_ATTACHED then
        p_attach_default(slot, rc);
        if rc >= 0 then
          rc := tbf_shm_read_i32(slot, blob_id, tmp);
        end if;
      end if;
      if rc /= TBF_HAL_ERR_CAP then
        status := f_map_read(rc);
        if rc >= 0 then
          buf := tmp;
          n := rc;
        end if;
        return;
      end if;
    end if;
    tbf_hal_mem_read_i32(slot, blob_id, buf, n, status);
  end procedure tbf_hal_read_i32;

  procedure tbf_hal_write_u8 (slot : integer; blob_id : integer; buf : t_tbf_u8; status : out integer) is
    variable rc : integer;
  begin
    if blob_id <= 0 then
      status := TBF_HAL_ERR_ARG;
      return;
    end if;
    if tbf_hal_has(TBF_CAP_SHM) or tbf_hal_has(TBF_CAP_BLOB) then
      rc := tbf_shm_write_u8(slot, blob_id, f_u8_to_string(buf));
      if rc = c_C_NOT_ATTACHED then
        p_attach_default(slot, rc);
        if rc >= 0 then
          rc := tbf_shm_write_u8(slot, blob_id, f_u8_to_string(buf));
        end if;
      end if;
      if rc /= TBF_HAL_ERR_CAP then
        status := f_map_write(rc);
        return;
      end if;
    end if;
    tbf_hal_mem_write_u8(slot, blob_id, buf, status);
  end procedure tbf_hal_write_u8;

  procedure tbf_hal_read_u8 (slot : integer; blob_id : integer; buf : out t_tbf_u8; n : out integer; status : out integer) is
    variable rc : integer;
    variable s : string(1 to buf'length);
    variable k : natural;
  begin
    n := 0;
    if blob_id <= 0 then
      status := TBF_HAL_ERR_ARG;
      return;
    end if;
    if tbf_hal_has(TBF_CAP_SHM) or tbf_hal_has(TBF_CAP_BLOB) then
      s := (others => character'val(0));
      rc := tbf_shm_read_u8(slot, blob_id, s);
      if rc = c_C_NOT_ATTACHED then
        p_attach_default(slot, rc);
        if rc >= 0 then
          rc := tbf_shm_read_u8(slot, blob_id, s);
        end if;
      end if;
      if rc /= TBF_HAL_ERR_CAP then
        status := f_map_read(rc);
        if rc >= 0 then
          k := 1;
          for i in buf'range loop
            if k <= rc then
              buf(i) := character'pos(s(k));
            end if;
            k := k + 1;
          end loop;
          n := rc;
        end if;
        return;
      end if;
    end if;
    tbf_hal_mem_read_u8(slot, blob_id, buf, n, status);
  end procedure tbf_hal_read_u8;

  procedure tbf_hal_save_u8 (path : string; buf : t_tbf_u8; status : out integer) is
  begin
    tbf_hal_file_save_u8(path, buf, status);
  end procedure tbf_hal_save_u8;

  procedure tbf_hal_load_u8 (path : string; buf : out t_tbf_u8; n : out integer; status : out integer) is
  begin
    tbf_hal_file_load_u8(path, buf, n, status);
  end procedure tbf_hal_load_u8;

  procedure tbf_hal_free (slot : integer; blob_id : integer) is
  begin
    -- F1 has no shm free; this clears only the portable fallback arena.
    tbf_hal_mem_free(slot, blob_id);
  end procedure tbf_hal_free;

  procedure tbf_hal_clear (slot : integer) is
  begin
    tbf_hal_mem_clear(slot);
  end procedure tbf_hal_clear;

  procedure tbf_hal_checkpoint (tag : string; status : out integer) is
    variable rc : integer;
  begin
    if tbf_hal_has(TBF_CAP_CKPT) then
      rc := tbf_ckpt_enter(tag);
      status := rc;
    else
      status := TBF_HAL_OK;
    end if;
  end procedure tbf_hal_checkpoint;

  procedure tbf_checkpoint (tag : string) is
    variable st : integer;
  begin
    tbf_hal_checkpoint(tag, st);
  end procedure tbf_checkpoint;

  procedure tbf_checkpoint (tag : string; slot : out integer) is
  begin
    tbf_hal_checkpoint(tag, slot);
  end procedure tbf_checkpoint;

  impure function tbf_fault_load (spec_json : string) return integer is
  begin
    if tbf_hal_has(TBF_CAP_FAULT) then
      return tbf_fault_load_c(spec_json);
    end if;
    return TBF_HAL_ERR_CAP;
  end function tbf_fault_load;

end package body tbf_hal_pkg;
