--------------------------------------------------------------------------------
-- tbf_binio_pkg.vhd
-- Binary vector files. The only binary file type VHDL-2008 simulators agree
-- on is `file of character`, so every byte is character'val / 'pos.
--
-- TBV1 (little-endian), unchanged:
--   'T' 'B' 'V' '1', uint32 count, uint32 word_bits (= 32),
--   count signed 32-bit two's-complement words.
--
-- TBV2 (little-endian):
--   'T' 'B' 'V' '2', uint16 dtype, uint16 flags, uint32 count, then count
--   elements. dtype is 1=i8, 2=i16, 3=i32, 4=f64. flags bit 0 means a frame
--   table follows the elements: uint32 nframes, then nframes uint32 lengths.
--   f64 is IEEE-754 binary64, packed with integer scaling (not real'image).
--   Pack/unpack hoist c_Pows/c_InvPows and write bytes directly (no
--   to_unsigned/to_integer round trip on the f64 path).
--
-- A missing file, a bad magic, a word_bits other than 32, or a short body
-- calls tbf_fail and the read returns (0 => 0). Signed words are built with
-- std_logic_vector(to_signed(..., 32)) so the conversion itself does not do
-- wrapping arithmetic on integer.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

library tbf;
use tbf.tbf_pkg.all;

package tbf_binio_pkg is

  type t_bin_file is file of character;

  procedure tbf_bin_write_i32 (path : string; v : integer_vector);
  impure function tbf_bin_read_i32 (path : string) return integer_vector;
  impure function tbf_bin_count (path : string) return natural;

  -- TBV2 dtype codes.
  constant tbf_bv_i8  : integer := 1;
  constant tbf_bv_i16 : integer := 2;
  constant tbf_bv_i32 : integer := 3;
  constant tbf_bv_f64 : integer := 4;

  -- Frame tables come back as access values the caller frees. The procedures
  -- never return ptr.all (that copy is what leaks on GHDL).
  type t_ivec_acc is access integer_vector;

  procedure tbf_bv_write_i (path : string; v : integer_vector; dtype : integer);
  impure function tbf_bv_read_i (path : string) return integer_vector;
  procedure tbf_bv_write_f64 (path : string; v : real_vector);
  impure function tbf_bv_read_f64 (path : string) return real_vector;
  procedure tbf_bv_write_frames (
    path   : string;
    data   : integer_vector;
    frames : integer_vector;
    dtype  : integer
  );
  procedure tbf_bv_read_frames (
    path   : string;
    data   : inout t_ivec_acc;
    frames : inout t_ivec_acc
  );
  -- Re-packs v and compares each pattern to the f64 payload in path.
  procedure tbf_bv_check_f64 (path : string; v : real_vector; what : string);
  impure function tbf_bv_count (path : string) return natural;
  -- binary64 bits to real. A finite pattern above max_real in magnitude
  -- (Questa's REAL range is +-1.0e308, below the binary64 maximum
  -- 1.797e308) is clamped to +-max_real instead of raising a range error.
  function tbf_bv_unpack_f64 (bits : std_logic_vector; max_real : real := real'high) return real;
  -- True when the finite binary64 pattern is larger in magnitude than max_real.
  function tbf_bv_f64_over (bits : std_logic_vector; max_real : real := real'high) return boolean;

end package tbf_binio_pkg;

package body tbf_binio_pkg is

  type t_i32_acc is access integer_vector;
  type t_real_acc is access real_vector;


  procedure p_write_byte (file f : t_bin_file; b : natural) is
  begin
    write(f, character'val(b));
  end procedure p_write_byte;

  procedure p_write_u32 (file f : t_bin_file; u : natural) is
    variable slv : std_logic_vector(31 downto 0);
  begin
    slv := std_logic_vector(to_unsigned(u, 32));
    p_write_byte(f, to_integer(unsigned(slv(7 downto 0))));
    p_write_byte(f, to_integer(unsigned(slv(15 downto 8))));
    p_write_byte(f, to_integer(unsigned(slv(23 downto 16))));
    p_write_byte(f, to_integer(unsigned(slv(31 downto 24))));
  end procedure p_write_u32;

  procedure p_write_i32 (file f : t_bin_file; v : integer) is
    variable slv : std_logic_vector(31 downto 0);
  begin
    slv := std_logic_vector(to_signed(v, 32));
    p_write_byte(f, to_integer(unsigned(slv(7 downto 0))));
    p_write_byte(f, to_integer(unsigned(slv(15 downto 8))));
    p_write_byte(f, to_integer(unsigned(slv(23 downto 16))));
    p_write_byte(f, to_integer(unsigned(slv(31 downto 24))));
  end procedure p_write_i32;

  procedure p_read_byte (
    file f : t_bin_file;
    b      : out integer;
    ok     : out boolean
  ) is
    variable c : character;
  begin
    if endfile(f) then
      b := 0;
      ok := false;
      return;
    end if;
    read(f, c);
    b := character'pos(c);
    ok := true;
  end procedure p_read_byte;

  procedure p_read_u32 (
    file f : t_bin_file;
    u      : out integer;
    ok     : out boolean
  ) is
    variable b0, b1, b2, b3 : integer;
    variable slv : std_logic_vector(31 downto 0);
    variable good : boolean;
  begin
    p_read_byte(f, b0, good);
    if not good then
      u := 0;
      ok := false;
      return;
    end if;
    p_read_byte(f, b1, good);
    if not good then
      u := 0;
      ok := false;
      return;
    end if;
    p_read_byte(f, b2, good);
    if not good then
      u := 0;
      ok := false;
      return;
    end if;
    p_read_byte(f, b3, good);
    if not good then
      u := 0;
      ok := false;
      return;
    end if;
    slv(7 downto 0) := std_logic_vector(to_unsigned(b0, 8));
    slv(15 downto 8) := std_logic_vector(to_unsigned(b1, 8));
    slv(23 downto 16) := std_logic_vector(to_unsigned(b2, 8));
    slv(31 downto 24) := std_logic_vector(to_unsigned(b3, 8));
    u := to_integer(unsigned(slv));
    ok := true;
  end procedure p_read_u32;

  procedure p_read_i32 (
    file f : t_bin_file;
    v      : out integer;
    ok     : out boolean
  ) is
    variable b0, b1, b2, b3 : integer;
    variable slv : std_logic_vector(31 downto 0);
    variable good : boolean;
  begin
    p_read_byte(f, b0, good);
    if not good then
      v := 0;
      ok := false;
      return;
    end if;
    p_read_byte(f, b1, good);
    if not good then
      v := 0;
      ok := false;
      return;
    end if;
    p_read_byte(f, b2, good);
    if not good then
      v := 0;
      ok := false;
      return;
    end if;
    p_read_byte(f, b3, good);
    if not good then
      v := 0;
      ok := false;
      return;
    end if;
    slv(7 downto 0) := std_logic_vector(to_unsigned(b0, 8));
    slv(15 downto 8) := std_logic_vector(to_unsigned(b1, 8));
    slv(23 downto 16) := std_logic_vector(to_unsigned(b2, 8));
    slv(31 downto 24) := std_logic_vector(to_unsigned(b3, 8));
    v := to_integer(signed(slv));
    ok := true;
  end procedure p_read_i32;

  procedure tbf_bin_write_i32 (path : string; v : integer_vector) is
    file f : t_bin_file;
    variable st : file_open_status;
  begin
    file_open(st, f, path, write_mode);
    if st /= open_ok then
      tbf_fail("tbf_bin_write_i32: cannot open " & path);
      return;
    end if;
    write(f, 'T');
    write(f, 'B');
    write(f, 'V');
    write(f, '1');
    p_write_u32(f, v'length);
    p_write_u32(f, 32);
    for i in 0 to v'length - 1 loop
      p_write_i32(f, v(v'low + i));
    end loop;
    file_close(f);
  end procedure tbf_bin_write_i32;

  -- Opens path and checks the 12-byte header. On failure, fails the test
  -- and sets ok false. On success, count is the payload length and the file
  -- is left positioned at the first word. Caller closes f.
  procedure p_open_header (
    path  : string;
    what  : string;
    file f : t_bin_file;
    count : out integer;
    ok    : out boolean
  ) is
    variable st : file_open_status;
    variable c  : character;
    variable bits : integer;
    variable good : boolean;
    constant c_Magic : string(1 to 4) := "TBV1";
  begin
    count := 0;
    ok := false;
    file_open(st, f, path, read_mode);
    if st /= open_ok then
      tbf_fail(what & ": cannot open " & path);
      return;
    end if;
    for i in 1 to 4 loop
      if endfile(f) then
        tbf_fail(what & ": short header in " & path);
        file_close(f);
        return;
      end if;
      read(f, c);
      if c /= c_Magic(i) then
        tbf_fail(what & ": bad magic in " & path);
        file_close(f);
        return;
      end if;
    end loop;
    p_read_u32(f, count, good);
    if not good then
      tbf_fail(what & ": short count in " & path);
      file_close(f);
      return;
    end if;
    p_read_u32(f, bits, good);
    if not good then
      tbf_fail(what & ": short word_bits in " & path);
      file_close(f);
      return;
    end if;
    if bits /= 32 then
      tbf_fail(what & ": word_bits is not 32 in " & path);
      file_close(f);
      return;
    end if;
    ok := true;
  end procedure p_open_header;

  impure function tbf_bin_count (path : string) return natural is
    file f : t_bin_file;
    variable count : integer;
    variable good : boolean;
  begin
    p_open_header(path, "tbf_bin_count", f, count, good);
    if not good then
      return 0;
    end if;
    file_close(f);
    if count < 0 then
      tbf_fail("tbf_bin_count: negative count in " & path);
      return 0;
    end if;
    return count;
  end function tbf_bin_count;

  impure function tbf_bin_read_i32 (path : string) return integer_vector is
    file f : t_bin_file;
    variable count : integer;
    variable good : boolean;
    variable word : integer;
    variable acc : t_i32_acc;

    impure function take_n (n : positive) return integer_vector is
      variable y : integer_vector(0 to n - 1);
    begin
      y := acc.all;
      deallocate(acc);
      acc := null;
      return y;
    end function take_n;
  begin
    p_open_header(path, "tbf_bin_read_i32", f, count, good);
    if not good then
      return (0 => 0);
    end if;
    if count < 1 then
      file_close(f);
      tbf_fail("tbf_bin_read_i32: empty vector in " & path);
      return (0 => 0);
    end if;
    acc := new integer_vector(0 to count - 1);
    for i in 0 to count - 1 loop
      p_read_i32(f, word, good);
      if not good then
        deallocate(acc);
        file_close(f);
        tbf_fail("tbf_bin_read_i32: short body in " & path);
        return (0 => 0);
      end if;
      acc(i) := word;
    end loop;
    file_close(f);
    return take_n(acc'length);
  end function tbf_bin_read_i32;

  -- Powers of two: index 0 is 2^1, then successive squares up to 2^512.
  -- Hoisted to package-body constants so a 40k f64 pack does not rebuild
  -- the table on every sample. c_InvPows(i) is 1.0 / c_Pows(i).
  type t_pow is array (0 to 9) of real;
  type t_f64_bytes is array (0 to 7) of integer range 0 to 255;

  function f_init_pows return t_pow is
    variable p : t_pow := (others => 1.0);
  begin
    p(0) := 2.0;
    for i in 1 to 9 loop
      p(i) := p(i - 1) * p(i - 1);
    end loop;
    return p;
  end function f_init_pows;

  constant c_Pows : t_pow := f_init_pows;

  function f_init_inv return t_pow is
    variable p : t_pow;
  begin
    for i in 0 to 9 loop
      p(i) := 1.0 / c_Pows(i);
    end loop;
    return p;
  end function f_init_inv;

  constant c_InvPows : t_pow := f_init_inv;

  -- Sign of a real. Relational operators treat -0.0 as 0.0, and float_pkg
  -- drops that sign on GHDL, so only a zero uses the leading character of
  -- the textio image. Magnitudes never go through real'image / real'value.
  function f_negative (x : real) return boolean is
    variable l : line;
    variable c : character;
  begin
    if x < 0.0 then
      return true;
    end if;
    if x > 0.0 then
      return false;
    end if;
    write(l, x);
    c := l.all(l.all'left);
    deallocate(l);
    return c = '-';
  end function f_negative;

  procedure p_ldexp (r : inout real; e : inout integer) is
  begin
    if e >= 512 then
      r := r * c_Pows(9); e := e - 512;
    end if;
    if e >= 512 then
      r := r * c_Pows(9); e := e - 512;
    end if;
    if e >= 256 then
      r := r * c_Pows(8); e := e - 256;
    end if;
    if e >= 128 then
      r := r * c_Pows(7); e := e - 128;
    end if;
    if e >= 64 then
      r := r * c_Pows(6); e := e - 64;
    end if;
    if e >= 32 then
      r := r * c_Pows(5); e := e - 32;
    end if;
    if e >= 16 then
      r := r * c_Pows(4); e := e - 16;
    end if;
    if e >= 8 then
      r := r * c_Pows(3); e := e - 8;
    end if;
    if e >= 4 then
      r := r * c_Pows(2); e := e - 4;
    end if;
    if e >= 2 then
      r := r * c_Pows(1); e := e - 2;
    end if;
    if e >= 1 then
      r := r * c_Pows(0); e := e - 1;
    end if;
    if e <= -512 then
      r := r / c_Pows(9); e := e + 512;
    end if;
    if e <= -512 then
      r := r / c_Pows(9); e := e + 512;
    end if;
    if e <= -256 then
      r := r / c_Pows(8); e := e + 256;
    end if;
    if e <= -128 then
      r := r / c_Pows(7); e := e + 128;
    end if;
    if e <= -64 then
      r := r / c_Pows(6); e := e + 64;
    end if;
    if e <= -32 then
      r := r / c_Pows(5); e := e + 32;
    end if;
    if e <= -16 then
      r := r / c_Pows(4); e := e + 16;
    end if;
    if e <= -8 then
      r := r / c_Pows(3); e := e + 8;
    end if;
    if e <= -4 then
      r := r / c_Pows(2); e := e + 4;
    end if;
    if e <= -2 then
      r := r / c_Pows(1); e := e + 2;
    end if;
    if e <= -1 then
      r := r / c_Pows(0); e := e + 1;
    end if;
  end procedure p_ldexp;

  -- Floor of a non-negative real below 2^52. Adding 2^52 drops the fraction
  -- (round-to-nearest); if that stepped up, subtract one.
  function f_floor (q : real) return real is
    constant c_2_52 : real := 4503599627370496.0;
    variable t : real;
  begin
    t := (q + c_2_52) - c_2_52;
    if t > q then
      t := t - 1.0;
    end if;
    return t;
  end function f_floor;

  function f_ldexp (frac : real; expn : integer) return real is
    variable r : real := frac;
    variable e : integer := expn;
  begin
    p_ldexp(r, e);
    return r;
  end function f_ldexp;

  -- IEEE-754 binary64. Finite values are scaled into [1, 2) with exact
  -- powers of two. The 52-bit field is peeled a byte at a time so the
  -- quotient never has to fit in a 32-bit integer.
  function f_pack_f64 (x : real) return t_f64_bytes is
    variable bits : t_f64_bytes := (others => 0);
    variable ax : real;
    variable e : integer := 0;
    variable exp11 : integer;
    variable mant : real;
    variable q : real;
    variable top : integer;
    variable b0, b1, b2, b3, b4, b5, b6, b7 : integer;
    variable neg : boolean;
    constant c_2_52 : real := 4503599627370496.0;
  begin
    if x /= x then
      -- Canonical quiet NaN, little-endian 0x7FF8000000000000.
      bits := (0, 0, 0, 0, 0, 0, 16#F8#, 16#7F#);
      return bits;
    end if;
    neg := f_negative(x);
    if x = 0.0 then
      if neg then
        bits(7) := 128;
      end if;
      return bits;
    end if;
    if neg then
      ax := -x;
    else
      ax := x;
    end if;
    if ax >= c_Pows(9) then ax := ax * c_InvPows(9); e := e + 512; end if;
    if ax >= c_Pows(8) then ax := ax * c_InvPows(8); e := e + 256; end if;
    if ax >= c_Pows(7) then ax := ax * c_InvPows(7); e := e + 128; end if;
    if ax >= c_Pows(6) then ax := ax * c_InvPows(6); e := e + 64; end if;
    if ax >= c_Pows(5) then ax := ax * c_InvPows(5); e := e + 32; end if;
    if ax >= c_Pows(4) then ax := ax * c_InvPows(4); e := e + 16; end if;
    if ax >= c_Pows(3) then ax := ax * c_InvPows(3); e := e + 8; end if;
    if ax >= c_Pows(2) then ax := ax * c_InvPows(2); e := e + 4; end if;
    if ax >= c_Pows(1) then ax := ax * c_InvPows(1); e := e + 2; end if;
    if ax >= c_Pows(0) then ax := ax * c_InvPows(0); e := e + 1; end if;
    if ax < c_InvPows(9) then ax := ax * c_Pows(9); e := e - 512; end if;
    if ax < c_InvPows(8) then ax := ax * c_Pows(8); e := e - 256; end if;
    if ax < c_InvPows(7) then ax := ax * c_Pows(7); e := e - 128; end if;
    if ax < c_InvPows(6) then ax := ax * c_Pows(6); e := e - 64; end if;
    if ax < c_InvPows(5) then ax := ax * c_Pows(5); e := e - 32; end if;
    if ax < c_InvPows(4) then ax := ax * c_Pows(4); e := e - 16; end if;
    if ax < c_InvPows(3) then ax := ax * c_Pows(3); e := e - 8; end if;
    if ax < c_InvPows(2) then ax := ax * c_Pows(2); e := e - 4; end if;
    if ax < c_InvPows(1) then ax := ax * c_Pows(1); e := e - 2; end if;
    if ax < c_InvPows(0) then ax := ax * c_Pows(0); e := e - 1; end if;
    while ax < 1.0 loop
      ax := ax * 2.0;
      e := e - 1;
    end loop;
    if e < -1022 then
      exp11 := 0;
      mant := f_ldexp(ax, e + 1074);
    else
      exp11 := e + 1023;
      mant := (ax - 1.0) * c_2_52;
    end if;
    q := f_floor(mant / 256.0);
    b0 := integer(mant - q * 256.0);
    mant := q;
    q := f_floor(mant / 256.0);
    b1 := integer(mant - q * 256.0);
    mant := q;
    q := f_floor(mant / 256.0);
    b2 := integer(mant - q * 256.0);
    mant := q;
    q := f_floor(mant / 256.0);
    b3 := integer(mant - q * 256.0);
    mant := q;
    q := f_floor(mant / 256.0);
    b4 := integer(mant - q * 256.0);
    mant := q;
    q := f_floor(mant / 256.0);
    b5 := integer(mant - q * 256.0);
    mant := q;
    top := integer(mant);
    b6 := top + (exp11 mod 16) * 16;
    b7 := (exp11 / 16);
    if neg then
      b7 := b7 + 128;
    end if;
    bits := (b0, b1, b2, b3, b4, b5, b6, b7);
    return bits;
  end function f_pack_f64;


  function f_unpack_f64_bytes (b0, b1, b2, b3, b4, b5, b6, b7_in : integer; max_real : real) return real is
    variable b7 : integer := b7_in;
    variable exp11 : integer;
    variable hi22 : integer;
    variable lo30 : integer;
    variable mant : real;
    variable y : real;
    variable neg : boolean;
    constant c_2_30 : real := 1073741824.0;
    constant c_2_52 : real := 4503599627370496.0;
  begin
    neg := b7 >= 128;
    if neg then
      b7 := b7 - 128;
    end if;
    exp11 := b7 * 16 + (b6 / 16);
    hi22 := (b6 mod 16) * 262144 + b5 * 1024 + b4 * 4 + (b3 / 64);
    lo30 := (b3 mod 64) * 16777216 + b2 * 65536 + b1 * 256 + b0;
    mant := real(hi22) * c_2_30 + real(lo30);
    if exp11 = 2047 then
      y := 0.0;
    elsif exp11 = 0 then
      y := f_ldexp(mant, -1074);
    elsif exp11 = 2046 then
      y := f_ldexp(c_2_52 + mant, exp11 - 1076);
      if y > max_real / 2.0 then
        y := max_real;
      else
        y := y * 2.0;
      end if;
    else
      y := f_ldexp(c_2_52 + mant, exp11 - 1075);
    end if;
    if y > max_real then
      y := max_real;
    end if;
    if neg then
      y := -y;
    end if;
    return y;
  end function f_unpack_f64_bytes;

  function f_unpack_f64 (bytes : t_f64_bytes; max_real : real := real'high) return real is
  begin
    return f_unpack_f64_bytes(bytes(0), bytes(1), bytes(2), bytes(3), bytes(4), bytes(5), bytes(6), bytes(7), max_real);
  end function f_unpack_f64;

  function f_slv_to_f64_bytes (bits : std_logic_vector) return t_f64_bytes is
    variable b : std_logic_vector(63 downto 0);
    variable r : t_f64_bytes;
  begin
    b := bits;
    -- Public slv entry points only. The bulk read/write path never comes here.
    for i in 0 to 7 loop
      r(i) := 0;
      if b(i * 8 + 0) = '1' then r(i) := r(i) + 1; end if;
      if b(i * 8 + 1) = '1' then r(i) := r(i) + 2; end if;
      if b(i * 8 + 2) = '1' then r(i) := r(i) + 4; end if;
      if b(i * 8 + 3) = '1' then r(i) := r(i) + 8; end if;
      if b(i * 8 + 4) = '1' then r(i) := r(i) + 16; end if;
      if b(i * 8 + 5) = '1' then r(i) := r(i) + 32; end if;
      if b(i * 8 + 6) = '1' then r(i) := r(i) + 64; end if;
      if b(i * 8 + 7) = '1' then r(i) := r(i) + 128; end if;
    end loop;
    return r;
  end function f_slv_to_f64_bytes;

  function f_unpack_f64 (bits : std_logic_vector; max_real : real := real'high) return real is
  begin
    return f_unpack_f64(f_slv_to_f64_bytes(bits), max_real);
  end function f_unpack_f64;


  function tbf_bv_unpack_f64 (bits : std_logic_vector; max_real : real := real'high) return real is
  begin
    return f_unpack_f64(bits, max_real);
  end function tbf_bv_unpack_f64;

  function tbf_bv_f64_over (bytes : t_f64_bytes; max_real : real := real'high) return boolean is
    variable b7, b6, b5, b4, b3 : integer;
    variable exp11 : integer;
    variable h : real;
    variable mant : real;
    constant c_2_30 : real := 1073741824.0;
    constant c_2_52 : real := 4503599627370496.0;
  begin
    b7 := bytes(7);
    if b7 >= 128 then
      b7 := b7 - 128;
    end if;
    b6 := bytes(6);
    b5 := bytes(5);
    b4 := bytes(4);
    b3 := bytes(3);
    exp11 := b7 * 16 + (b6 / 16);
    if exp11 = 2047 then
      return false;
    end if;
    -- bits 51:0 start at the low nibble of b6, then b5..b0. The original
    -- split is 51:30 (22 bits) and 29:0. 51:30 lives in b6(3:0)..b3(7:6).
    mant := real((b6 mod 16) * 262144 + b5 * 1024 + b4 * 4 + (b3 / 64)) * c_2_30
            + real((b3 mod 64) * 16777216 + bytes(2) * 65536 + bytes(1) * 256 + bytes(0));
    if exp11 = 0 then
      h := f_ldexp(mant, -1075);
    else
      h := f_ldexp(c_2_52 + mant, exp11 - 1076);
    end if;
    return h > max_real / 2.0;
  end function tbf_bv_f64_over;

  function tbf_bv_f64_over (bits : std_logic_vector; max_real : real := real'high) return boolean is
  begin
    return tbf_bv_f64_over(f_slv_to_f64_bytes(bits), max_real);
  end function tbf_bv_f64_over;

  procedure p_write_u16 (file f : t_bin_file; u : natural) is
    variable slv : std_logic_vector(15 downto 0);
  begin
    slv := std_logic_vector(to_unsigned(u, 16));
    p_write_byte(f, to_integer(unsigned(slv(7 downto 0))));
    p_write_byte(f, to_integer(unsigned(slv(15 downto 8))));
  end procedure p_write_u16;

  procedure p_read_u16 (
    file f : t_bin_file;
    u      : out integer;
    ok     : out boolean
  ) is
    variable b0, b1 : integer;
    variable good : boolean;
  begin
    p_read_byte(f, b0, good);
    if not good then
      u := 0;
      ok := false;
      return;
    end if;
    p_read_byte(f, b1, good);
    if not good then
      u := 0;
      ok := false;
      return;
    end if;
    u := b0 + b1 * 256;
    ok := true;
  end procedure p_read_u16;

  procedure p_write_f64 (file f : t_bin_file; x : real) is
    variable bits : t_f64_bytes;
  begin
    bits := f_pack_f64(x);
    for i in 0 to 7 loop
      p_write_byte(f, bits(i));
    end loop;
  end procedure p_write_f64;

  procedure p_read_f64 (
    file f : t_bin_file;
    x      : out real;
    ok     : out boolean
  ) is
    variable b : integer;
    variable bits : t_f64_bytes;
    variable good : boolean;
  begin
    for i in 0 to 7 loop
      p_read_byte(f, b, good);
      if not good then
        x := 0.0;
        ok := false;
        return;
      end if;
      bits(i) := b;
    end loop;
    x := f_unpack_f64(bits);
    ok := true;
  end procedure p_read_f64;

  procedure p_write_ix (file f : t_bin_file; v : integer; dtype : integer) is
    variable slv : std_logic_vector(31 downto 0);
    variable nbits : integer;
  begin
    nbits := 8;
    if dtype = tbf_bv_i16 then
      nbits := 16;
    elsif dtype = tbf_bv_i32 then
      nbits := 32;
    end if;
    slv := (others => '0');
    slv(nbits - 1 downto 0) := std_logic_vector(to_signed(v, nbits));
    for i in 0 to (nbits / 8) - 1 loop
      p_write_byte(f, to_integer(unsigned(slv(i * 8 + 7 downto i * 8))));
    end loop;
  end procedure p_write_ix;

  procedure p_read_ix (
    file f : t_bin_file;
    dtype  : integer;
    v      : out integer;
    ok     : out boolean
  ) is
    variable b : integer;
    variable acc : integer := 0;
    variable nbytes : integer;
    variable good : boolean;
    variable signbit : integer;
  begin
    nbytes := 1;
    signbit := 128;
    if dtype = tbf_bv_i16 then
      nbytes := 2;
      signbit := 32768;
    elsif dtype = tbf_bv_i32 then
      nbytes := 4;
      signbit := 0;
    end if;
    if dtype = tbf_bv_i32 then
      p_read_i32(f, v, ok);
      return;
    end if;
    for i in 0 to nbytes - 1 loop
      p_read_byte(f, b, good);
      if not good then
        v := 0;
        ok := false;
        return;
      end if;
      acc := acc + b * (256 ** i);
    end loop;
    if acc >= signbit then
      v := acc - signbit * 2;
    else
      v := acc;
    end if;
    ok := true;
  end procedure p_read_ix;

  function f_in_dtype (v : integer; dtype : integer) return boolean is
  begin
    if dtype = tbf_bv_i8 then
      return v >= -128 and v <= 127;
    elsif dtype = tbf_bv_i16 then
      return v >= -32768 and v <= 32767;
    else
      return true;
    end if;
  end function f_in_dtype;

  procedure p_open_tbv2 (
    path  : string;
    what  : string;
    file f : t_bin_file;
    dtype : out integer;
    flags : out integer;
    count : out integer;
    ok    : out boolean
  ) is
    variable st : file_open_status;
    variable c  : character;
    variable good : boolean;
    constant c_Magic : string(1 to 4) := "TBV2";
  begin
    dtype := 0;
    flags := 0;
    count := 0;
    ok := false;
    file_open(st, f, path, read_mode);
    if st /= open_ok then
      tbf_fail(what & ": cannot open " & path);
      return;
    end if;
    for i in 1 to 4 loop
      if endfile(f) then
        tbf_fail(what & ": short header in " & path);
        file_close(f);
        return;
      end if;
      read(f, c);
      if c /= c_Magic(i) then
        tbf_fail(what & ": bad magic in " & path);
        file_close(f);
        return;
      end if;
    end loop;
    p_read_u16(f, dtype, good);
    if not good then
      tbf_fail(what & ": short dtype in " & path);
      file_close(f);
      return;
    end if;
    p_read_u16(f, flags, good);
    if not good then
      tbf_fail(what & ": short flags in " & path);
      file_close(f);
      return;
    end if;
    p_read_u32(f, count, good);
    if not good then
      tbf_fail(what & ": short count in " & path);
      file_close(f);
      return;
    end if;
    ok := true;
  end procedure p_open_tbv2;

  procedure p_write_header (
    file f : t_bin_file;
    dtype  : integer;
    flags  : integer;
    count  : natural
  ) is
  begin
    write(f, 'T');
    write(f, 'B');
    write(f, 'V');
    write(f, '2');
    p_write_u16(f, dtype);
    p_write_u16(f, flags);
    p_write_u32(f, count);
  end procedure p_write_header;

  procedure p_write_frame_table (file f : t_bin_file; frames : integer_vector) is
  begin
    p_write_u32(f, frames'length);
    for i in 0 to frames'length - 1 loop
      p_write_u32(f, frames(frames'low + i));
    end loop;
  end procedure p_write_frame_table;

  procedure tbf_bv_write_i (path : string; v : integer_vector; dtype : integer) is
    file f : t_bin_file;
    variable st : file_open_status;
    variable word : integer;
  begin
    if dtype /= tbf_bv_i8 and dtype /= tbf_bv_i16 and dtype /= tbf_bv_i32 then
      tbf_fail("tbf_bv_write_i: dtype is not an integer code");
      return;
    end if;
    file_open(st, f, path, write_mode);
    if st /= open_ok then
      tbf_fail("tbf_bv_write_i: cannot open " & path);
      return;
    end if;
    p_write_header(f, dtype, 0, v'length);
    for i in 0 to v'length - 1 loop
      word := v(v'low + i);
      if not f_in_dtype(word, dtype) then
        file_close(f);
        tbf_fail("tbf_bv_write_i: value out of range");
        return;
      end if;
      p_write_ix(f, word, dtype);
    end loop;
    file_close(f);
  end procedure tbf_bv_write_i;

  procedure tbf_bv_write_f64 (path : string; v : real_vector) is
    file f : t_bin_file;
    variable st : file_open_status;
  begin
    file_open(st, f, path, write_mode);
    if st /= open_ok then
      tbf_fail("tbf_bv_write_f64: cannot open " & path);
      return;
    end if;
    p_write_header(f, tbf_bv_f64, 0, v'length);
    for i in 0 to v'length - 1 loop
      p_write_f64(f, v(v'low + i));
    end loop;
    file_close(f);
  end procedure tbf_bv_write_f64;

  procedure tbf_bv_write_frames (
    path   : string;
    data   : integer_vector;
    frames : integer_vector;
    dtype  : integer
  ) is
    file f : t_bin_file;
    variable st : file_open_status;
    variable sum : integer := 0;
    variable word : integer;
  begin
    if dtype /= tbf_bv_i8 and dtype /= tbf_bv_i16 and dtype /= tbf_bv_i32 then
      tbf_fail("tbf_bv_write_frames: dtype is not an integer code");
      return;
    end if;
    for i in 0 to frames'length - 1 loop
      if frames(frames'low + i) < 0 then
        tbf_fail("tbf_bv_write_frames: negative frame length");
        return;
      end if;
      sum := sum + frames(frames'low + i);
    end loop;
    if sum /= data'length then
      tbf_fail("tbf_bv_write_frames: frame lengths do not sum to count");
      return;
    end if;
    file_open(st, f, path, write_mode);
    if st /= open_ok then
      tbf_fail("tbf_bv_write_frames: cannot open " & path);
      return;
    end if;
    p_write_header(f, dtype, 1, data'length);
    for i in 0 to data'length - 1 loop
      word := data(data'low + i);
      if not f_in_dtype(word, dtype) then
        file_close(f);
        tbf_fail("tbf_bv_write_frames: value out of range");
        return;
      end if;
      p_write_ix(f, word, dtype);
    end loop;
    p_write_frame_table(f, frames);
    file_close(f);
  end procedure tbf_bv_write_frames;

  impure function tbf_bv_count (path : string) return natural is
    file f : t_bin_file;
    variable dtype : integer;
    variable flags : integer;
    variable count : integer;
    variable good : boolean;
  begin
    p_open_tbv2(path, "tbf_bv_count", f, dtype, flags, count, good);
    if not good then
      return 0;
    end if;
    file_close(f);
    if count < 0 then
      tbf_fail("tbf_bv_count: negative count in " & path);
      return 0;
    end if;
    return count;
  end function tbf_bv_count;

  impure function tbf_bv_read_i (path : string) return integer_vector is
    file f : t_bin_file;
    variable dtype : integer;
    variable flags : integer;
    variable count : integer;
    variable good : boolean;
    variable word : integer;
    variable acc : t_i32_acc;

    impure function take_n (n : positive) return integer_vector is
      variable y : integer_vector(0 to n - 1);
    begin
      y := acc.all;
      deallocate(acc);
      acc := null;
      return y;
    end function take_n;
  begin
    p_open_tbv2(path, "tbf_bv_read_i", f, dtype, flags, count, good);
    if not good then
      return (0 => 0);
    end if;
    if dtype /= tbf_bv_i8 and dtype /= tbf_bv_i16 and dtype /= tbf_bv_i32 then
      file_close(f);
      tbf_fail("tbf_bv_read_i: dtype is not an integer code in " & path);
      return (0 => 0);
    end if;
    if count < 1 then
      file_close(f);
      tbf_fail("tbf_bv_read_i: empty vector in " & path);
      return (0 => 0);
    end if;
    acc := new integer_vector(0 to count - 1);
    for i in 0 to count - 1 loop
      p_read_ix(f, dtype, word, good);
      if not good then
        deallocate(acc);
        file_close(f);
        tbf_fail("tbf_bv_read_i: short body in " & path);
        return (0 => 0);
      end if;
      acc(i) := word;
    end loop;
    file_close(f);
    return take_n(count);
  end function tbf_bv_read_i;

  impure function tbf_bv_read_f64 (path : string) return real_vector is
    file f : t_bin_file;
    variable dtype : integer;
    variable flags : integer;
    variable count : integer;
    variable good : boolean;
    variable word : real;
    variable acc : t_real_acc;

    impure function take_n (n : positive) return real_vector is
      variable y : real_vector(0 to n - 1);
    begin
      y := acc.all;
      deallocate(acc);
      acc := null;
      return y;
    end function take_n;
  begin
    p_open_tbv2(path, "tbf_bv_read_f64", f, dtype, flags, count, good);
    if not good then
      return (0 => 0.0);
    end if;
    if dtype /= tbf_bv_f64 then
      file_close(f);
      tbf_fail("tbf_bv_read_f64: dtype is not f64 in " & path);
      return (0 => 0.0);
    end if;
    if count < 1 then
      file_close(f);
      tbf_fail("tbf_bv_read_f64: empty vector in " & path);
      return (0 => 0.0);
    end if;
    acc := new real_vector(0 to count - 1);
    for i in 0 to count - 1 loop
      p_read_f64(f, word, good);
      if not good then
        deallocate(acc);
        file_close(f);
        tbf_fail("tbf_bv_read_f64: short body in " & path);
        return (0 => 0.0);
      end if;
      acc(i) := word;
    end loop;
    file_close(f);
    return take_n(count);
  end function tbf_bv_read_f64;

  procedure tbf_bv_read_frames (
    path   : string;
    data   : inout t_ivec_acc;
    frames : inout t_ivec_acc
  ) is
    file f : t_bin_file;
    variable dtype : integer;
    variable flags : integer;
    variable count : integer;
    variable good : boolean;
    variable word : integer;
    variable nframes : integer;
    variable sum : integer := 0;
    variable acc : t_ivec_acc;
    variable facc : t_ivec_acc;
  begin
    if data /= null then
      deallocate(data);
    end if;
    if frames /= null then
      deallocate(frames);
    end if;
    data := null;
    frames := null;
    p_open_tbv2(path, "tbf_bv_read_frames", f, dtype, flags, count, good);
    if not good then
      return;
    end if;
    if dtype /= tbf_bv_i8 and dtype /= tbf_bv_i16 and dtype /= tbf_bv_i32 then
      file_close(f);
      tbf_fail("tbf_bv_read_frames: dtype is not an integer code in " & path);
      return;
    end if;
    if flags mod 2 /= 1 then
      file_close(f);
      tbf_fail("tbf_bv_read_frames: file is not framed " & path);
      return;
    end if;
    if count < 1 then
      file_close(f);
      tbf_fail("tbf_bv_read_frames: empty vector in " & path);
      return;
    end if;
    acc := new integer_vector(0 to count - 1);
    for i in 0 to count - 1 loop
      p_read_ix(f, dtype, word, good);
      if not good then
        deallocate(acc);
        file_close(f);
        tbf_fail("tbf_bv_read_frames: short body in " & path);
        return;
      end if;
      acc(i) := word;
    end loop;
    p_read_u32(f, nframes, good);
    if not good or nframes < 1 then
      deallocate(acc);
      file_close(f);
      tbf_fail("tbf_bv_read_frames: bad nframes in " & path);
      return;
    end if;
    facc := new integer_vector(0 to nframes - 1);
    for i in 0 to nframes - 1 loop
      p_read_u32(f, word, good);
      if not good then
        deallocate(acc);
        deallocate(facc);
        file_close(f);
        tbf_fail("tbf_bv_read_frames: short frame table in " & path);
        return;
      end if;
      facc(i) := word;
      sum := sum + word;
    end loop;
    file_close(f);
    if sum /= count then
      deallocate(acc);
      deallocate(facc);
      tbf_fail("tbf_bv_read_frames: frame lengths do not sum to count in " & path);
      return;
    end if;
    data := acc;
    frames := facc;
  end procedure tbf_bv_read_frames;

  procedure tbf_bv_check_f64 (path : string; v : real_vector; what : string) is
    file f : t_bin_file;
    variable dtype : integer;
    variable flags : integer;
    variable count : integer;
    variable good : boolean;
    variable b : integer;
    variable got : t_f64_bytes;
    variable exp : t_f64_bytes;
    variable mismatch : boolean;
  begin
    p_open_tbv2(path, "tbf_bv_check_f64", f, dtype, flags, count, good);
    if not good then
      return;
    end if;
    if dtype /= tbf_bv_f64 or count /= v'length then
      file_close(f);
      tbf_fail(what & ": f64 header mismatch in " & path);
      return;
    end if;
    for i in 0 to v'length - 1 loop
      for k in 0 to 7 loop
        p_read_byte(f, b, good);
        if not good then
          file_close(f);
          tbf_fail(what & ": short f64 body in " & path);
          return;
        end if;
        got(k) := b;
      end loop;
      exp := f_pack_f64(v(v'low + i));
      if tbf_bv_f64_over(got) then
        -- This simulator cannot hold the file value; compare against the
        -- clamped value the reader returns.
        got := f_pack_f64(f_unpack_f64(got));
      end if;
      mismatch := false;
      for k in 0 to 7 loop
        if got(k) /= exp(k) then
          mismatch := true;
          exit;
        end if;
      end loop;
      if mismatch then
        file_close(f);
        tbf_fail(what & ": f64 bits differ at sample " & integer'image(i));
        return;
      end if;
    end loop;
    file_close(f);
    check_true(true, what);
  end procedure tbf_bv_check_f64;

end package body tbf_binio_pkg;
