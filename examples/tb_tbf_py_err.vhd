--------------------------------------------------------------------------------
-- tb_tbf_py_err.vhd
-- g_CASE 1: Python FAIL_ME. Run stops. Output contains "PY FAIL_ME".
-- g_CASE 2: SLEEP 30 s, longer than the server call timeout. Output contains
--           "PY SLEEP" and "call timeout".
-- g_CASE 3: py_int on an s: reply. Output contains "PY ECHO_STR".
-- g_CASE 4: stop_on_fail false. FAIL_ME records exactly one failure, py_int
--           returns 0, and py_last_error names FAIL_ME. tbf_finish then exits
--           non-zero because the failure count cannot be cleared.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use std.textio.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_py_pkg.all;

entity tb_tbf_py_err is
  generic (
    g_CASE          : integer := 1;
    g_PY_MODE       : string := "";
    g_PY_REQ        : string := "";
    g_PY_RSP        : string := "";
    g_PY_POLL_LIMIT : integer := 0
  );
end entity tb_tbf_py_err;

architecture RTL of tb_tbf_py_err is

  function f_has(s, sub : string) return boolean is
  begin
    if sub'length = 0 or s'length < sub'length then
      return false;
    end if;
    for i in 0 to s'length - sub'length loop
      if s(s'left + i to s'left + i + sub'length - 1) = sub then
        return true;
      end if;
    end loop;
    return false;
  end function f_has;

begin

  p_Main : process
    variable before : natural;
    variable n : integer;
    variable err : line;
  begin
    if g_CASE = 4 then
      tbf_init("tb_tbf_py_err", false);
    else
      tbf_init("tb_tbf_py_err");
    end if;
    py_init(g_PY_MODE, g_PY_REQ, g_PY_RSP, g_PY_POLL_LIMIT);
    tbf_test("err");
    if g_CASE = 1 then
      n := py_int("FAIL_ME");
    elsif g_CASE = 2 then
      n := py_int("SLEEP", pa_int(30));
    elsif g_CASE = 3 then
      n := py_int("ECHO_STR", pa_str("hi"));
    else
      before := tbf_failures;
      n := py_int("FAIL_ME");
      check_eq(n, 0, "neutral int");
      check_eq(integer(tbf_failures), integer(before) + 1, "one failure");
      check_false(py_ok, "py_ok clear");
      write(err, py_last_error);
      check_true(err /= null and f_has(err.all, "PY FAIL_ME"), "last_error");
      if err /= null then
        deallocate(err);
      end if;
      py_close;
      tbf_finish;
    end if;
    -- Cases 1..3 stop inside tbf_fail. Reaching here means the call did not.
    tbf_fail("PY expected a failing call");
    wait;
  end process p_Main;

end architecture RTL;
