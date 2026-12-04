--------------------------------------------------------------------------------
-- tb_tbf_py_basic.vhd
-- Echo checks against a Python co-sim server: scalars, empty/1/4096 vectors,
-- bit and hex strings, percent-escaped text, bool, and a void call.
-- Paths come from tbf_py.cfg unless the generics are non-empty.
-- A stop_on_fail=false ERR check cannot live here: tbf_finish exits non-zero
-- once any failure is recorded, and the count cannot be cleared. That check
-- is tb_tbf_py_err generic g_CASE=4.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_py_pkg.all;

entity tb_tbf_py_basic is
  generic (
    g_PY_MODE       : string := "";
    g_PY_REQ        : string := "";
    g_PY_RSP        : string := "";
    g_PY_POLL_LIMIT : integer := 0
  );
end entity tb_tbf_py_basic;

architecture RTL of tb_tbf_py_basic is
begin

  p_Main : process
    constant c_Sum : integer_vector(0 to 3) := (1, 2, 3, -4);
    variable calls0 : natural;
    variable r : real;
    variable none_i : integer_vector(0 downto 1);
    variable one_i : integer_vector(0 to 0);
    variable iv1 : integer_vector(0 to 0);
    variable big : integer_vector(0 to 4095);
    variable got_i : integer_vector(0 to 4095);
    variable none_r : real_vector(0 downto 1);
    variable one_r : real_vector(0 to 0);
    variable bigr : real_vector(0 to 4095);
    variable got_r : real_vector(0 to 4095);
    variable sl : std_logic_vector(7 downto 0);
    variable slg : std_logic_vector(7 downto 0);
    variable hx : std_logic_vector(7 downto 0);
    variable s : string(1 to 7);
    variable raw : line;
    variable mism : integer;
    variable empty_i : integer_vector(0 downto 1);
    variable empty_r : real_vector(0 downto 1);
  begin
    tbf_init("tb_tbf_py_basic");
    py_init(g_PY_MODE, g_PY_REQ, g_PY_RSP, g_PY_POLL_LIMIT);
    calls0 := py_calls;
    py_init(g_PY_MODE, g_PY_REQ, g_PY_RSP, g_PY_POLL_LIMIT);
    check_eq(integer(py_calls), integer(calls0), "py_init idempotent");

    tbf_test("scalars");
    check_eq(py_int("ECHO_INT", pa_int(0)), 0, "int 0");
    check_eq(py_int("ECHO_INT", pa_int(-42)), -42, "int -42");
    check_eq(py_int("ECHO_INT", pa_int(2147483647)), 2147483647, "int max");
    check_eq(py_int("ADD", pa_int(20) & pa_int(-5)), 15, "add");
    check_eq(py_int("SUM_INTS", pa_ints(c_Sum)), 2, "sum");
    check_eq(py_int("SLEEP", pa_int(0)), 0, "sleep 0");
    check_true(py_bool("ECHO_INT", pa_int(1)), "bool 1");
    check_false(py_bool("ECHO_INT", pa_int(0)), "bool 0");
    py_call("ECHO_INT", pa_int(4));
    check_true(py_ok, "void call ok");
    write(raw, py_raw("ECHO_INT", pa_int(7)));
    check_true(raw /= null and raw.all(raw'left to raw'right) = "i:7", "py_raw");
    if raw /= null then
      deallocate(raw);
    end if;

    tbf_test("reals");
    r := py_real("ECHO_REAL", pa_real(0.0));
    check_near(r, 0.0, 0.0, "real 0");
    r := py_real("ECHO_REAL", pa_real(-0.0));
    check_near(r, 0.0, 0.0, "real -0");
    r := py_real("ECHO_REAL", pa_real(1.0));
    check_near(r, 1.0, 0.0, "real 1");
    r := py_real("ECHO_REAL", pa_real(0.1));
    check_near(r, 0.1, 0.0, "real 0.1");
    r := py_real("ECHO_REAL", pa_real(1.0 / 3.0));
    check_near(r, 1.0 / 3.0, 0.0, "real third");
    r := py_real("ECHO_REAL", pa_real(123456.789));
    -- real'value is a couple of ulps off this decimal on GHDL.
    check_near(r, 123456.789, 1.0e-6, "real 123456.789");
    -- Extreme magnitudes: the token is a 17-digit Python float() round trip.
    -- real'value on GHDL is a few ulps off at 1e-300, so the check allows that.
    r := py_real("ECHO_REAL", pa_real(1.0e-300));
    check_near(r, 1.0e-300, 1.0e-290, "real 1e-300");
    -- 1.8e308 and 4.9e-324 are not checked here. NVC's real'value raises on a
    -- long mantissa at those exponents, and scaling the maximum real by ten
    -- overflows the same tools. See jobA-NOTES.md.

    tbf_test("vectors");
    none_i := py_ints("ECHO_INTS", pa_ints(empty_i));
    check_eq(none_i'length, 0, "empty ints");
    iv1(0) := -7;
    one_i := py_ints("ECHO_INTS", 1, pa_ints(iv1));
    check_eq(one_i'length, 1, "one int len");
    check_eq(one_i(0), -7, "one int");
    for i in 0 to 4095 loop
      big(i) := i - 100;
    end loop;
    got_i := py_ints("ECHO_INTS", 4096, pa_ints(big));
    check_eq(got_i'length, 4096, "4096 ints");
    mism := 0;
    for i in 0 to 4095 loop
      if got_i(i) /= big(i) then
        mism := mism + 1;
      end if;
    end loop;
    check_eq(mism, 0, "4096 ints values");

    none_r := py_reals("ECHO_REALS", pa_reals(empty_r));
    check_eq(none_r'length, 0, "empty reals");
    one_r(0) := 0.5;
    one_r := py_reals("ECHO_REALS", 1, pa_reals(one_r));
    check_near(one_r(0), 0.5, 0.0, "one real");
    for i in 0 to 4095 loop
      bigr(i) := 1.0;
    end loop;
    got_r := py_reals("ECHO_REALS", 4096, pa_reals(bigr));
    check_eq(got_r'length, 4096, "4096 reals");
    mism := 0;
    for i in 0 to 4095 loop
      if got_r(i) /= 1.0 then
        mism := mism + 1;
      end if;
    end loop;
    check_eq(mism, 0, "4096 reals values");

    tbf_test("slv_str");
    sl := "1010X010";
    slg := py_slv("ECHO_SLV", pa_slv(sl));
    check_eq(slg, sl, "bit string with X");
    hx := py_slv("ECHO_HEX", 8, pa_hex(x"A5"));
    check_eq(hx, x"A5", "hex A5");
    s := "a b%c""d";
    check_eq(py_str("ECHO_STR", pa_str(s)), s, "string escapes");
    check_eq(py_str("ECHO_STR", pa_str("")), "", "empty string");

    py_close;
    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
