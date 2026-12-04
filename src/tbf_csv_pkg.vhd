--------------------------------------------------------------------------------
-- tbf_csv_pkg.vhd
-- Pure VHDL-2008 CSV reader for integer tables (library tbf).
-- Skips blank lines and '#' comment lines, optional header row (skip_header).
-- Provides row counting and row-by-row or full-table integer extraction.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use std.textio.all;

use work.tbf_pkg.all;

package tbf_csv_pkg is

  type t_tbf_int_mat is array (natural range <>, natural range <>) of integer;

  -- Parse a single CSV line of comma-separated integers into `vals`.
  -- Sets `n_cols` to the number of integers parsed.
  procedure tbf_csv_parse_ints (
    constant s      : in  string;
    variable vals   : out integer_vector;
    variable n_cols : out natural
  );

  -- Count non-empty, non-comment data rows in a CSV file.
  impure function tbf_csv_count_rows (
    constant path        : in string;
    constant skip_header : in boolean := false
  ) return natural;

  -- Load up to `mat'length(1)` rows x `mat'length(2)` cols of integers.
  -- Sets `n_rows` to the number of rows read.
  procedure tbf_csv_load_ints (
    constant path        : in  string;
    variable mat         : out t_tbf_int_mat;
    variable n_rows      : out natural;
    constant skip_header : in  boolean := false
  );

end package tbf_csv_pkg;

package body tbf_csv_pkg is

  function p_is_space(c : character) return boolean is
  begin
    return c = ' ' or c = HT or c = CR;
  end function p_is_space;

  function p_is_data_line(s : string) return boolean is
  begin
    for i in s'range loop
      if not p_is_space(s(i)) then
        return s(i) /= '#';
      end if;
    end loop;
    return false;
  end function p_is_data_line;

  procedure tbf_csv_parse_ints (
    constant s      : in  string;
    variable vals   : out integer_vector;
    variable n_cols : out natural
  ) is
    variable v_idx   : natural := vals'left;
    variable v_cnt   : natural := 0;
    variable v_pos   : integer := s'left;
    variable v_start : integer;
    variable v_end   : integer;
    variable v_sign  : integer;
    variable v_acc   : integer;
    variable v_dig   : boolean;
  begin
    n_cols := 0;
    while v_pos <= s'right loop
      -- Skip leading spaces
      while v_pos <= s'right and p_is_space(s(v_pos)) loop
        v_pos := v_pos + 1;
      end loop;
      exit when v_pos > s'right;

      v_start := v_pos;
      while v_pos <= s'right and s(v_pos) /= ',' loop
        v_pos := v_pos + 1;
      end loop;
      v_end := v_pos - 1;
      while v_end >= v_start and p_is_space(s(v_end)) loop
        v_end := v_end - 1;
      end loop;

      if v_end >= v_start and v_cnt < vals'length then
        v_sign := 1;
        v_acc  := 0;
        v_dig  := false;
        if s(v_start) = '-' then
          v_sign  := -1;
          v_start := v_start + 1;
        elsif s(v_start) = '+' then
          v_start := v_start + 1;
        end if;
        for k in v_start to v_end loop
          if s(k) >= '0' and s(k) <= '9' then
            v_acc := v_acc * 10 + (character'pos(s(k)) - character'pos('0'));
            v_dig := true;
          else
            tbf_fail("tbf_csv_pkg: non-integer token in CSV: " & s(v_start to v_end));
            return;
          end if;
        end loop;
        if v_dig then
          vals(v_idx) := v_sign * v_acc;
          v_idx       := v_idx + 1;
          v_cnt       := v_cnt + 1;
        end if;
      end if;

      if v_pos <= s'right and s(v_pos) = ',' then
        v_pos := v_pos + 1;
      end if;
    end loop;
    n_cols := v_cnt;
  end procedure tbf_csv_parse_ints;

  impure function tbf_csv_count_rows (
    constant path        : in string;
    constant skip_header : in boolean := false
  ) return natural is
    file     f      : text;
    variable st     : file_open_status;
    variable l      : line;
    variable v_rows : natural := 0;
    variable v_hdr  : boolean := skip_header;
  begin
    file_open(st, f, path, read_mode);
    if st /= open_ok then
      tbf_fail("tbf_csv_pkg: cannot open " & path);
      return 0;
    end if;
    while not endfile(f) loop
      readline(f, l);
      if l /= null and p_is_data_line(l.all) then
        if v_hdr then
          v_hdr := false;
        else
          v_rows := v_rows + 1;
        end if;
      end if;
    end loop;
    file_close(f);
    return v_rows;
  end function tbf_csv_count_rows;

  procedure tbf_csv_load_ints (
    constant path        : in  string;
    variable mat         : out t_tbf_int_mat;
    variable n_rows      : out natural;
    constant skip_header : in  boolean := false
  ) is
    file     f      : text;
    variable st     : file_open_status;
    variable l      : line;
    variable v_row  : natural := 0;
    variable v_hdr  : boolean := skip_header;
    variable v_cols : natural := 0;
    variable v_buf  : integer_vector(0 to mat'length(2) - 1);
  begin
    n_rows := 0;
    file_open(st, f, path, read_mode);
    if st /= open_ok then
      tbf_fail("tbf_csv_pkg: cannot open " & path);
      return;
    end if;
    while not endfile(f) and v_row < mat'length(1) loop
      readline(f, l);
      if l /= null and p_is_data_line(l.all) then
        if v_hdr then
          v_hdr := false;
        else
          v_buf := (others => 0);
          tbf_csv_parse_ints(l.all, v_buf, v_cols);
          for c in 0 to mat'length(2) - 1 loop
            mat(mat'low(1) + v_row, mat'low(2) + c) := v_buf(c);
          end loop;
          v_row := v_row + 1;
        end if;
      end if;
    end loop;
    file_close(f);
    n_rows := v_row;
  end procedure tbf_csv_load_ints;

end package body tbf_csv_pkg;
