--------------------------------------------------------------------------------
-- tbf_py_pkg.vhd
-- Lock-step Python co-simulation over VHDL-2008 textio (library tbf).
-- Wire protocol: lib/tbf/docs/guides/COSIM.md.
-- fifo: open/write/close the request pipe, then open/read/close the reply.
-- file: rewrite the request file, then poll the reply until the sequence
-- matches or poll_limit is exhausted.
-- Reals are written as 17 significant digits with a decimal point and an
-- exponent (r:1.0000000000000000e+00). Digits are generated from the binary
-- significand so the token round-trips through Python float() and real'value.
-- A bad reply never reaches integer'value or real'value.
-- Failures call tbf_fail("PY <op>: <reason>"). When stop_on_fail is false
-- the call returns a neutral value and py_last_error holds that text.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use std.textio.all;

library tbf;
use tbf.tbf_py_state_pkg.all;
use tbf.tbf_pkg.all;

package tbf_py_pkg is

  shared variable py_state : t_py_state;

  procedure py_init(
    mode       : string := "";
    req        : string := "";
    rsp        : string := "";
    poll_limit : integer := 0
  );
  procedure py_close;

  impure function pa_int(v : integer) return string;
  impure function pa_real(v : real) return string;
  impure function pa_ints(v : integer_vector) return string;
  impure function pa_reals(v : real_vector) return string;
  impure function pa_slv(v : std_logic_vector) return string;
  impure function pa_hex(v : std_logic_vector) return string;
  impure function pa_str(v : string) return string;

  impure function py_raw(op : string; args : string := "") return string;
  impure function py_int(op : string; args : string := "") return integer;
  impure function py_real(op : string; args : string := "") return real;
  impure function py_ints(op : string; args : string := "") return integer_vector;
  impure function py_ints(op : string; expected_len : natural; args : string := "") return integer_vector;
  impure function py_reals(op : string; args : string := "") return real_vector;
  impure function py_reals(op : string; expected_len : natural; args : string := "") return real_vector;
  impure function py_slv(op : string; args : string := "") return std_logic_vector;
  impure function py_slv(op : string; width : natural; args : string := "") return std_logic_vector;
  impure function py_str(op : string; args : string := "") return string;
  impure function py_bool(op : string; args : string := "") return boolean;
  procedure py_call(op : string; args : string := "");

  -- Batch pattern: one string RPC returns a TBV2 path; one string RPC
  -- returns "ok" or a mismatch report. A report that is not "ok" fails
  -- through check_eq so the index lands in tbf_summary.json.
  impure function py_batch_stim(op : string; args : string := "") return string;
  procedure py_batch_check(op : string; args : string := "");

  impure function py_last_error return string;
  impure function py_calls return natural;
  impure function py_ok return boolean;

end package tbf_py_pkg;

