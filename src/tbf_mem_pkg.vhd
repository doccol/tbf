--------------------------------------------------------------------------------
-- tbf_mem_pkg.vhd
-- Sparse byte-addressable memory for library tbf. Declare
-- `shared variable mem : t_tbf_mem;` and call the procedures in order.
-- This is not a message-passing verification component.
--
-- Addresses are byte addresses, 32 bits wide (c_tbf_mem_addr_bits). An
-- address with a bit above bit 31 that is not '0', or any bit that is not
-- '0' or '1', is out of range. set_span(n) adds a window on top of that.
-- n = 0 clears the window (the 32-bit cap stays). Any other n makes
-- addresses >= n out of range. A multi-byte access that starts in range
-- and runs past the window, or past address 2**32, is out of range as a
-- whole: nothing is stored and every byte of a read comes back 'X'.
--
-- Out of range is not a tbf_fail. read returns 'X' for every byte of that
-- access, which is not the background pattern. write and init store
-- nothing. Call in_range, or compare the read data, when a bad address
-- must fail the test.
--
-- A byte that was never stored reads as 'X' (c_tbf_mem_unread). init_fill
-- sets the background for those bytes from a repeating pattern and does
-- not allocate pages and does not change bytes already stored. A
-- zero-length pattern restores 'X'. init(addr, n, pattern) stores the
-- pattern, repeated, into the half-open range [addr, addr+n). n = 0
-- stores nothing.
--
-- Data and patterns are little-endian. Bits (7 downto 0) are the byte at
-- the lowest address, bits (15 downto 8) the next byte, and so on. strobe
-- has one bit per byte. Normalized to (n-1 downto 0), strobe(i) = '1'
-- selects the byte at addr+i. '0' leaves that byte unchanged, so a strobe
-- that writes only some bytes of a word leaves the others at 'X' when
-- they were never stored and the background is still 'X'. A write with no
-- strobe selects every byte. A read strobe does not modify memory;
-- unselected result bytes are 'X'.
--
-- write(addr, x"A1B2C3D4", "0101") stores D4 at addr and B2 at addr+2.
-- The bytes at addr+1 and addr+3 stay as they were.
--
-- Pages are 256 bytes in a hash table. A page exists only after a byte in
-- it is stored, so this is not a 4 GB array.
-- A data or pattern width that is not a multiple of 8, a strobe whose
-- length is not the byte count, or a strobe bit other than '0' or '1',
-- calls tbf_fail and does not store. expect reads the byte width of data
-- and check_eq, so a mismatch prints TBF FAIL with expected and actual.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.tbf_pkg.all;

package tbf_mem_pkg is

  -- Byte address width. Values that do not fit are out of range.
  constant c_tbf_mem_addr_bits : natural := 32;

  -- Value read from a byte that has never been stored, until init_fill.
  constant c_tbf_mem_unread : std_logic := 'X';

  type t_tbf_mem is protected
    procedure clear;
    procedure set_span (n_bytes : unsigned);
    procedure set_span (n_bytes : natural);
    procedure init_fill (pattern : std_logic_vector);
    procedure init (addr : unsigned; n_bytes : natural; pattern : std_logic_vector);
    procedure init (addr : natural; n_bytes : natural; pattern : std_logic_vector);
    procedure write (addr : unsigned; data : std_logic_vector; strobe : std_logic_vector);
    procedure write (addr : unsigned; data : std_logic_vector);
    procedure write (addr : natural; data : std_logic_vector; strobe : std_logic_vector);
    procedure write (addr : natural; data : std_logic_vector);
    impure function read (addr : unsigned; n_bytes : positive) return std_logic_vector;
    impure function read (addr : natural; n_bytes : positive) return std_logic_vector;
    impure function read (addr : unsigned; n_bytes : positive; strobe : std_logic_vector) return std_logic_vector;
    impure function read (addr : natural; n_bytes : positive; strobe : std_logic_vector) return std_logic_vector;
    procedure expect (addr : unsigned; data : std_logic_vector; what : string := "");
    procedure expect (addr : natural; data : std_logic_vector; what : string := "");
    impure function in_range (addr : unsigned) return boolean;
    impure function in_range (addr : natural) return boolean;
  end protected t_tbf_mem;

