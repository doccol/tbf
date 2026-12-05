--------------------------------------------------------------------------------
-- tbf_hal_pkg.vhd
-- Frozen HAL specification for tbf (library tbf). Two bodies exist; the CLI
-- compiles exactly one:
--   tbf_hal_portable_body.vhd  pure VHDL, caps=0, file of character / memory
--   tbf_hal_nvc_body.vhd       VHPIDIRECT bindings to tbf_abi_v1, with the
--                              portable backend as a capability-gated fallback
-- The package itself has no C and no foreign attributes. See docs/design/HAL.md and
-- docs/reference/TBF_ABI.md. Analyse first among the HAL files, library tbf.
--------------------------------------------------------------------------------
package tbf_hal_pkg is

  -- Capability bit indices, matching TBF_CAP_* in docs/reference/TBF_ABI.md.
  constant TBF_CAP_SHM     : natural := 0;
  constant TBF_CAP_BLOB    : natural := 1;
  constant TBF_CAP_WALL    : natural := 2;
  constant TBF_CAP_CKPT    : natural := 3;
  constant TBF_CAP_COV_SHM : natural := 4;
  constant TBF_CAP_FAULT   : natural := 5;
  constant TBF_CAP_CONE    : natural := 6;
  constant TBF_CAP_XGUARD  : natural := 7;
  constant TBF_CAP_NET     : natural := 8;

  -- Status codes, matching TBF_ABI_* in docs/reference/TBF_ABI.md.
  constant TBF_HAL_OK          : integer := 0;
  constant TBF_HAL_ERR_CAP     : integer := -1;
  constant TBF_HAL_ERR_ARG     : integer := -2;
  constant TBF_HAL_ERR_IO      : integer := -3;
  constant TBF_HAL_ERR_NOSLOT  : integer := -4;
  constant TBF_HAL_ERR_NOBLOB  : integer := -5;
  constant TBF_HAL_ERR_NOSPACE : integer := -6;
  constant TBF_HAL_ERR_VERSION : integer := -7;

  -- Byte payload. Values outside 0 to 255 are rejected on write.
  type t_tbf_u8 is array (natural range <>) of natural range 0 to 255;

  -- 64-bit values are two 32-bit two's-complement bit-patterns (lo = bits
  -- 31:0, hi = bits 63:32). The portable body returns 0, 0 for both.
  procedure tbf_hal_caps (lo : out integer; hi : out integer);
  -- Low 31 bits of the mask, convenient for tests. Portable body returns 0.
  impure function tbf_hal_caps return integer;
  impure function tbf_hal_has (bit_index : natural) return boolean;

  procedure tbf_hal_wall_ns (lo : out integer; hi : out integer);

  -- Portable body: no-op, returns TBF_HAL_OK and ignores name. Slot 0 is the
  -- default in-memory slot.
  procedure tbf_hal_attach (name : string; slot : integer; status : out integer);

  procedure tbf_hal_write_f64 (slot : integer; blob_id : integer; buf : real_vector; status : out integer);
  procedure tbf_hal_read_f64  (slot : integer; blob_id : integer; buf : out real_vector; n : out integer; status : out integer);
  procedure tbf_hal_write_i32 (slot : integer; blob_id : integer; buf : integer_vector; status : out integer);
  procedure tbf_hal_read_i32  (slot : integer; blob_id : integer; buf : out integer_vector; n : out integer; status : out integer);
  procedure tbf_hal_write_u8  (slot : integer; blob_id : integer; buf : t_tbf_u8; status : out integer);
  procedure tbf_hal_read_u8   (slot : integer; blob_id : integer; buf : out t_tbf_u8; n : out integer; status : out integer);

  -- Binary load/save of a u8 blob through `file of character`. Used by tests
  -- and by tbf_blob_pkg. Independent of capability bits.
  procedure tbf_hal_save_u8 (path : string; buf : t_tbf_u8; status : out integer);
  procedure tbf_hal_load_u8 (path : string; buf : out t_tbf_u8; n : out integer; status : out integer);

  -- Drop one blob, or every blob in a slot, from the portable (or fallback)
  -- arena. No-ops for ids that are not present.
  procedure tbf_hal_free (slot : integer; blob_id : integer);
  procedure tbf_hal_clear (slot : integer);

  -- Portable body: no-op, status = 0 (slot 0). NVC body: tbf_ckpt_enter.
  -- The forkserver parent does not return. A child returns its shm slot
  -- (>= 0). Without TBF_CKPT_IN/OUT, enter is a no-op and returns 0.
  procedure tbf_hal_checkpoint (tag : string; status : out integer);
  procedure tbf_checkpoint (tag : string);
  procedure tbf_checkpoint (tag : string; slot : out integer);

  -- Portable body returns TBF_HAL_ERR_CAP. NVC body calls the tbf_abi_v1
  -- symbol when TBF_CAP_FAULT is set. "*" or an empty string applies
  -- TBF_FAULT_SPEC or TBF_FAULT_CAMPAIGN as the C function already does.
  impure function tbf_fault_load (spec_json : string) return integer;

end package tbf_hal_pkg;
