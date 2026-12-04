--------------------------------------------------------------------------------
-- tbf_json_pkg.vhd
-- Pure VHDL-2008 flat JSON object reader (library tbf).
-- Parses simple {"key": value, ...} JSON strings (integer, boolean, string)
-- without external dependencies. Useful for reading test configs or stimulus
-- metadata directly in VHDL.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use std.textio.all;

use work.tbf_pkg.all;

package tbf_json_pkg is

  impure function tbf_json_has_key (
    constant json : in string;
    constant key  : in string
  ) return boolean;

  impure function tbf_json_get_int (
    constant json    : in string;
    constant key     : in string;
    constant dflt : in integer := 0
  ) return integer;

  impure function tbf_json_get_bool (
    constant json    : in string;
    constant key     : in string;
    constant dflt : in boolean := false
  ) return boolean;

  impure function tbf_json_get_str (
    constant json    : in string;
    constant key     : in string;
    constant dflt : in string := ""
  ) return string;

  impure function tbf_json_read_file (
    constant path : in string
  ) return string;

end package tbf_json_pkg;

package body tbf_json_pkg is

  function p_is_ws(c : character) return boolean is
  begin
    return c = ' ' or c = HT or c = LF or c = CR;
  end function p_is_ws;

  -- Returns the index of the first non-whitespace char of the value for `key`,
  -- or 0 if not found.
  function p_find_val(json : string; key : string) return natural is
    constant c_pat : string := '"' & key & '"';
    variable v_pos : integer;
    variable v_ok  : boolean;
  begin
    if json'length < c_pat'length then
      return 0;
    end if;
    for i in json'left to json'right - c_pat'length + 1 loop
      v_ok := true;
      for k in 0 to c_pat'length - 1 loop
        if json(i + k) /= c_pat(c_pat'left + k) then
          v_ok := false;
          exit;
        end if;
      end loop;
      if v_ok then
        v_pos := i + c_pat'length;
        while v_pos <= json'right and p_is_ws(json(v_pos)) loop
          v_pos := v_pos + 1;
        end loop;
        if v_pos <= json'right and json(v_pos) = ':' then
          v_pos := v_pos + 1;
          while v_pos <= json'right and p_is_ws(json(v_pos)) loop
            v_pos := v_pos + 1;
          end loop;
          if v_pos <= json'right then
            return v_pos;
          end if;
        end if;
      end if;
    end loop;
    return 0;
  end function p_find_val;

  impure function tbf_json_has_key (
    constant json : in string;
    constant key  : in string
  ) return boolean is
  begin
    return p_find_val(json, key) /= 0;
  end function tbf_json_has_key;

  impure function tbf_json_get_int (
    constant json    : in string;
    constant key     : in string;
    constant dflt : in integer := 0
  ) return integer is
    constant c_pos  : natural := p_find_val(json, key);
    variable v_i    : integer;
    variable v_sign : integer := 1;
    variable v_acc  : integer := 0;
    variable v_dig  : boolean := false;
  begin
    if c_pos = 0 then
      return dflt;
    end if;
    v_i := c_pos;
    if json(v_i) = '-' then
      v_sign := -1;
      v_i    := v_i + 1;
    elsif json(v_i) = '+' then
      v_i := v_i + 1;
    end if;
    while v_i <= json'right and json(v_i) >= '0' and json(v_i) <= '9' loop
      v_acc := v_acc * 10 + (character'pos(json(v_i)) - character'pos('0'));
      v_dig := true;
      v_i   := v_i + 1;
    end loop;
    if not v_dig then
      return dflt;
    end if;
    return v_sign * v_acc;
  end function tbf_json_get_int;

  impure function tbf_json_get_bool (
    constant json    : in string;
    constant key     : in string;
    constant dflt : in boolean := false
  ) return boolean is
    constant c_pos : natural := p_find_val(json, key);
  begin
    if c_pos = 0 then
      return dflt;
    end if;
    if c_pos + 3 <= json'right and json(c_pos to c_pos + 3) = "true" then
      return true;
    elsif c_pos + 4 <= json'right and json(c_pos to c_pos + 4) = "false" then
      return false;
    end if;
    return dflt;
  end function tbf_json_get_bool;

  impure function tbf_json_get_str (
    constant json    : in string;
    constant key     : in string;
    constant dflt : in string := ""
  ) return string is
    constant c_pos : natural := p_find_val(json, key);
    variable v_end : integer;
  begin
    if c_pos = 0 or json(c_pos) /= '"' then
      return dflt;
    end if;
    v_end := c_pos + 1;
    while v_end <= json'right and json(v_end) /= '"' loop
      v_end := v_end + 1;
    end loop;
    if v_end > json'right then
      return dflt;
    end if;
    if v_end = c_pos + 1 then
      return "";
    end if;
    return json(c_pos + 1 to v_end - 1);
  end function tbf_json_get_str;

  impure function tbf_json_read_file (
    constant path : in string
  ) return string is
    file     f   : text;
    variable st  : file_open_status;
    variable l   : line;
    variable buf : string(1 to 8192) := (others => ' ');
    variable len : natural := 0;
  begin
    file_open(st, f, path, read_mode);
    if st /= open_ok then
      tbf_fail("tbf_json_pkg: cannot open " & path);
      return "";
    end if;
    while not endfile(f) loop
      readline(f, l);
      if l /= null then
        for i in l'range loop
          if len < buf'high then
            len      := len + 1;
            buf(len) := l(i);
          end if;
        end loop;
        if len < buf'high then
          len      := len + 1;
          buf(len) := ' ';
        end if;
      end if;
    end loop;
    file_close(f);
    if len = 0 then
      return "";
    end if;
    return buf(1 to len);
  end function tbf_json_read_file;

end package body tbf_json_pkg;