package body tbf_py_pkg is

  type t_iv_acc is access integer_vector;
  type t_rv_acc is access real_vector;
  function f_empty_str return string is
    variable e : string(1 to 0);
  begin
    return e;
  end function f_empty_str;

  function f_empty_iv return integer_vector is
    variable e : integer_vector(0 downto 1);
  begin
    return e;
  end function f_empty_iv;

  function f_empty_rv return real_vector is
    variable e : real_vector(0 downto 1);
  begin
    return e;
  end function f_empty_rv;

  -- Access copies are taken by a nested take/take_n in each caller:
  -- a function formal cannot be mode inout (IEEE 1076-2008 4.2.2.1).

  function f_eq(a, b : string) return boolean is
  begin
    if a'length /= b'length then
      return false;
    end if;
    for i in 0 to a'length - 1 loop
      if a(a'left + i) /= b(b'left + i) then
        return false;
      end if;
    end loop;
    return true;
  end function f_eq;

  function f_img(n : integer) return string is
    constant raw : string := integer'image(n);
  begin
    if raw'length > 0 and raw(raw'left) = ' ' then
      return raw(raw'left + 1 to raw'right);
    end if;
    return raw;
  end function f_img;

  function f_is_digit(c : character) return boolean is
  begin
    return c >= '0' and c <= '9';
  end function f_is_digit;

  function f_hex_val(c : character) return integer is
  begin
    if c >= '0' and c <= '9' then
      return character'pos(c) - character'pos('0');
    elsif c >= 'A' and c <= 'F' then
      return character'pos(c) - character'pos('A') + 10;
    elsif c >= 'a' and c <= 'f' then
      return character'pos(c) - character'pos('a') + 10;
    end if;
    return -1;
  end function f_hex_val;

  function f_hex_ch(n : integer) return character is
    constant c_Hex : string := "0123456789ABCDEF";
  begin
    if n < 0 or n > 15 then
      return '0';
    end if;
    return c_Hex(c_Hex'left + n);
  end function f_hex_ch;

  -- Toward-zero truncation. integer() rounds to nearest, and a halfway
  -- case is tool-defined, so this only uses it away from .5.
  function f_trunc(x : real) return integer is
    variable n : integer;
  begin
    if x >= 0.0 then
      n := integer(x);
      if real(n) > x then
        n := n - 1;
      end if;
    else
      n := integer(x);
      if real(n) < x then
        n := n + 1;
      end if;
    end if;
    return n;
  end function f_trunc;


  -- 17 significant digits, always with '.' and a signed exponent.
  -- Built from the power-of-two significand so the decimal is correctly
  -- rounded (17 digits is enough for an IEEE-754 binary64 round trip).
  impure function f_fmt_real(x : real) return string is
    constant c_Maxd : integer := 48;
    type t_digs is array (0 to c_Maxd - 1) of integer;
    variable neg    : boolean;
    variable ax     : real;
    variable pow2   : real;
    variable p52    : real;
    variable mv     : real;
    variable lo_r   : real;
    variable frac   : real;
    variable e      : integer;
    variable hi     : integer;
    variable lo     : integer;
    variable true_e : integer;
    variable exp10  : integer;
    variable nd     : integer;
    variable digs   : t_digs;
    variable carry  : integer;
    variable cur    : integer;
    variable remd    : integer;
    variable t      : integer;
    variable rnd    : integer;
    variable k      : integer;
    variable eabs   : integer;
    variable img    : line;
    variable guard  : integer;
    variable s      : string(1 to 32);
    variable sp     : integer;

  begin
    neg := false;
    if x = 0.0 then
      write(img, real'image(x));
      if img /= null and img'length > 0 and img.all(img'left) = '-' then
        neg := true;
      end if;
      if img /= null then
        deallocate(img);
      end if;
      if neg then
        return "-0.00000000000000000e+00";
      end if;
      return "0.00000000000000000e+00";
    end if;
    if x < 0.0 then
      neg := true;
      ax := -x;
    else
      ax := x;
    end if;

    pow2 := 1.0;
    e := 0;
    if ax >= 1.0 then
      while ax >= pow2 * 2.0 loop
        if pow2 >= 8.98846567431158e307 then
          exit;
        end if;
        pow2 := pow2 * 2.0;
        e := e + 1;
      end loop;
    else
      while ax < pow2 loop
        pow2 := pow2 / 2.0;
        e := e - 1;
        if e < -1200 then
          exit;
        end if;
      end loop;
    end if;

    p52 := 1.0;
    for i in 1 to 52 loop
      p52 := p52 * 2.0;
    end loop;
    mv := ax / pow2 * p52;
    hi := f_trunc(mv / 67108864.0);
    lo_r := mv - real(hi) * 67108864.0;
    if lo_r < 0.0 then
      hi := hi - 1;
      lo_r := lo_r + 67108864.0;
    end if;
    lo := f_trunc(lo_r);
    frac := lo_r - real(lo);
    if frac > 0.5 then
      lo := lo + 1;
    elsif frac < -0.5 then
      lo := lo - 1;
    end if;
    if lo >= 67108864 then
      hi := hi + 1;
      lo := lo - 67108864;
    elsif lo < 0 then
      hi := hi - 1;
      lo := lo + 67108864;
    end if;

    nd := 0;
    while hi /= 0 or lo /= 0 loop
      remd := (hi * 4 + lo) mod 10;
      -- (hi * 2^26 + lo) / 10, all in integers. 2^26 ≡ 4 (mod 10).
      cur := hi mod 10;
      hi := hi / 10;
      cur := cur * 67108864 + lo;
      lo := cur / 10;
      hi := hi + lo / 67108864;
      lo := lo mod 67108864;
      digs(nd) := remd;
      nd := nd + 1;
      if nd >= c_Maxd then
        exit;
      end if;
    end loop;
    if nd = 0 then
      digs(0) := 0;
      nd := 1;
    end if;
    -- digs(0) is the LSD. Reverse to MSD-first in the low nd slots.
    for i in 0 to nd / 2 - 1 loop
      t := digs(i);
      digs(i) := digs(nd - 1 - i);
      digs(nd - 1 - i) := t;
    end loop;
    exp10 := nd - 1;
    true_e := e - 52;

    if true_e >= 0 then
      for nrep in 1 to true_e loop
        carry := 0;
        for i in nd - 1 downto 0 loop
          t := digs(i) * 2 + carry;
          digs(i) := t mod 10;
          carry := t / 10;
        end loop;
        if carry /= 0 then
          if nd < c_Maxd then
            for i in nd downto 1 loop
              digs(i) := digs(i - 1);
            end loop;
            digs(0) := carry;
            nd := nd + 1;
          else
            for i in c_Maxd - 1 downto 1 loop
              digs(i) := digs(i - 1);
            end loop;
            digs(0) := carry;
          end if;
          exp10 := exp10 + 1;
        end if;
      end loop;
    elsif true_e < 0 then
      for nrep in 1 to -true_e loop
        remd := 0;
        for i in 0 to nd - 1 loop
          cur := remd * 10 + digs(i);
          digs(i) := cur / 2;
          remd := cur mod 2;
        end loop;
        if remd /= 0 and nd < c_Maxd then
          digs(nd) := 5;
          nd := nd + 1;
        end if;
        while nd > 1 and digs(0) = 0 loop
          for i in 0 to nd - 2 loop
            digs(i) := digs(i + 1);
          end loop;
          nd := nd - 1;
          exp10 := exp10 - 1;
        end loop;
        if nd = 1 and digs(0) = 0 then
          exp10 := 0;
        end if;
      end loop;
    end if;

    guard := 0;
    if nd > 17 then
      rnd := digs(17);
      if nd > 18 then
        for i in 18 to nd - 1 loop
          if digs(i) /= 0 then
            guard := 1;
          end if;
        end loop;
      end if;
      nd := 17;
      if rnd >= 5 then
        k := 16;
        while k >= 0 loop
          if digs(k) < 9 then
            digs(k) := digs(k) + 1;
            exit;
          end if;
          digs(k) := 0;
          k := k - 1;
        end loop;
        if k < 0 then
          digs(0) := 1;
          for i in 1 to 16 loop
            digs(i) := 0;
          end loop;
          nd := 17;
          exp10 := exp10 + 1;
        end if;
      end if;
    end if;
    while nd < 17 loop
      digs(nd) := 0;
      nd := nd + 1;
    end loop;

    sp := 1;
    if neg then
      s(sp) := '-';
      sp := sp + 1;
    end if;
    s(sp) := character'val(character'pos('0') + digs(0));
    sp := sp + 1;
    s(sp) := '.';
    sp := sp + 1;
    for i in 1 to 16 loop
      s(sp) := character'val(character'pos('0') + digs(i));
      sp := sp + 1;
    end loop;
    s(sp) := 'e';
    sp := sp + 1;
    if exp10 < 0 then
      s(sp) := '-';
      eabs := -exp10;
    else
      s(sp) := '+';
      eabs := exp10;
    end if;
    sp := sp + 1;
    -- No leading zeros. Stock NVC reads "e-01" as 1 and "e+02" as the
    -- mantissa with the exponent dropped. "e-1" and "e+2" are correct there.
    if eabs >= 100 then
      s(sp) := character'val(character'pos('0') + (eabs / 100) mod 10);
      sp := sp + 1;
    end if;
    if eabs >= 10 then
      s(sp) := character'val(character'pos('0') + (eabs / 10) mod 10);
      sp := sp + 1;
    end if;
    s(sp) := character'val(character'pos('0') + eabs mod 10);
    sp := sp + 1;
    return s(1 to sp - 1);
  end function f_fmt_real;

  procedure p_put_str(dst : inout string; pos : inout integer; src : string) is
  begin
    for i in 0 to src'length - 1 loop
      dst(pos) := src(src'left + i);
      pos := pos + 1;
    end loop;
  end procedure p_put_str;

  function f_img_len(n : integer) return integer is
    constant raw : string := integer'image(n);
  begin
    if raw'length > 0 and raw(raw'left) = ' ' then
      return raw'length - 1;
    end if;
    return raw'length;
  end function f_img_len;

  procedure p_put_img(dst : inout string; pos : inout integer; n : integer) is
    constant raw : string := integer'image(n);
    variable i : integer;
  begin
    i := raw'left;
    if raw'length > 0 and raw(raw'left) = ' ' then
      i := raw'left + 1;
    end if;
    while i <= raw'right loop
      dst(pos) := raw(i);
      pos := pos + 1;
      i := i + 1;
    end loop;
  end procedure p_put_img;

  impure function pa_int(v : integer) return string is
    variable l : line;
    impure function take_n (n : positive) return string is
      variable r : string(1 to n);
    begin
      r := l.all;
      deallocate(l);
      l := null;
      return r;
    end function take_n;

    impure function take return string is
    begin
      if l = null then
        return f_empty_str;
      end if;
      if l'length = 0 then
        deallocate(l);
        l := null;
        return f_empty_str;
      end if;
      return take_n(l'length);
    end function take;

  begin
    write(l, string'(" "));
    write(l, string'("i:"));
    write(l, f_img(v));
    if l = null or l'length = 0 then
      return f_empty_str;
    end if;
    return take;
  end function pa_int;

  impure function pa_real(v : real) return string is
    variable l : line;
    impure function take_n (n : positive) return string is
      variable r : string(1 to n);
    begin
      r := l.all;
      deallocate(l);
      l := null;
      return r;
    end function take_n;

    impure function take return string is
    begin
      if l = null then
        return f_empty_str;
      end if;
      if l'length = 0 then
        deallocate(l);
        l := null;
        return f_empty_str;
      end if;
      return take_n(l'length);
    end function take;

  begin
    write(l, string'(" "));
    write(l, string'("r:"));
    write(l, f_fmt_real(v));
    if l = null or l'length = 0 then
      return f_empty_str;
    end if;
    return take;
  end function pa_real;

  impure function pa_ints(v : integer_vector) return string is
    variable need : integer;
    variable buf : line;
    variable pos : integer;
    variable idx : integer;
    impure function take_n (n : positive) return string is
      variable r : string(1 to n);
    begin
      r := buf.all(1 to n);
      deallocate(buf);
      buf := null;
      return r;
    end function take_n;

  begin
    -- " iv:" plus one image and a comma per element (no comma on the first).
    need := 4;
    if v'length > 0 then
      idx := v'left;
      for n in 0 to v'length - 1 loop
        if n /= 0 then
          need := need + 1;
        end if;
        need := need + f_img_len(v(idx));
        if v'ascending then
          idx := idx + 1;
        else
          idx := idx - 1;
        end if;
      end loop;
    end if;
    buf := new string(1 to need);
    pos := 1;
    p_put_str(buf.all, pos, " iv:");
    if v'length > 0 then
      idx := v'left;
      for n in 0 to v'length - 1 loop
        if n /= 0 then
          buf.all(pos) := ',';
          pos := pos + 1;
        end if;
        p_put_img(buf.all, pos, v(idx));
        if v'ascending then
          idx := idx + 1;
        else
          idx := idx - 1;
        end if;
      end loop;
    end if;
    return take_n(need);
  end function pa_ints;

  impure function pa_reals(v : real_vector) return string is
    -- 24 covers sign, 17 digits, dot, exponent mark, sign and three digits.
    constant c_Tok : integer := 24;
    variable need : integer;
    variable buf : line;
    variable pos : integer;
    variable idx : integer;
    impure function take_n (n : positive) return string is
      variable r : string(1 to n);
    begin
      r := buf.all(1 to n);
      deallocate(buf);
      buf := null;
      return r;
    end function take_n;

    procedure p_put_real(x : real) is
      constant s : string := f_fmt_real(x);
    begin
      for i in 0 to s'length - 1 loop
        buf.all(pos) := s(s'left + i);
        pos := pos + 1;
      end loop;
    end procedure p_put_real;

  begin
    need := 4;
    if v'length > 1 then
      need := need + (v'length - 1);
    end if;
    need := need + v'length * c_Tok;
    buf := new string(1 to need);
    pos := 1;
    p_put_str(buf.all, pos, " rv:");
    if v'length > 0 then
      idx := v'left;
      for n in 0 to v'length - 1 loop
        if n /= 0 then
          buf.all(pos) := ',';
          pos := pos + 1;
        end if;
        p_put_real(v(idx));
        if v'ascending then
          idx := idx + 1;
        else
          idx := idx - 1;
        end if;
      end loop;
    end if;
    return take_n(pos - 1);
  end function pa_reals;

  function f_bit_ch(b : std_logic) return character is
  begin
    case b is
      when '0' => return '0';
      when '1' => return '1';
      when 'U' => return 'U';
      when 'X' => return 'X';
      when 'Z' => return 'Z';
      when 'W' => return 'W';
      when 'L' => return 'L';
      when 'H' => return 'H';
      when '-' => return '-';
      when others => return 'X';
    end case;
  end function f_bit_ch;

  function f_is_meta(b : std_logic) return boolean is
  begin
    return b /= '0' and b /= '1';
  end function f_is_meta;

  impure function pa_slv(v : std_logic_vector) return string is
    variable buf : line;
    variable pos : integer;
    variable idx : integer;
    impure function take_n (n : positive) return string is
      variable r : string(1 to n);
    begin
      r := buf.all(1 to n);
      deallocate(buf);
      buf := null;
      return r;
    end function take_n;

  begin
    buf := new string(1 to 3 + v'length);
    pos := 1;
    p_put_str(buf.all, pos, " b:");
    if v'length > 0 then
      idx := v'left;
      for n in 0 to v'length - 1 loop
        buf.all(pos) := f_bit_ch(v(idx));
        pos := pos + 1;
        if v'ascending then
          idx := idx + 1;
        else
          idx := idx - 1;
        end if;
      end loop;
    end if;
    return take_n(3 + v'length);
  end function pa_slv;

  impure function pa_hex(v : std_logic_vector) return string is
    variable buf : line;
    variable bits : std_logic_vector(v'length - 1 downto 0);
    variable idx : integer;
    variable nib : integer;
    variable meta : boolean;
    variable nhex : integer;
    variable hexd : integer;
    variable shift : integer;
    variable pos : integer;
    variable wlen : integer;
    impure function take_n (n : positive) return string is
      variable r : string(1 to n);
    begin
      r := buf.all(1 to n);
      deallocate(buf);
      buf := null;
      return r;
    end function take_n;

  begin
    meta := false;
    if v'length > 0 then
      idx := v'left;
      for n in 0 to v'length - 1 loop
        bits(v'length - 1 - n) := v(idx);
        if f_is_meta(v(idx)) then
          meta := true;
        end if;
        if v'ascending then
          idx := idx + 1;
        else
          idx := idx - 1;
        end if;
      end loop;
    end if;
    if meta then
      return pa_slv(v);
    end if;
    if v'length = 0 then
      buf := new string(1 to 5);
      buf.all := " x:/0";
      return take_n(5);
    end if;
    nhex := (v'length + 3) / 4;
    wlen := f_img_len(v'length);
    buf := new string(1 to 4 + nhex + wlen);
    pos := 1;
    p_put_str(buf.all, pos, " x:");
    for h in nhex - 1 downto 0 loop
      hexd := 0;
      for b in 3 downto 0 loop
        shift := h * 4 + b;
        hexd := hexd * 2;
        if shift < v'length and bits(shift) = '1' then
          hexd := hexd + 1;
        end if;
      end loop;
      buf.all(pos) := f_hex_ch(hexd);
      pos := pos + 1;
    end loop;
    buf.all(pos) := '/';
    pos := pos + 1;
    p_put_img(buf.all, pos, v'length);
    return take_n(4 + nhex + wlen);
  end function pa_hex;

  impure function pa_str(v : string) return string is
    variable buf : line;
    variable p : integer;
    variable c : character;
    variable need : integer;
    variable pos : integer;
    impure function take_n (n : positive) return string is
      variable r : string(1 to n);
    begin
      r := buf.all(1 to n);
      deallocate(buf);
      buf := null;
      return r;
    end function take_n;

  begin
    need := 3;
    if v'length > 0 then
      for n in 0 to v'length - 1 loop
        c := v(v'left + n);
        p := character'pos(c);
        if c = '%' or p < 33 or p > 126 then
          need := need + 3;
        else
          need := need + 1;
        end if;
      end loop;
    end if;
    buf := new string(1 to need);
    pos := 1;
    p_put_str(buf.all, pos, " s:");
    if v'length > 0 then
      for n in 0 to v'length - 1 loop
        c := v(v'left + n);
        p := character'pos(c);
        if c = '%' or p < 33 or p > 126 then
          buf.all(pos) := '%';
          pos := pos + 1;
          buf.all(pos) := f_hex_ch(p / 16);
          pos := pos + 1;
          buf.all(pos) := f_hex_ch(p mod 16);
          pos := pos + 1;
        else
          buf.all(pos) := c;
          pos := pos + 1;
        end if;
      end loop;
    end if;
    return take_n(need);
  end function pa_str;

  impure function f_trim(s : string) return string is
    variable a : integer;
    variable b : integer;
    variable l : line;
    impure function take_n (n : positive) return string is
      variable r : string(1 to n);
    begin
      r := l.all;
      deallocate(l);
      l := null;
      return r;
    end function take_n;

    impure function take return string is
    begin
      if l = null then
        return f_empty_str;
      end if;
      if l'length = 0 then
        deallocate(l);
        l := null;
        return f_empty_str;
      end if;
      return take_n(l'length);
    end function take;

  begin
    if s'length = 0 then
      return f_empty_str;
    end if;
    a := 0;
    while a < s'length loop
      exit when s(s'left + a) /= ' ' and s(s'left + a) /= character'val(13)
        and s(s'left + a) /= character'val(9);
      a := a + 1;
    end loop;
    b := s'length - 1;
    while b >= a loop
      exit when s(s'left + b) /= ' ' and s(s'left + b) /= character'val(13)
        and s(s'left + b) /= character'val(9);
      b := b - 1;
    end loop;
    if b < a then
      return f_empty_str;
    end if;
    for i in a to b loop
      write(l, s(s'left + i));
    end loop;
    if l = null or l'length = 0 then
      return f_empty_str;
    end if;
    return take;
  end function f_trim;

  -- Integer literal check. Rejects anything integer'value might throw on,
  -- including values outside -2147483647 .. 2147483647.
  function f_int_ok(s : string) return boolean is
    variable i : integer;
    variable saw : boolean;
    variable neg : boolean;
    variable digits : integer;
    variable c : character;
  begin
    if s'length = 0 then
      return false;
    end if;
    i := 0;
    neg := false;
    if s(s'left) = '+' or s(s'left) = '-' then
      neg := s(s'left) = '-';
      i := 1;
    end if;
    if i >= s'length then
      return false;
    end if;
    saw := false;
    digits := 0;
    while i < s'length loop
      c := s(s'left + i);
      if not f_is_digit(c) then
        return false;
      end if;
      saw := true;
      digits := digits + 1;
      i := i + 1;
    end loop;
    if not saw or digits > 10 then
      return false;
    end if;
    if digits = 10 then
      if neg then
        if s'length /= 11 then
          return false;
        end if;
        if s(s'left + 1 to s'right) > "2147483647" then
          return false;
        end if;
      else
        if s(s'left) = '+' then
          if s(s'left + 1 to s'right) > "2147483647" then
            return false;
          end if;
        else
          if s > "2147483647" then
            return false;
          end if;
        end if;
      end if;
    end if;
    return true;
  end function f_int_ok;

  function f_real_ok(s : string) return boolean is
    variable i : integer;
    variable c : character;
    variable saw_digit : boolean;
    variable saw_dot : boolean;
    variable exp_i : integer;
    variable exp_neg : boolean;
    variable exp_digits : integer;
    variable exp_val : integer;
  begin
    if s'length = 0 or s'length > 64 then
      return false;
    end if;
    i := 0;
    if s(s'left) = '+' or s(s'left) = '-' then
      i := 1;
    end if;
    saw_digit := false;
    saw_dot := false;
    while i < s'length loop
      c := s(s'left + i);
      if f_is_digit(c) then
        saw_digit := true;
        i := i + 1;
      elsif c = '.' and not saw_dot then
        saw_dot := true;
        i := i + 1;
      elsif c = 'e' or c = 'E' then
        exit;
      else
        return false;
      end if;
    end loop;
    if not saw_digit or not saw_dot then
      return false;
    end if;
    if i >= s'length then
      return true;
    end if;
    if s(s'left + i) /= 'e' and s(s'left + i) /= 'E' then
      return false;
    end if;
    i := i + 1;
    exp_neg := false;
    if i < s'length and (s(s'left + i) = '+' or s(s'left + i) = '-') then
      exp_neg := s(s'left + i) = '-';
      i := i + 1;
    end if;
    if i >= s'length then
      return false;
    end if;
    exp_digits := 0;
    exp_val := 0;
    while i < s'length loop
      c := s(s'left + i);
      if not f_is_digit(c) then
        return false;
      end if;
      exp_digits := exp_digits + 1;
      if exp_digits > 3 then
        return false;
      end if;
      exp_val := exp_val * 10 + (character'pos(c) - character'pos('0'));
      i := i + 1;
    end loop;
    if exp_digits = 0 then
      return false;
    end if;
    if exp_neg then
      return exp_val <= 324;
    end if;
    return exp_val <= 308;
  end function f_real_ok;

  procedure p_fail(op : string; reason : string; quiet : boolean) is
    variable msg : line;
  begin
    write(msg, string'("PY "));
    write(msg, op);
    write(msg, string'(": "));
    write(msg, reason);
    py_state.set_ok(false);
    py_state.set_error(msg.all);
    if not quiet then
      tbf_fail(msg.all);
    end if;
    deallocate(msg);
  end procedure p_fail;

  procedure p_read_cfg(
    variable mode_o : inout line;
    variable req_o  : inout line;
    variable rsp_o  : inout line;
    variable poll_o : inout integer;
    variable saw_poll : inout boolean
  ) is
    file f : text;
    variable st : file_open_status;
    variable l : line;
    variable s : line;
    variable raw : line;
    variable eq : integer;
    variable key : line;
    variable val : line;
    variable i : integer;
  begin
    file_open(st, f, "tbf_py.cfg", read_mode);
    if st /= open_ok then
      return;
    end if;
    while not endfile(f) loop
      readline(f, raw);
      if raw = null or raw'length = 0 then
        next;
      end if;
      s := null;
      write(s, f_trim(raw.all));
      deallocate(raw);
      if s = null or s'length = 0 then
        if s /= null then
          deallocate(s);
        end if;
        next;
      end if;
      if s.all(s'left) = '#' then
        deallocate(s);
        next;
      end if;
      eq := 0;
      for n in 0 to s'length - 1 loop
        if s.all(s'left + n) = '=' then
          eq := n;
          exit;
        end if;
      end loop;
      if eq = 0 and s.all(s'left) /= '=' then
        -- no equals, or equals at the first character: ignore
        if s.all(s'left) /= '=' then
          deallocate(s);
          next;
        end if;
      end if;
      -- Find '=' position in absolute form.
      i := -1;
      for n in 0 to s'length - 1 loop
        if s.all(s'left + n) = '=' then
          i := n;
          exit;
        end if;
      end loop;
      if i <= 0 then
        deallocate(s);
        next;
      end if;
      key := null;
      val := null;
      for n in 0 to i - 1 loop
        write(key, s.all(s'left + n));
      end loop;
      for n in i + 1 to s'length - 1 loop
        write(val, s.all(s'left + n));
      end loop;
      deallocate(s);
      if key /= null then
        if f_eq(f_trim(key.all), "mode") and val /= null then
          if mode_o /= null then
            deallocate(mode_o);
          end if;
          write(mode_o, f_trim(val.all));
        elsif f_eq(f_trim(key.all), "req") and val /= null then
          if req_o /= null then
            deallocate(req_o);
          end if;
          write(req_o, f_trim(val.all));
        elsif f_eq(f_trim(key.all), "rsp") and val /= null then
          if rsp_o /= null then
            deallocate(rsp_o);
          end if;
          write(rsp_o, f_trim(val.all));
        elsif f_eq(f_trim(key.all), "poll_limit") and val /= null then
          if f_int_ok(f_trim(val.all)) then
            poll_o := integer'value(f_trim(val.all));
            saw_poll := true;
          end if;
        end if;
        deallocate(key);
      end if;
      if val /= null then
        deallocate(val);
      end if;
    end loop;
    file_close(f);
  end procedure p_read_cfg;

  -- Returns the reply payload after "OK ". On failure returns an empty
  -- string, sets py_ok false, and (unless quiet) calls tbf_fail.
  impure function f_exchange(op : string; args : string; quiet : boolean) return string is
    file f_req : text;
    file f_rsp : text;
    variable st : file_open_status;
    variable l : line;
    variable line_s : line;
    variable seq : integer;
    variable mode : line;
    variable reqp : line;
    variable rspp : line;
    variable polls : integer;
    variable limit : integer;
    variable got : integer;
    variable pos : integer;
    variable ch : character;
    variable payload : line;
    variable is_file : boolean;
    variable matched : boolean;
    variable attempt : integer;
    impure function take_n (n : positive) return string is
      variable r : string(1 to n);
    begin
      r := payload.all;
      deallocate(payload);
      payload := null;
      return r;
    end function take_n;

    impure function take return string is
    begin
      if payload = null then
        return f_empty_str;
      end if;
      if payload'length = 0 then
        deallocate(payload);
        payload := null;
        return f_empty_str;
      end if;
      return take_n(payload'length);
    end function take;

  begin
    py_state.add_call;
    py_state.set_ok(true);
    py_state.set_error(f_empty_str);
    write(mode, py_state.mode);
    write(reqp, py_state.req_path);
    write(rspp, py_state.rsp_path);
    limit := py_state.poll_limit;
    if limit < 1 then
      limit := 1;
    end if;
    seq := py_state.take_seq;
    is_file := f_eq(mode.all, "file");
    write(l, f_img(seq));
    write(l, string'(" "));
    write(l, op);
    if args'length > 0 then
      write(l, args);
    end if;

    if is_file then
      attempt := 0;
      st := name_error;
      while attempt < limit loop
        file_open(st, f_req, reqp.all, write_mode);
        exit when st = open_ok;
        attempt := attempt + 1;
      end loop;
      if st /= open_ok then
        p_fail(op, "cannot open request file", quiet);
        deallocate(l);
        deallocate(mode);
        deallocate(reqp);
        deallocate(rspp);
        return f_empty_str;
      end if;
    else
      file_open(st, f_req, reqp.all, write_mode);
      if st /= open_ok then
        p_fail(op, "cannot open request pipe", quiet);
        deallocate(l);
        deallocate(mode);
        deallocate(reqp);
        deallocate(rspp);
        return f_empty_str;
      end if;
    end if;
    writeline(f_req, l);
    file_close(f_req);

    if not is_file then
      file_open(st, f_rsp, rspp.all, read_mode);
      if st /= open_ok then
        p_fail(op, "cannot open response pipe", quiet);
        deallocate(mode);
        deallocate(reqp);
        deallocate(rspp);
        return f_empty_str;
      end if;
      if endfile(f_rsp) then
        file_close(f_rsp);
        p_fail(op, "empty response", quiet);
        deallocate(mode);
        deallocate(reqp);
        deallocate(rspp);
        return f_empty_str;
      end if;
      readline(f_rsp, line_s);
      file_close(f_rsp);
    else
      polls := 0;
      matched := false;
      while polls < limit loop
        polls := polls + 1;
        file_open(st, f_rsp, rspp.all, read_mode);
        if st = open_ok then
          if not endfile(f_rsp) then
            readline(f_rsp, line_s);
            file_close(f_rsp);
            if line_s /= null and line_s'length > 0 then
              -- Parse a leading sequence. A mismatch keeps polling.
              got := 0;
              pos := 0;
              if f_is_digit(line_s.all(line_s'left)) then
                while pos < line_s'length and f_is_digit(line_s.all(line_s'left + pos)) loop
                  got := got * 10 + (character'pos(line_s.all(line_s'left + pos)) - character'pos('0'));
                  pos := pos + 1;
                  if pos > 9 then
                    exit;
                  end if;
                end loop;
                if pos < line_s'length and got = seq
                   and (line_s.all(line_s'left + pos) = ' ' or line_s.all(line_s'left + pos) = character'val(9)) then
                  matched := true;
                  exit;
                end if;
              end if;
            end if;
            if line_s /= null then
              deallocate(line_s);
            end if;
          else
            file_close(f_rsp);
          end if;
        end if;
      end loop;
      if not matched then
        write(payload, string'("no response after "));
        write(payload, f_img(limit));
        write(payload, string'(" polls"));
        p_fail(op, payload.all, quiet);
        deallocate(payload);
        deallocate(mode);
        deallocate(reqp);
        deallocate(rspp);
        return f_empty_str;
      end if;
    end if;

    if line_s = null or line_s'length = 0 then
      p_fail(op, "empty response", quiet);
      if line_s /= null then
        deallocate(line_s);
      end if;
      deallocate(mode);
      deallocate(reqp);
      deallocate(rspp);
      return f_empty_str;
    end if;

    -- Strip a trailing CR.
    if line_s.all(line_s'right) = character'val(13) and line_s'length > 0 then
      -- rebuild without CR
      payload := null;
      if line_s'length > 1 then
        write(payload, line_s.all(line_s'left to line_s'right - 1));
      end if;
      deallocate(line_s);
      line_s := payload;
      payload := null;
    end if;

    pos := 0;
    got := 0;
    if line_s = null or line_s'length = 0 or not f_is_digit(line_s.all(line_s'left)) then
      p_fail(op, "malformed reply", quiet);
      if line_s /= null then
        deallocate(line_s);
      end if;
      deallocate(mode);
      deallocate(reqp);
      deallocate(rspp);
      return f_empty_str;
    end if;
    while pos < line_s'length and f_is_digit(line_s.all(line_s'left + pos)) loop
      got := got * 10 + (character'pos(line_s.all(line_s'left + pos)) - character'pos('0'));
      pos := pos + 1;
      if pos > 9 then
        p_fail(op, "malformed reply", quiet);
        deallocate(line_s);
        deallocate(mode);
        deallocate(reqp);
        deallocate(rspp);
        return f_empty_str;
      end if;
    end loop;
    if got /= seq then
      p_fail(op, "seq mismatch got " & f_img(got) & " want " & f_img(seq), quiet);
      deallocate(line_s);
      deallocate(mode);
      deallocate(reqp);
      deallocate(rspp);
      return f_empty_str;
    end if;
    if pos >= line_s'length or line_s.all(line_s'left + pos) /= ' ' then
      p_fail(op, "malformed reply", quiet);
      deallocate(line_s);
      deallocate(mode);
      deallocate(reqp);
      deallocate(rspp);
      return f_empty_str;
    end if;
    pos := pos + 1;
    -- Status word.
    if pos + 2 < line_s'length
       and line_s.all(line_s'left + pos) = 'O'
       and line_s.all(line_s'left + pos + 1) = 'K'
       and line_s.all(line_s'left + pos + 2) = ' ' then
      pos := pos + 3;
      if pos < line_s'length then
        write(payload, line_s.all(line_s'left + pos to line_s'right));
      end if;
      deallocate(line_s);
      deallocate(mode);
      deallocate(reqp);
      deallocate(rspp);
      if payload = null then
        return f_empty_str;
      end if;
      if payload = null or payload'length = 0 then
      return f_empty_str;
    end if;
    return take;
    elsif pos + 3 < line_s'length
       and line_s.all(line_s'left + pos) = 'E'
       and line_s.all(line_s'left + pos + 1) = 'R'
       and line_s.all(line_s'left + pos + 2) = 'R'
       and line_s.all(line_s'left + pos + 3) = ' ' then
      pos := pos + 4;
      if pos < line_s'length then
        write(payload, line_s.all(line_s'left + pos to line_s'right));
      end if;
      deallocate(line_s);
      if payload = null then
        p_fail(op, "ERR", quiet);
        deallocate(mode);
        deallocate(reqp);
        deallocate(rspp);
        return f_empty_str;
      else
        p_fail(op, f_trim(payload.all), quiet);
        deallocate(mode);
        deallocate(reqp);
        deallocate(rspp);
        if payload = null or payload'length = 0 then
      return f_empty_str;
    end if;
    return take;
      end if;
    else
      p_fail(op, "malformed reply", quiet);
      deallocate(line_s);
      deallocate(mode);
      deallocate(reqp);
      deallocate(rspp);
      return f_empty_str;
    end if;
  end function f_exchange;

  impure function f_tag(s : string) return string is
    variable l : line;
    variable i : integer;
    impure function take_n (n : positive) return string is
      variable r : string(1 to n);
    begin
      r := l.all;
      deallocate(l);
      l := null;
      return r;
    end function take_n;

    impure function take return string is
    begin
      if l = null then
        return f_empty_str;
      end if;
      if l'length = 0 then
        deallocate(l);
        l := null;
        return f_empty_str;
      end if;
      return take_n(l'length);
    end function take;

  begin
    if s'length = 0 then
      return f_empty_str;
    end if;
    i := 0;
    while i < s'length and s(s'left + i) /= ':' loop
      write(l, s(s'left + i));
      i := i + 1;
      if i > 4 then
        exit;
      end if;
    end loop;
    if l = null or l'length = 0 then
      return f_empty_str;
    end if;
    return take;
  end function f_tag;

  function f_body(s : string) return string is
    variable i : integer;
    variable l : line;
  begin
    i := 0;
    while i < s'length and s(s'left + i) /= ':' loop
      i := i + 1;
    end loop;
    if i >= s'length then
      return f_empty_str;
    end if;
    if i + 1 >= s'length then
      return f_empty_str;
    end if;
    return s(s'left + i + 1 to s'right);
  end function f_body;

  impure function f_decode_str(s : string) return string is
    variable l : line;
    variable i : integer;
    variable h1 : integer;
    variable h2 : integer;
    variable c : character;
    impure function take_n (n : positive) return string is
      variable r : string(1 to n);
    begin
      r := l.all;
      deallocate(l);
      l := null;
      return r;
    end function take_n;

    impure function take return string is
    begin
      if l = null then
        return f_empty_str;
      end if;
      if l'length = 0 then
        deallocate(l);
        l := null;
        return f_empty_str;
      end if;
      return take_n(l'length);
    end function take;

  begin
    py_state.set_str_ok(true);
    i := 0;
    while i < s'length loop
      c := s(s'left + i);
      if c = '%' then
        if i + 2 >= s'length then
          py_state.set_str_ok(false);
          if l /= null then
            deallocate(l);
          end if;
          return f_empty_str;
        end if;
        h1 := f_hex_val(s(s'left + i + 1));
        h2 := f_hex_val(s(s'left + i + 2));
        if h1 < 0 or h2 < 0 then
          py_state.set_str_ok(false);
          if l /= null then
            deallocate(l);
          end if;
          return f_empty_str;
        end if;
        write(l, character'val(h1 * 16 + h2));
        i := i + 3;
      else
        write(l, c);
        i := i + 1;
      end if;
    end loop;
    if l = null or l'length = 0 then
      return f_empty_str;
    end if;
    return take;
  end function f_decode_str;

  function f_slv_bit(c : character) return std_logic is
  begin
    case c is
      when '0' => return '0';
      when '1' => return '1';
      when 'U' => return 'U';
      when 'X' => return 'X';
      when 'Z' => return 'Z';
      when 'W' => return 'W';
      when 'L' => return 'L';
      when 'H' => return 'H';
      when '-' => return '-';
      when others => return 'X';
    end case;
  end function f_slv_bit;

  -- The slv parser above is awkward with an unknown result size. A direct
  -- procedure builds the vector from the token into py_state. A procedure
  -- (not an impure function) so the call cannot be dropped when the result
  -- is unused: Questa vopt elides such calls and leaves slv_bad set.
  procedure p_slv_of(tok : string) is
    variable tag : line;
    variable body_s : line;
    variable slash : integer;
    variable width : integer;
    variable hex : line;
    variable wtxt : line;
    variable nib : integer;
    variable bit_i : integer;
    variable nbits : integer;
    variable bits : std_logic_vector(4095 downto 0);
    variable why : line;
    variable empty : std_logic_vector(0 downto 1);
  begin
    py_state.slv_reset;
    write(tag, f_tag(tok));
    write(body_s, f_body(tok));
    if tag = null then
      write(why, string'("malformed slv"));
      if body_s /= null then
        deallocate(body_s);
      end if;
      if why /= null then
        py_state.slv_err(why.all);
      end if;
      return;
    end if;
    if f_eq(tag.all, "b") then
      nbits := 0;
      if body_s /= null then
        nbits := body_s'length;
      end if;
      if nbits = 0 then
        deallocate(tag);
        if body_s /= null then
          deallocate(body_s);
        end if;
        py_state.slv_ok(empty);
        if why /= null then
          py_state.slv_err(why.all);
        end if;
        return;
      end if;
      if nbits > 4096 then
        write(why, string'("slv too long"));
        deallocate(tag);
        deallocate(body_s);
        if why /= null then
          py_state.slv_err(why.all);
        end if;
        return;
      end if;
      for n in 0 to nbits - 1 loop
        case body_s.all(body_s'left + n) is
          when '0' | '1' | 'U' | 'X' | 'Z' | 'W' | 'L' | 'H' | '-' =>
            bits(nbits - 1 - n) := f_slv_bit(body_s.all(body_s'left + n));
          when others =>
            write(why, string'("bad bit string"));
            deallocate(tag);
            deallocate(body_s);
            if why /= null then
              py_state.slv_err(why.all);
            end if;
            return;
        end case;
      end loop;
      deallocate(tag);
      deallocate(body_s);
      py_state.slv_ok(bits(nbits - 1 downto 0));
      if why /= null then
        py_state.slv_err(why.all);
      end if;
      return;
    elsif f_eq(tag.all, "x") then
      if body_s = null then
        write(why, string'("malformed hex"));
        deallocate(tag);
        if why /= null then
          py_state.slv_err(why.all);
        end if;
        return;
      end if;
      slash := -1;
      for n in 0 to body_s'length - 1 loop
        if body_s.all(body_s'left + n) = '/' then
          slash := n;
          exit;
        end if;
      end loop;
      if slash < 0 then
        write(why, string'("malformed hex"));
        deallocate(tag);
        deallocate(body_s);
        if why /= null then
          py_state.slv_err(why.all);
        end if;
        return;
      end if;
      for n in 0 to slash - 1 loop
        write(hex, body_s.all(body_s'left + n));
      end loop;
      for n in slash + 1 to body_s'length - 1 loop
        write(wtxt, body_s.all(body_s'left + n));
      end loop;
      if wtxt = null or not f_int_ok(wtxt.all) then
        write(why, string'("malformed hex width"));
        deallocate(tag);
        deallocate(body_s);
        if hex /= null then
          deallocate(hex);
        end if;
        if wtxt /= null then
          deallocate(wtxt);
        end if;
        if why /= null then
          py_state.slv_err(why.all);
        end if;
        return;
      end if;
      width := integer'value(wtxt.all);
      if hex /= null then
        for n in 0 to hex'length - 1 loop
          if f_hex_val(hex.all(hex'left + n)) < 0 then
            write(why, string'("bad hex digit"));
            deallocate(tag);
            deallocate(body_s);
            deallocate(hex);
            deallocate(wtxt);
            if why /= null then
              py_state.slv_err(why.all);
            end if;
            return;
          end if;
        end loop;
      end if;
      if width = 0 then
        deallocate(tag);
        deallocate(body_s);
        if hex /= null then
          deallocate(hex);
        end if;
        deallocate(wtxt);
        py_state.slv_ok(empty);
        if why /= null then
          py_state.slv_err(why.all);
        end if;
        return;
      end if;
      if width > 4096 then
        write(why, string'("slv too long"));
        deallocate(tag);
        deallocate(body_s);
        if hex /= null then
          deallocate(hex);
        end if;
        deallocate(wtxt);
        if why /= null then
          py_state.slv_err(why.all);
        end if;
        return;
      end if;
      bits := (others => '0');
      if hex /= null then
        for n in 0 to hex'length - 1 loop
          nib := f_hex_val(hex.all(hex'right - n));
          for b in 0 to 3 loop
            bit_i := n * 4 + b;
            if bit_i < width and (nib / (2 ** b)) mod 2 = 1 then
              bits(bit_i) := '1';
            end if;
          end loop;
        end loop;
      end if;
      deallocate(tag);
      deallocate(body_s);
      if hex /= null then
        deallocate(hex);
      end if;
      deallocate(wtxt);
      py_state.slv_ok(bits(width - 1 downto 0));
      if why /= null then
        py_state.slv_err(why.all);
      end if;
      return;
    end if;
    write(why, string'("type mismatch, got "));
    write(why, tag.all);
    write(why, string'(":"));
    deallocate(tag);
    if body_s /= null then
      deallocate(body_s);
    end if;
    if why /= null then
      py_state.slv_err(why.all);
    end if;
    return;
  end procedure p_slv_of;

  function f_count_commas(s : string) return integer is
    variable n : integer;
  begin
    if s'length = 0 then
      return 0;
    end if;
    n := 1;
    for i in 0 to s'length - 1 loop
      if s(s'left + i) = ',' then
        n := n + 1;
      end if;
    end loop;
    return n;
  end function f_count_commas;

  impure function py_raw(op : string; args : string := "") return string is
  begin
    return f_exchange(op, args, false);
  end function py_raw;

  impure function py_int(op : string; args : string := "") return integer is
    variable tok : line;
    variable tag : line;
    variable body_s : line;
    variable trimmed : line;
    variable v : integer;
  begin
    write(tok, f_exchange(op, args, false));
    if not py_state.ok then
      if tok /= null then
        deallocate(tok);
      end if;
      return 0;
    end if;
    if tok = null then
      p_fail(op, "malformed reply", false);
      return 0;
    end if;
    write(tag, f_tag(tok.all));
    write(body_s, f_body(tok.all));
    deallocate(tok);
    if tag = null or not f_eq(tag.all, "i") then
      if tag = null then
        p_fail(op, "type mismatch, got ", false);
      else
        p_fail(op, "type mismatch, got " & tag.all & ":", false);
        deallocate(tag);
      end if;
      if body_s /= null then
        deallocate(body_s);
      end if;
      return 0;
    end if;
    deallocate(tag);
    if body_s = null or not f_int_ok(body_s.all) then
      p_fail(op, "bad integer", false);
      if body_s /= null then
        deallocate(body_s);
      end if;
      return 0;
    end if;
    write(trimmed, body_s.all);
    deallocate(body_s);
    v := integer'value(trimmed.all);
    deallocate(trimmed);
    trimmed := null;
    return v;
  end function py_int;

  -- real'value is not portable at the extremes. Stock NVC drops a leading
  -- zero in the exponent ("e-01" becomes 1) and both NVC builds raise on a
  -- long mantissa with a three-digit exponent ("1.000...e-300" overflows the
  -- converter). Rewrite a modest exponent with the zero stripped and call
  -- real'value. Scale a large exponent from the mantissa by tens.
  function f_to_real(s : string) return real is
    variable epos : integer;
    variable mant : line;
    variable lit : line;
    variable expv : integer;
    variable exp_neg : boolean;
    variable i : integer;
    variable saw : boolean;
    variable base : real;
    variable c : character;
  begin
    epos := -1;
    for n in 0 to s'length - 1 loop
      c := s(s'left + n);
      if c = 'e' or c = 'E' then
        epos := n;
        exit;
      end if;
    end loop;
    if epos < 0 then
      return real'value(s);
    end if;
    for n in 0 to epos - 1 loop
      write(mant, s(s'left + n));
    end loop;
    i := epos + 1;
    exp_neg := false;
    if i < s'length and (s(s'left + i) = '+' or s(s'left + i) = '-') then
      exp_neg := s(s'left + i) = '-';
      i := i + 1;
    end if;
    expv := 0;
    saw := false;
    while i < s'length loop
      c := s(s'left + i);
      if not saw and c = '0' then
        i := i + 1;
      else
        saw := true;
        expv := expv * 10 + (character'pos(c) - character'pos('0'));
        i := i + 1;
      end if;
    end loop;
    if mant = null then
      return 0.0;
    end if;
    if expv <= 200 then
      write(lit, mant.all);
      write(lit, string'("e"));
      if exp_neg then
        write(lit, string'("-"));
      else
        write(lit, string'("+"));
      end if;
      write(lit, f_img(expv));
      base := real'value(lit.all);
      deallocate(mant);
      deallocate(lit);
      return base;
    end if;
    base := real'value(mant.all);
    deallocate(mant);
    if exp_neg then
      for nrep in 1 to expv loop
        base := base / 10.0;
      end loop;
    else
      for nrep in 1 to expv loop
        -- Stop before a multiply that would raise an out-of-range error.
        if base > 1.0e307 then
          exit;
        end if;
        base := base * 10.0;
      end loop;
    end if;
    return base;
  end function f_to_real;

  impure function py_real(op : string; args : string := "") return real is
    variable tok : line;
    variable tag : line;
    variable body_s : line;
    variable iv : integer;
    variable rv : real;
  begin
    write(tok, f_exchange(op, args, false));
    if not py_state.ok then
      if tok /= null then
        deallocate(tok);
      end if;
      return 0.0;
    end if;
    if tok = null then
      p_fail(op, "malformed reply", false);
      return 0.0;
    end if;
    write(tag, f_tag(tok.all));
    write(body_s, f_body(tok.all));
    deallocate(tok);
    if tag /= null and f_eq(tag.all, "i") then
      deallocate(tag);
      if body_s = null or not f_int_ok(body_s.all) then
        p_fail(op, "bad integer", false);
        if body_s /= null then
          deallocate(body_s);
        end if;
        return 0.0;
      end if;
      iv := integer'value(body_s.all);
      deallocate(body_s);
      return real(iv);
    elsif tag /= null and f_eq(tag.all, "r") then
      deallocate(tag);
      if body_s = null or not f_real_ok(body_s.all) then
        p_fail(op, "bad real", false);
        if body_s /= null then
          deallocate(body_s);
        end if;
        return 0.0;
      end if;
      rv := f_to_real(body_s.all);
      deallocate(body_s);
      body_s := null;
      return rv;
    end if;
    if tag = null then
      p_fail(op, "type mismatch, got ", false);
    else
      p_fail(op, "type mismatch, got " & tag.all & ":", false);
      deallocate(tag);
    end if;
    if body_s /= null then
      deallocate(body_s);
    end if;
    return 0.0;
  end function py_real;

  -- a inclusive, b exclusive, both offsets from s'left. Same accept set as f_int_ok.
  procedure p_span_int(s : string; a : integer; b : integer; ok : out boolean; val : out integer) is
    variable i : integer;
    variable neg : boolean;
    variable digits : integer;
    variable c : character;
    variable digs : string(1 to 10);
    variable acc : integer;
  begin
    ok := false;
    val := 0;
    if b <= a then
      return;
    end if;
    i := a;
    neg := false;
    if s(s'left + i) = '+' or s(s'left + i) = '-' then
      neg := s(s'left + i) = '-';
      i := i + 1;
    end if;
    if i >= b then
      return;
    end if;
    digits := 0;
    while i < b loop
      c := s(s'left + i);
      if c < '0' or c > '9' then
        return;
      end if;
      digits := digits + 1;
      if digits > 10 then
        return;
      end if;
      digs(digits) := c;
      i := i + 1;
    end loop;
    if digits = 0 then
      return;
    end if;
    if digits = 10 and digs > "2147483647" then
      return;
    end if;
    acc := 0;
    for k in 1 to digits loop
      acc := acc * 10 + (character'pos(digs(k)) - character'pos('0'));
    end loop;
    if neg then
      val := -acc;
    else
      val := acc;
    end if;
    ok := true;
  end procedure p_span_int;

  impure function f_parse_ints(op : string; tok : string) return integer_vector is
    variable tag : line;
    constant bdy : string := f_body(tok);
    variable n : integer;
    variable p : t_iv_acc;
    variable a : integer;
    variable b : integer;
    variable iok : boolean;
    variable iv : integer;
    impure function take_n (n : positive) return integer_vector is
      variable y : integer_vector(0 to n - 1);
    begin
      y := p.all;
      deallocate(p);
      p := null;
      return y;
    end function take_n;

    impure function take return integer_vector is
    begin
      if p = null then
        return f_empty_iv;
      end if;
      if p'length = 0 then
        deallocate(p);
        p := null;
        return f_empty_iv;
      end if;
      return take_n(p'length);
    end function take;

  begin
    write(tag, f_tag(tok));
    if tag = null or not f_eq(tag.all, "iv") then
      if tag = null then
        p_fail(op, "type mismatch, got ", false);
      else
        p_fail(op, "type mismatch, got " & tag.all & ":", false);
        deallocate(tag);
      end if;
      return f_empty_iv;
    end if;
    deallocate(tag);
    if bdy'length = 0 then
      return f_empty_iv;
    end if;
    n := f_count_commas(bdy);
    p := new integer_vector(0 to n - 1);
    a := 0;
    for k in 0 to n - 1 loop
      b := a;
      while b < bdy'length and bdy(bdy'left + b) /= ',' loop
        b := b + 1;
      end loop;
      p_span_int(bdy, a, b, iok, iv);
      if not iok then
        p_fail(op, "bad integer", false);
        deallocate(p);
        return f_empty_iv;
      end if;
      p(k) := iv;
      a := b + 1;
    end loop;
    return take;
  end function f_parse_ints;

  impure function py_ints(op : string; args : string := "") return integer_vector is
    variable tok : line;
    variable y : integer_vector(0 downto 1);

    impure function parsed return integer_vector is
      constant s : string := tok.all;
    begin
      deallocate(tok);
      tok := null;
      return f_parse_ints(op, s);
    end function parsed;
  begin
    write(tok, f_exchange(op, args, false));
    if not py_state.ok then
      if tok /= null then
        deallocate(tok);
      end if;
      return f_empty_iv;
    end if;
    if tok = null then
      p_fail(op, "malformed reply", false);
      return f_empty_iv;
    end if;
    y := f_empty_iv;
    return parsed;
  end function py_ints;

  impure function f_parse_reals(op : string; tok : string) return real_vector is
    variable tag : line;
    constant bdy : string := f_body(tok);
    variable n : integer;
    variable p : t_rv_acc;
    variable a : integer;
    variable b : integer;
    variable as_int : boolean;
    variable iok : boolean;
    variable iv : integer;
    impure function take_n (n : positive) return real_vector is
      variable y : real_vector(0 to n - 1);
    begin
      y := p.all;
      deallocate(p);
      p := null;
      return y;
    end function take_n;

    impure function take return real_vector is
    begin
      if p = null then
        return f_empty_rv;
      end if;
      if p'length = 0 then
        deallocate(p);
        p := null;
        return f_empty_rv;
      end if;
      return take_n(p'length);
    end function take;

  begin
    write(tag, f_tag(tok));
    as_int := tag /= null and f_eq(tag.all, "iv");
    if tag = null or not (f_eq(tag.all, "rv") or as_int) then
      if tag = null then
        p_fail(op, "type mismatch, got ", false);
      else
        p_fail(op, "type mismatch, got " & tag.all & ":", false);
        deallocate(tag);
      end if;
      return f_empty_rv;
    end if;
    deallocate(tag);
    if bdy'length = 0 then
      return f_empty_rv;
    end if;
    n := f_count_commas(bdy);
    p := new real_vector(0 to n - 1);
    a := 0;
    for k in 0 to n - 1 loop
      b := a;
      while b < bdy'length and bdy(bdy'left + b) /= ',' loop
        b := b + 1;
      end loop;
      if b <= a then
        if as_int then
          p_fail(op, "bad integer", false);
        else
          p_fail(op, "bad real", false);
        end if;
        deallocate(p);
        return f_empty_rv;
      end if;
      if as_int then
        p_span_int(bdy, a, b, iok, iv);
        if not iok then
          p_fail(op, "bad integer", false);
          deallocate(p);
          return f_empty_rv;
        end if;
        p(k) := real(iv);
      else
        if not f_real_ok(bdy(bdy'left + a to bdy'left + b - 1)) then
          p_fail(op, "bad real", false);
          deallocate(p);
          return f_empty_rv;
        end if;
        p(k) := f_to_real(bdy(bdy'left + a to bdy'left + b - 1));
      end if;
      a := b + 1;
    end loop;
    return take;
  end function f_parse_reals;

  function f_xslv(w : natural) return std_logic_vector is
    variable y : std_logic_vector(w - 1 downto 0);
    variable one : std_logic_vector(0 downto 0);
  begin
    if w = 0 then
      one(0) := 'X';
      return one;
    end if;
    y := (others => 'X');
    return y;
  end function f_xslv;

  impure function f_py_slv(op : string; args : string; expw : integer) return std_logic_vector is
    variable tok : line;
    variable neutral_w : natural;
    variable why_s : line;
  begin
    if expw > 0 then
      neutral_w := expw;
    else
      neutral_w := 1;
    end if;
    write(tok, f_exchange(op, args, false));
    if not py_state.ok then
      if tok /= null then
        deallocate(tok);
      end if;
      return f_xslv(neutral_w);
    end if;
    if tok = null then
      p_fail(op, "malformed reply", false);
      return f_xslv(neutral_w);
    end if;
    p_slv_of(tok.all);
    deallocate(tok);
    if py_state.slv_bad then
      write(why_s, py_state.slv_why);
      if why_s = null or why_s'length = 0 then
        p_fail(op, "bad slv", false);
      else
        p_fail(op, why_s.all, false);
      end if;
      if why_s /= null then
        deallocate(why_s);
      end if;
      return f_xslv(neutral_w);
    end if;
    if expw >= 0 and py_state.slv_len /= expw then
      p_fail(op, "width mismatch", false);
      return f_xslv(neutral_w);
    end if;
    return py_state.slv_bits;
  end function f_py_slv;

  impure function py_ints(op : string; expected_len : natural; args : string := "") return integer_vector is
    variable tok : line;
    variable p : t_iv_acc;
    impure function take_n (n : positive) return integer_vector is
      variable y : integer_vector(0 to n - 1);
    begin
      y := p.all;
      deallocate(p);
      p := null;
      return y;
    end function take_n;

    impure function take return integer_vector is
    begin
      if p = null then
        return f_empty_iv;
      end if;
      if p'length = 0 then
        deallocate(p);
        p := null;
        return f_empty_iv;
      end if;
      return take_n(p'length);
    end function take;

  begin
    write(tok, f_exchange(op, args, false));
    if not py_state.ok then
      if tok /= null then
        deallocate(tok);
      end if;
      return f_empty_iv;
    end if;
    if tok = null then
      p_fail(op, "malformed reply", false);
      return f_empty_iv;
    end if;
    p := new integer_vector'(f_parse_ints(op, tok.all));
    deallocate(tok);
    if not py_state.ok then
      deallocate(p);
      return f_empty_iv;
    end if;
    if p.all'length /= expected_len then
      p_fail(op, "length mismatch", false);
      deallocate(p);
      return f_empty_iv;
    end if;
    return take;
  end function py_ints;

  impure function py_reals(op : string; args : string := "") return real_vector is
    variable tok : line;

    impure function parsed return real_vector is
      constant s : string := tok.all;
    begin
      deallocate(tok);
      tok := null;
      return f_parse_reals(op, s);
    end function parsed;
  begin
    write(tok, f_exchange(op, args, false));
    if not py_state.ok then
      if tok /= null then
        deallocate(tok);
      end if;
      return f_empty_rv;
    end if;
    if tok = null then
      p_fail(op, "malformed reply", false);
      return f_empty_rv;
    end if;
    return parsed;
  end function py_reals;

  impure function py_reals(op : string; expected_len : natural; args : string := "") return real_vector is
    variable tok : line;
    variable p : t_rv_acc;
    impure function take_n (n : positive) return real_vector is
      variable y : real_vector(0 to n - 1);
    begin
      y := p.all;
      deallocate(p);
      p := null;
      return y;
    end function take_n;

    impure function take return real_vector is
    begin
      if p = null then
        return f_empty_rv;
      end if;
      if p'length = 0 then
        deallocate(p);
        p := null;
        return f_empty_rv;
      end if;
      return take_n(p'length);
    end function take;

  begin
    write(tok, f_exchange(op, args, false));
    if not py_state.ok then
      if tok /= null then
        deallocate(tok);
      end if;
      return f_empty_rv;
    end if;
    if tok = null then
      p_fail(op, "malformed reply", false);
      return f_empty_rv;
    end if;
    p := new real_vector'(f_parse_reals(op, tok.all));
    deallocate(tok);
    if not py_state.ok then
      deallocate(p);
      return f_empty_rv;
    end if;
    if p.all'length /= expected_len then
      p_fail(op, "length mismatch", false);
      deallocate(p);
      return f_empty_rv;
    end if;
    return take;
  end function py_reals;

  impure function py_slv(op : string; args : string := "") return std_logic_vector is
  begin
    return f_py_slv(op, args, -1);
  end function py_slv;

  impure function py_slv(op : string; width : natural; args : string := "") return std_logic_vector is
  begin
    return f_py_slv(op, args, width);
  end function py_slv;

  impure function py_str(op : string; args : string := "") return string is
    variable tok : line;
    variable tag : line;
    variable body_s : line;
    variable decoded : line;
    impure function take_n (n : positive) return string is
      variable r : string(1 to n);
    begin
      r := decoded.all;
      deallocate(decoded);
      decoded := null;
      return r;
    end function take_n;

    impure function take return string is
    begin
      if decoded = null then
        return f_empty_str;
      end if;
      if decoded'length = 0 then
        deallocate(decoded);
        decoded := null;
        return f_empty_str;
      end if;
      return take_n(decoded'length);
    end function take;

  begin
    write(tok, f_exchange(op, args, false));
    if not py_state.ok then
      if tok /= null then
        deallocate(tok);
      end if;
      return f_empty_str;
    end if;
    if tok = null then
      p_fail(op, "malformed reply", false);
      return f_empty_str;
    end if;
    write(tag, f_tag(tok.all));
    write(body_s, f_body(tok.all));
    deallocate(tok);
    if tag = null or not f_eq(tag.all, "s") then
      if tag = null then
        p_fail(op, "type mismatch, got ", false);
      else
        p_fail(op, "type mismatch, got " & tag.all & ":", false);
        deallocate(tag);
      end if;
      if body_s /= null then
        deallocate(body_s);
      end if;
      return f_empty_str;
    end if;
    deallocate(tag);
    if body_s = null then
      return f_empty_str;
    end if;
    write(decoded, f_decode_str(body_s.all));
    deallocate(body_s);
    if not py_state.str_ok then
      p_fail(op, "bad string escape", false);
      if decoded /= null then
        deallocate(decoded);
      end if;
      return f_empty_str;
    end if;
    if decoded = null then
      return f_empty_str;
    end if;
    if decoded = null or decoded'length = 0 then
      return f_empty_str;
    end if;
    return take;
  end function py_str;

  impure function py_bool(op : string; args : string := "") return boolean is
    variable tok : line;
    variable tag : line;
    variable body_s : line;
  begin
    write(tok, f_exchange(op, args, false));
    if not py_state.ok then
      if tok /= null then
        deallocate(tok);
      end if;
      return false;
    end if;
    if tok = null then
      p_fail(op, "malformed reply", false);
      return false;
    end if;
    write(tag, f_tag(tok.all));
    write(body_s, f_body(tok.all));
    deallocate(tok);
    if tag = null or not f_eq(tag.all, "i") or body_s = null
       or (not f_eq(body_s.all, "0") and not f_eq(body_s.all, "1")) then
      if tag = null then
        p_fail(op, "type mismatch, got ", false);
      elsif not f_eq(tag.all, "i") then
        p_fail(op, "type mismatch, got " & tag.all & ":", false);
      else
        p_fail(op, "type mismatch, got i:", false);
      end if;
      if tag /= null then
        deallocate(tag);
      end if;
      if body_s /= null then
        deallocate(body_s);
      end if;
      return false;
    end if;
    deallocate(tag);
    if f_eq(body_s.all, "1") then
      deallocate(body_s);
      return true;
    end if;
    deallocate(body_s);
    return false;
  end function py_bool;

  procedure py_call(op : string; args : string := "") is
    variable tok : line;
  begin
    write(tok, f_exchange(op, args, false));
    if tok /= null then
      deallocate(tok);
    end if;
  end procedure py_call;

  impure function py_batch_stim(op : string; args : string := "") return string is
  begin
    return py_str(op, args);
  end function py_batch_stim;

  procedure py_batch_check(op : string; args : string := "") is
    variable rep : line;
    variable good : boolean;
  begin
    write(rep, py_str(op, args));
    good := false;
    if rep /= null then
      if rep.all'length = 2 then
        if rep.all(rep.all'left) = 'o' and rep.all(rep.all'left + 1) = 'k' then
          good := true;
        end if;
      end if;
    end if;
    if good then
      check_eq(1, 1, "batch");
    elsif rep = null then
      check_eq(0, 1, "batch check failed");
    elsif rep.all'length = 0 then
      check_eq(0, 1, "batch check failed");
    else
      check_eq(0, 1, rep.all);
    end if;
    if rep /= null then
      deallocate(rep);
    end if;
  end procedure py_batch_check;

  impure function py_last_error return string is
  begin
    return py_state.last_error;
  end function py_last_error;

  impure function py_calls return natural is
  begin
    return py_state.calls;
  end function py_calls;

  impure function py_ok return boolean is
  begin
    return py_state.ok;
  end function py_ok;

  procedure py_init(
    mode       : string := "";
    req        : string := "";
    rsp        : string := "";
    poll_limit : integer := 0
  ) is
    variable c_mode : line;
    variable c_req  : line;
    variable c_rsp  : line;
    variable c_poll : integer := 0;
    variable saw_poll : boolean := false;
    variable use_mode : line;
    variable use_req  : line;
    variable use_rsp  : line;
    variable use_poll : integer;
    variable reply : line;
    variable tag : line;
    variable body_s : line;
    variable slash : integer;
    variable ver : line;
  begin
    if py_state.ready then
      return;
    end if;
    if mode'length = 0 or req'length = 0 or rsp'length = 0 or poll_limit <= 0 then
      p_read_cfg(c_mode, c_req, c_rsp, c_poll, saw_poll);
    end if;
    if mode'length > 0 then
      write(use_mode, mode);
    elsif c_mode /= null and c_mode'length > 0 then
      write(use_mode, c_mode.all);
    else
      write(use_mode, string'("file"));
    end if;
    if req'length > 0 then
      write(use_req, req);
    elsif c_req /= null and c_req'length > 0 then
      write(use_req, c_req.all);
    else
      write(use_req, string'("tbf_py.req"));
    end if;
    if rsp'length > 0 then
      write(use_rsp, rsp);
    elsif c_rsp /= null and c_rsp'length > 0 then
      write(use_rsp, c_rsp.all);
    else
      write(use_rsp, string'("tbf_py.rsp"));
    end if;
    if poll_limit > 0 then
      use_poll := poll_limit;
    elsif saw_poll and c_poll > 0 then
      use_poll := c_poll;
    else
      use_poll := 2000000;
    end if;
    if c_mode /= null then
      deallocate(c_mode);
    end if;
    if c_req /= null then
      deallocate(c_req);
    end if;
    if c_rsp /= null then
      deallocate(c_rsp);
    end if;
    if use_mode = null or not (f_eq(use_mode.all, "fifo") or f_eq(use_mode.all, "file")) then
      tbf_fail("PY INIT: bad mode");
      return;
    end if;
    py_state.configure(use_mode.all, use_req.all, use_rsp.all, use_poll);
    deallocate(use_mode);
    deallocate(use_req);
    deallocate(use_rsp);
    write(reply, f_exchange("HELLO", pa_str("tbf_py/1"), false));
    if not py_state.ok then
      if reply /= null then
        deallocate(reply);
      end if;
      return;
    end if;
    if reply = null then
      p_fail("HELLO", "malformed reply", false);
      return;
    end if;
    write(tag, f_tag(reply.all));
    write(body_s, f_body(reply.all));
    deallocate(reply);
    if tag = null or not f_eq(tag.all, "s") or body_s = null then
      p_fail("HELLO", "bad handshake", false);
      if tag /= null then
        deallocate(tag);
      end if;
      if body_s /= null then
        deallocate(body_s);
      end if;
      return;
    end if;
    deallocate(tag);
    slash := -1;
    for n in 0 to body_s'length - 1 loop
      if body_s.all(body_s'left + n) = '/' then
        slash := n;
      end if;
    end loop;
    if slash < 0 or slash + 1 >= body_s'length then
      p_fail("HELLO", "protocol mismatch", false);
      deallocate(body_s);
      return;
    end if;
    for n in slash + 1 to body_s'length - 1 loop
      write(ver, body_s.all(body_s'left + n));
    end loop;
    deallocate(body_s);
    if ver = null or not f_eq(ver.all, "1") then
      p_fail("HELLO", "protocol mismatch", false);
      if ver /= null then
        deallocate(ver);
      end if;
      return;
    end if;
    deallocate(ver);
    py_state.set_ready(true);
  end procedure py_init;

  procedure py_close is
    variable tok : line;
  begin
    if not py_state.ready then
      return;
    end if;
    write(tok, f_exchange("BYE", "", true));
    if tok /= null then
      deallocate(tok);
    end if;
    py_state.set_ready(false);
  end procedure py_close;

end package body tbf_py_pkg;
