--------------------------------------------------------------------------------
-- tbf_hal_portable_body.vhd
-- Pure VHDL body of tbf_hal_pkg. caps and wall are 0. Blobs live in
-- tbf_hal_mem_pkg and files use `file of character`. Analyse after
-- tbf_hal_mem_pkg, library tbf. Compiled for GHDL, Questa, stock NVC, and
-- fork NVC when --accel is off or --tbf-abi is absent.
--------------------------------------------------------------------------------
use work.tbf_hal_mem_pkg.all;

package body tbf_hal_pkg is

  procedure tbf_hal_caps (lo : out integer; hi : out integer) is
  begin
    lo := 0;
    hi := 0;
  end procedure tbf_hal_caps;

  impure function tbf_hal_caps return integer is
  begin
    return 0;
  end function tbf_hal_caps;

  impure function tbf_hal_has (bit_index : natural) return boolean is
  begin
    return false;
  end function tbf_hal_has;

  procedure tbf_hal_wall_ns (lo : out integer; hi : out integer) is
  begin
    lo := 0;
    hi := 0;
  end procedure tbf_hal_wall_ns;

  procedure tbf_hal_attach (name : string; slot : integer; status : out integer) is
  begin
    status := TBF_HAL_OK;
  end procedure tbf_hal_attach;

  procedure tbf_hal_write_f64 (slot : integer; blob_id : integer; buf : real_vector; status : out integer) is
  begin
    tbf_hal_mem_write_f64(slot, blob_id, buf, status);
  end procedure tbf_hal_write_f64;

  procedure tbf_hal_read_f64 (slot : integer; blob_id : integer; buf : out real_vector; n : out integer; status : out integer) is
  begin
    tbf_hal_mem_read_f64(slot, blob_id, buf, n, status);
  end procedure tbf_hal_read_f64;

  procedure tbf_hal_write_i32 (slot : integer; blob_id : integer; buf : integer_vector; status : out integer) is
  begin
    tbf_hal_mem_write_i32(slot, blob_id, buf, status);
  end procedure tbf_hal_write_i32;

  procedure tbf_hal_read_i32 (slot : integer; blob_id : integer; buf : out integer_vector; n : out integer; status : out integer) is
  begin
    tbf_hal_mem_read_i32(slot, blob_id, buf, n, status);
  end procedure tbf_hal_read_i32;

  procedure tbf_hal_write_u8 (slot : integer; blob_id : integer; buf : t_tbf_u8; status : out integer) is
  begin
    tbf_hal_mem_write_u8(slot, blob_id, buf, status);
  end procedure tbf_hal_write_u8;

  procedure tbf_hal_read_u8 (slot : integer; blob_id : integer; buf : out t_tbf_u8; n : out integer; status : out integer) is
  begin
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
    tbf_hal_mem_free(slot, blob_id);
  end procedure tbf_hal_free;

  procedure tbf_hal_clear (slot : integer) is
  begin
    tbf_hal_mem_clear(slot);
  end procedure tbf_hal_clear;

  procedure tbf_hal_checkpoint (tag : string; status : out integer) is
  begin
    status := TBF_HAL_OK;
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
    return TBF_HAL_ERR_CAP;
  end function tbf_fault_load;

end package body tbf_hal_pkg;