end package tbf_mem_pkg;

package body tbf_mem_pkg is

  constant c_Page_Bytes : natural := 256;
  constant c_Buckets0   : natural := 16;
  -- Grow the hash when the page count exceeds this many per bucket.
  constant c_Load       : natural := 4;
  -- One past the last 32-bit byte address. Not an integer literal: 2**32
  -- does not fit in INTEGER.
  constant c_Space      : unsigned(32 downto 0) := (32 => '1', others => '0');
  constant c_Zero33     : unsigned(32 downto 0) := (others => '0');

  type t_span_chk is record
    ok   : boolean;
    addr : unsigned(31 downto 0);
  end record;

  function f_byte_at (data : std_logic_vector; i : natural) return std_logic_vector is
    constant c_N : natural := data'length;
    variable d   : std_logic_vector(c_N - 1 downto 0);
    variable b   : std_logic_vector(7 downto 0);
  begin
    d := data;
    b := d(8 * i + 7 downto 8 * i);
    return b;
  end function f_byte_at;

  function f_strobe_bit (strobe : std_logic_vector; i : natural) return std_logic is
    constant c_N : natural := strobe'length;
    variable s   : std_logic_vector(c_N - 1 downto 0);
  begin
    s := strobe;
    return s(i);
  end function f_strobe_bit;

  -- Purpose: Accept a 1-byte-or-longer access whose every byte fits in the
  -- 32-bit space and, when a window is set, in that window. n_bytes = 0 is
  -- not passed here.
  function f_span_wide (
    addr     : unsigned;
    n_bytes  : natural;
    span_on  : boolean;
    span     : unsigned(32 downto 0)
  ) return t_span_chk is
    constant c_Len : natural := addr'length;
    variable tmp     : unsigned(c_Len - 1 downto 0);
    variable a       : unsigned(31 downto 0);
    variable start33 : unsigned(32 downto 0);
    variable hi      : unsigned(32 downto 0);
    variable r       : t_span_chk;
  begin
    r.ok := false;
    r.addr := (others => '0');
    tmp := addr;
    for i in tmp'range loop
      if tmp(i) /= '0' and tmp(i) /= '1' then
        return r;
      end if;
    end loop;
    if c_Len > 32 then
      for i in tmp'high downto 32 loop
        if tmp(i) /= '0' then
          return r;
        end if;
      end loop;
      a := tmp(31 downto 0);
    else
      a := resize(tmp, 32);
    end if;
    start33 := resize(a, 33);
    hi := start33 + to_unsigned(n_bytes, 33);
    if hi > c_Space then
      return r;
    end if;
    if span_on then
      if start33 >= span or hi > span then
        return r;
      end if;
    end if;
    r.ok := true;
    r.addr := a;
    return r;
  end function f_span_wide;

  function f_span_chk (
    addr     : unsigned;
    n_bytes  : natural;
    span_on  : boolean;
    span     : unsigned(32 downto 0)
  ) return t_span_chk is
    variable r : t_span_chk;
  begin
    r.ok := false;
    r.addr := (others => '0');
    if n_bytes = 0 then
      r.ok := true;
      return r;
    end if;
    if addr'length = 0 then
      return r;
    end if;
    return f_span_wide(addr, n_bytes, span_on, span);
  end function f_span_chk;

  type t_tbf_mem is protected body

    type t_page;
    type t_page_ptr is access t_page;
    type t_page is record
      idx   : natural;
      data  : std_logic_vector(c_Page_Bytes * 8 - 1 downto 0);
      valid : std_logic_vector(c_Page_Bytes - 1 downto 0);
      nxt   : t_page_ptr;
    end record;

    type t_bucket_arr is array (natural range <>) of t_page_ptr;
    type t_bucket_acc is access t_bucket_arr;
    type t_slv_acc is access std_logic_vector;
    -- Named subtypes. GHDL 4.1 crashes if a subprogram that exists only in
    -- the protected body writes the index constraint in the interface
    -- (`unsigned(31 downto 0)`, `std_logic_vector(7 downto 0)`).
    subtype t_addr is unsigned(31 downto 0);
    subtype t_byte is std_logic_vector(7 downto 0);

    variable v_buckets : t_bucket_acc := null;
    variable v_nbuck   : natural := 0;
    variable v_npages  : natural := 0;
    variable v_fill    : t_slv_acc := null;
    variable v_span_on : boolean := false;
    variable v_span    : unsigned(32 downto 0) := (others => '0');

    procedure p_rehash (nnew : natural) is
      variable oldb : t_bucket_acc;
      variable p    : t_page_ptr;
      variable nxt  : t_page_ptr;
      variable h    : natural;
    begin
      oldb := v_buckets;
      v_buckets := new t_bucket_arr'(0 to nnew - 1 => null);
      v_nbuck := nnew;
      if oldb /= null then
        for i in oldb'range loop
          p := oldb(i);
          while p /= null loop
            nxt := p.nxt;
            h := p.idx mod nnew;
            p.nxt := v_buckets(h);
            v_buckets(h) := p;
            p := nxt;
          end loop;
        end loop;
        deallocate(oldb);
      end if;
    end procedure p_rehash;

    procedure p_ensure_buckets is
    begin
      if v_buckets = null then
        p_rehash(c_Buckets0);
      end if;
    end procedure p_ensure_buckets;

    impure function f_find (page : natural) return t_page_ptr is
      variable p : t_page_ptr;
    begin
      if v_buckets = null or v_nbuck = 0 then
        return null;
      end if;
      p := v_buckets(page mod v_nbuck);
      while p /= null loop
        if p.idx = page then
          return p;
        end if;
        p := p.nxt;
      end loop;
      return null;
    end function f_find;

    impure function f_fill_byte (addr : t_addr) return t_byte is
      variable b    : t_byte := (others => c_tbf_mem_unread);
      variable npat : natural;
      variable idx  : natural;
      variable m    : t_addr;
    begin
      if v_fill = null or v_fill.all'length < 8 then
        return b;
      end if;
      npat := v_fill.all'length / 8;
      m := addr mod to_unsigned(npat, 32);
      idx := to_integer(m);
      b := v_fill.all(8 * idx + 7 downto 8 * idx);
      return b;
    end function f_fill_byte;

    impure function f_load (addr : t_addr) return t_byte is
      variable page : natural;
      variable off  : natural;
      variable p    : t_page_ptr;
      variable b    : t_byte;
    begin
      page := to_integer(addr(31 downto 8));
      off := to_integer(addr(7 downto 0));
      p := f_find(page);
      if p /= null and p.valid(off) = '1' then
        b := p.data(8 * off + 7 downto 8 * off);
        return b;
      end if;
      return f_fill_byte(addr);
    end function f_load;

    procedure p_store (addr : t_addr; data : t_byte) is
      variable page : natural;
      variable off  : natural;
      variable p    : t_page_ptr;
      variable h    : natural;
    begin
      page := to_integer(addr(31 downto 8));
      off := to_integer(addr(7 downto 0));
      p_ensure_buckets;
      p := f_find(page);
      if p = null then
        if v_npages >= v_nbuck * c_Load then
          p_rehash(v_nbuck * 2);
        end if;
        p := new t_page;
        p.idx := page;
        p.data := (others => 'U');
        p.valid := (others => '0');
        p.nxt := null;
        h := page mod v_nbuck;
        p.nxt := v_buckets(h);
        v_buckets(h) := p;
        v_npages := v_npages + 1;
      end if;
      p.data(8 * off + 7 downto 8 * off) := data;
      p.valid(off) := '1';
    end procedure p_store;

    procedure clear is
      variable p   : t_page_ptr;
      variable nxt : t_page_ptr;
    begin
      if v_buckets /= null then
        for i in v_buckets'range loop
          p := v_buckets(i);
          while p /= null loop
            nxt := p.nxt;
            deallocate(p);
            p := nxt;
          end loop;
        end loop;
        deallocate(v_buckets);
        v_buckets := null;
      end if;
      v_nbuck := 0;
      v_npages := 0;
      if v_fill /= null then
        deallocate(v_fill);
        v_fill := null;
      end if;
      v_span_on := false;
      v_span := (others => '0');
    end procedure clear;

    procedure p_set_span (n_bytes : unsigned) is
      constant c_Len : natural := n_bytes'length;
      variable tmp : unsigned(c_Len - 1 downto 0);
      variable lim : unsigned(32 downto 0);
    begin
      tmp := n_bytes;
      for i in tmp'range loop
        if tmp(i) /= '0' and tmp(i) /= '1' then
          tbf_fail("tbf_mem: span has a metavalue");
          return;
        end if;
      end loop;
      if c_Len > 33 then
        for i in tmp'high downto 33 loop
          if tmp(i) /= '0' then
            tbf_fail("tbf_mem: span does not fit in 33 bits");
            return;
          end if;
        end loop;
        lim := tmp(32 downto 0);
      else
        lim := resize(tmp, 33);
      end if;
      if lim = c_Zero33 then
        v_span_on := false;
        v_span := (others => '0');
      else
        v_span_on := true;
        v_span := lim;
      end if;
    end procedure p_set_span;

    procedure set_span (n_bytes : unsigned) is
    begin
      if n_bytes'length = 0 then
        tbf_fail("tbf_mem: span is empty");
        return;
      end if;
      p_set_span(n_bytes);
    end procedure set_span;

    procedure set_span (n_bytes : natural) is
    begin
      set_span(to_unsigned(n_bytes, 32));
    end procedure set_span;

    -- Purpose: Copy a non-empty pattern. Caller has already checked the width.
    procedure p_set_fill (pattern : std_logic_vector) is
      variable norm : std_logic_vector(pattern'length - 1 downto 0);
    begin
      norm := pattern;
      v_fill := new std_logic_vector'(norm);
    end procedure p_set_fill;

    procedure init_fill (pattern : std_logic_vector) is
    begin
      if pattern'length /= 0 and pattern'length mod 8 /= 0 then
        tbf_fail("tbf_mem: init_fill pattern length is not a multiple of 8");
        return;
      end if;
      if v_fill /= null then
        deallocate(v_fill);
        v_fill := null;
      end if;
      if pattern'length = 0 then
        return;
      end if;
      p_set_fill(pattern);
    end procedure init_fill;

    procedure init (addr : unsigned; n_bytes : natural; pattern : std_logic_vector) is
      variable chk : t_span_chk;
      variable npat : natural;
      variable a : unsigned(31 downto 0);
    begin
      if n_bytes = 0 then
        return;
      end if;
      if pattern'length = 0 or pattern'length mod 8 /= 0 then
        tbf_fail("tbf_mem: init pattern length is not a multiple of 8");
        return;
      end if;
      chk := f_span_chk(addr, n_bytes, v_span_on, v_span);
      if not chk.ok then
        return;
      end if;
      npat := pattern'length / 8;
      for i in 0 to n_bytes - 1 loop
        a := chk.addr + to_unsigned(i, 32);
        p_store(a, f_byte_at(pattern, i mod npat));
      end loop;
    end procedure init;

    procedure init (addr : natural; n_bytes : natural; pattern : std_logic_vector) is
    begin
      init(to_unsigned(addr, 32), n_bytes, pattern);
    end procedure init;

    -- Purpose: Reject a strobe that cannot select bytes. Returns true when
    -- the caller must stop. Memory is unchanged either way; the caller
    -- returns before p_store.
    impure function f_bad_strobe (strobe : std_logic_vector; n : natural) return boolean is
      variable sbit : std_logic;
    begin
      if strobe'length /= n then
        tbf_fail("tbf_mem: strobe width does not match data bytes");
        return true;
      end if;
      if n = 0 then
        return false;
      end if;
      for i in 0 to n - 1 loop
        sbit := f_strobe_bit(strobe, i);
        if sbit /= '0' and sbit /= '1' then
          tbf_fail("tbf_mem: strobe bit is not 0 or 1");
          return true;
        end if;
      end loop;
      return false;
    end function f_bad_strobe;

    procedure write (addr : unsigned; data : std_logic_vector; strobe : std_logic_vector) is
      variable n   : natural;
      variable chk : t_span_chk;
      variable a   : unsigned(31 downto 0);
    begin
      if data'length mod 8 /= 0 then
        tbf_fail("tbf_mem: data width is not a multiple of 8");
        return;
      end if;
      n := data'length / 8;
      if f_bad_strobe(strobe, n) then
        return;
      end if;
      if n = 0 then
        return;
      end if;
      chk := f_span_chk(addr, n, v_span_on, v_span);
      if not chk.ok then
        return;
      end if;
      for i in 0 to n - 1 loop
        if f_strobe_bit(strobe, i) = '1' then
          a := chk.addr + to_unsigned(i, 32);
          p_store(a, f_byte_at(data, i));
        end if;
      end loop;
    end procedure write;

    procedure p_write_all (addr : unsigned; data : std_logic_vector) is
      variable s : std_logic_vector(data'length / 8 - 1 downto 0);
    begin
      s := (others => '1');
      write(addr, data, s);
    end procedure p_write_all;

    procedure write (addr : unsigned; data : std_logic_vector) is
    begin
      if data'length = 0 then
        return;
      end if;
      if data'length mod 8 /= 0 then
        tbf_fail("tbf_mem: data width is not a multiple of 8");
        return;
      end if;
      p_write_all(addr, data);
    end procedure write;

    procedure write (addr : natural; data : std_logic_vector; strobe : std_logic_vector) is
    begin
      write(to_unsigned(addr, 32), data, strobe);
    end procedure write;

    procedure write (addr : natural; data : std_logic_vector) is
    begin
      write(to_unsigned(addr, 32), data);
    end procedure write;

    impure function read (addr : unsigned; n_bytes : positive) return std_logic_vector is
      variable r   : std_logic_vector(n_bytes * 8 - 1 downto 0);
      variable chk : t_span_chk;
      variable a   : unsigned(31 downto 0);
    begin
      r := (others => c_tbf_mem_unread);
      chk := f_span_chk(addr, n_bytes, v_span_on, v_span);
      if not chk.ok then
        return r;
      end if;
      for i in 0 to n_bytes - 1 loop
        a := chk.addr + to_unsigned(i, 32);
        r(8 * i + 7 downto 8 * i) := f_load(a);
      end loop;
      return r;
    end function read;

    impure function read (addr : natural; n_bytes : positive) return std_logic_vector is
    begin
      return read(to_unsigned(addr, 32), n_bytes);
    end function read;

    impure function read (
      addr    : unsigned;
      n_bytes : positive;
      strobe  : std_logic_vector
    ) return std_logic_vector is
      variable r    : std_logic_vector(n_bytes * 8 - 1 downto 0);
      variable full : std_logic_vector(n_bytes * 8 - 1 downto 0);
    begin
      r := (others => c_tbf_mem_unread);
      if f_bad_strobe(strobe, n_bytes) then
        return r;
      end if;
      full := read(addr, n_bytes);
      for i in 0 to n_bytes - 1 loop
        if f_strobe_bit(strobe, i) = '1' then
          r(8 * i + 7 downto 8 * i) := full(8 * i + 7 downto 8 * i);
        end if;
      end loop;
      return r;
    end function read;

    impure function read (
      addr    : natural;
      n_bytes : positive;
      strobe  : std_logic_vector
    ) return std_logic_vector is
    begin
      return read(to_unsigned(addr, 32), n_bytes, strobe);
    end function read;

    procedure expect (addr : unsigned; data : std_logic_vector; what : string := "") is
      variable n   : natural;
      variable got : std_logic_vector(data'length - 1 downto 0);
      variable exp : std_logic_vector(data'length - 1 downto 0);
    begin
      if data'length = 0 or data'length mod 8 /= 0 then
        tbf_fail("tbf_mem: expect data width is not a multiple of 8");
        return;
      end if;
      n := data'length / 8;
      got := read(addr, n);
      exp := data;
      check_eq(got, exp, what);
    end procedure expect;

    procedure expect (addr : natural; data : std_logic_vector; what : string := "") is
    begin
      expect(to_unsigned(addr, 32), data, what);
    end procedure expect;

    impure function in_range (addr : unsigned) return boolean is
      variable chk : t_span_chk;
    begin
      chk := f_span_chk(addr, 1, v_span_on, v_span);
      return chk.ok;
    end function in_range;

    impure function in_range (addr : natural) return boolean is
    begin
      return in_range(to_unsigned(addr, 32));
    end function in_range;

  end protected body t_tbf_mem;

end package body tbf_mem_pkg;
