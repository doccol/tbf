--------------------------------------------------------------------------------
-- check_pkg.vhd
-- Thin vunit_lib forwarder. Not a copy of VUnit.
-- check calls tbf check_true (boolean) or check_eq against '1' (std_logic).
-- check_equal calls tbf check_eq. Argument names match the usual VUnit call:
-- check(expr, msg) and check_equal(got, expected, msg).
-- A mismatch is a TBF FAIL line. With stop_on_fail (the tbf default) that
-- ends the run. test_runner_cleanup also calls tbf_finish, so a failure that
-- does not stop early still fails there. Either path writes tbf_summary.json
-- and exits non-zero when failures >= 1.
-- Visible through vunit_context. Analyse into library vunit_lib before the
-- context file.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

package check_pkg is
  procedure check(
    constant expr : in boolean;
    constant msg  : in string := ""
  );
  procedure check(
    constant expr : in std_logic;
    constant msg  : in string := ""
  );

  procedure check_equal(
    constant got      : in integer;
    constant expected : in integer;
    constant msg      : in string := ""
  );
  procedure check_equal(
    constant got      : in std_logic_vector;
    constant expected : in std_logic_vector;
    constant msg      : in string := ""
  );
  procedure check_equal(
    constant got      : in std_logic_vector;
    constant expected : in natural;
    constant msg      : in string := ""
  );
  procedure check_equal(
    constant got      : in unsigned;
    constant expected : in unsigned;
    constant msg      : in string := ""
  );
  procedure check_equal(
    constant got      : in unsigned;
    constant expected : in natural;
    constant msg      : in string := ""
  );
  procedure check_equal(
    constant got      : in signed;
    constant expected : in signed;
    constant msg      : in string := ""
  );
  procedure check_equal(
    constant got      : in signed;
    constant expected : in integer;
    constant msg      : in string := ""
  );
  procedure check_equal(
    constant got      : in std_logic;
    constant expected : in std_logic;
    constant msg      : in string := ""
  );
  procedure check_equal(
    constant got      : in boolean;
    constant expected : in boolean;
    constant msg      : in string := ""
  );
  procedure check_equal(
    constant got      : in string;
    constant expected : in string;
    constant msg      : in string := ""
  );
  procedure check_equal(
    constant got      : in time;
    constant expected : in time;
    constant msg      : in string := ""
  );

  procedure check_relation(
    constant expr        : in boolean;
    constant msg         : in string := "";
    constant context_msg : in string := ""
  );

  procedure check_match(
    constant got      : in std_logic;
    constant expected : in std_logic;
    constant msg      : in string := ""
  );
  procedure check_match(
    constant got      : in std_logic_vector;
    constant expected : in std_logic_vector;
    constant msg      : in string := ""
  );
  procedure check_match(
    constant got      : in unsigned;
    constant expected : in unsigned;
    constant msg      : in string := ""
  );
  procedure check_match(
    constant got      : in signed;
    constant expected : in signed;
    constant msg      : in string := ""
  );

  procedure check_passed(
    constant msg : in string := ""
  );
  procedure check_failed(
    constant msg : in string := ""
  );
  procedure check_implication(
    constant antecedent : in boolean;
    constant consequent : in boolean;
    constant msg        : in string := ""
  );
  procedure check_not_unknown(
    constant expr : in std_logic;
    constant msg  : in string := ""
  );
  procedure check_not_unknown(
    constant expr : in std_logic_vector;
    constant msg  : in string := ""
  );
  procedure check_equal(
    constant got      : in real;
    constant expected : in real;
    constant msg      : in string := "";
    constant max_diff : in real := 0.0
  );
  procedure check_equal(
    constant got      : in character;
    constant expected : in character;
    constant msg      : in string := ""
  );
  procedure check_equal(
    constant got      : in bit;
    constant expected : in bit;
    constant msg      : in string := ""
  );
  procedure check_equal(
    constant got      : in bit_vector;
    constant expected : in bit_vector;
    constant msg      : in string := ""
  );
  procedure check_true(
    constant expr : in boolean;
    constant msg  : in string := ""
  );
  procedure check_false(
    constant expr : in boolean;
    constant msg  : in string := ""
  );
end package check_pkg;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;

package body check_pkg is

  procedure check(
    constant expr : in boolean;
    constant msg  : in string := ""
  ) is
  begin
    check_true(expr, msg);
  end procedure check;

  procedure check(
    constant expr : in std_logic;
    constant msg  : in string := ""
  ) is
  begin
    check_eq(expr, '1', msg);
  end procedure check;

  procedure check_equal(
    constant got      : in integer;
    constant expected : in integer;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(got, expected, msg);
  end procedure check_equal;

  procedure check_equal(
    constant got      : in std_logic_vector;
    constant expected : in std_logic_vector;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(got, expected, msg);
  end procedure check_equal;

  procedure check_equal(
    constant got      : in std_logic_vector;
    constant expected : in natural;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(got, expected, msg);
  end procedure check_equal;

  procedure check_equal(
    constant got      : in unsigned;
    constant expected : in unsigned;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(got, expected, msg);
  end procedure check_equal;

  procedure check_equal(
    constant got      : in unsigned;
    constant expected : in natural;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(got, expected, msg);
  end procedure check_equal;

  procedure check_equal(
    constant got      : in signed;
    constant expected : in signed;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(got, expected, msg);
  end procedure check_equal;

  procedure check_equal(
    constant got      : in signed;
    constant expected : in integer;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(got, expected, msg);
  end procedure check_equal;

  procedure check_equal(
    constant got      : in std_logic;
    constant expected : in std_logic;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(got, expected, msg);
  end procedure check_equal;

  procedure check_equal(
    constant got      : in boolean;
    constant expected : in boolean;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(got, expected, msg);
  end procedure check_equal;

  procedure check_equal(
    constant got      : in string;
    constant expected : in string;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(got, expected, msg);
  end procedure check_equal;

  procedure check_equal(
    constant got      : in time;
    constant expected : in time;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(got, expected, msg);
  end procedure check_equal;

  procedure check_relation(
    constant expr        : in boolean;
    constant msg         : in string := "";
    constant context_msg : in string := ""
  ) is
  begin
    if msg'length > 0 and context_msg'length > 0 then
      check_true(expr, msg & " (" & context_msg & ")");
    elsif msg'length > 0 then
      check_true(expr, msg);
    elsif context_msg'length > 0 then
      check_true(expr, context_msg);
    else
      check_true(expr, "check_relation");
    end if;
  end procedure check_relation;

  function p_match_msg(
    constant got_s : in string;
    constant exp_s : in string;
    constant msg   : in string
  ) return string is
  begin
    if msg'length > 0 then
      return msg & ": got " & got_s & ", expected match " & exp_s;
    else
      return "check_match: got " & got_s & ", expected match " & exp_s;
    end if;
  end function p_match_msg;

  procedure check_match(
    constant got      : in std_logic;
    constant expected : in std_logic;
    constant msg      : in string := ""
  ) is
  begin
    if std_match(got, expected) then
      check_true(true, msg);
    else
      check_true(false, p_match_msg(to_string(got), to_string(expected), msg));
    end if;
  end procedure check_match;

  procedure check_match(
    constant got      : in std_logic_vector;
    constant expected : in std_logic_vector;
    constant msg      : in string := ""
  ) is
  begin
    if got'length = expected'length and std_match(got, expected) then
      check_true(true, msg);
    else
      check_true(false, p_match_msg(to_string(got), to_string(expected), msg));
    end if;
  end procedure check_match;

  procedure check_match(
    constant got      : in unsigned;
    constant expected : in unsigned;
    constant msg      : in string := ""
  ) is
  begin
    if got'length = expected'length and std_match(got, expected) then
      check_true(true, msg);
    else
      check_true(false, p_match_msg(to_string(got), to_string(expected), msg));
    end if;
  end procedure check_match;

  procedure check_match(
    constant got      : in signed;
    constant expected : in signed;
    constant msg      : in string := ""
  ) is
  begin
    if got'length = expected'length and std_match(got, expected) then
      check_true(true, msg);
    else
      check_true(false, p_match_msg(to_string(got), to_string(expected), msg));
    end if;
  end procedure check_match;

  procedure check_passed(
    constant msg : in string := ""
  ) is
  begin
    check_true(true, msg);
  end procedure check_passed;

  procedure check_failed(
    constant msg : in string := ""
  ) is
  begin
    if msg'length > 0 then
      check_true(false, msg);
    else
      check_true(false, "check_failed");
    end if;
  end procedure check_failed;

  procedure check_implication(
    constant antecedent : in boolean;
    constant consequent : in boolean;
    constant msg        : in string := ""
  ) is
  begin
    check_true((not antecedent) or consequent, msg);
  end procedure check_implication;

  procedure check_not_unknown(
    constant expr : in std_logic;
    constant msg  : in string := ""
  ) is
  begin
    if expr = '0' or expr = '1' then
      check_true(true, msg);
    elsif msg'length > 0 then
      check_true(false, msg & ": unknown value " & to_string(expr));
    else
      check_true(false, "check_not_unknown: got " & to_string(expr));
    end if;
  end procedure check_not_unknown;

  procedure check_not_unknown(
    constant expr : in std_logic_vector;
    constant msg  : in string := ""
  ) is
    variable v_ok : boolean := true;
  begin
    for i in expr'range loop
      if expr(i) /= '0' and expr(i) /= '1' then
        v_ok := false;
        exit;
      end if;
    end loop;
    if v_ok then
      check_true(true, msg);
    elsif msg'length > 0 then
      check_true(false, msg & ": unknown bit in " & to_string(expr));
    else
      check_true(false, "check_not_unknown: got " & to_string(expr));
    end if;
  end procedure check_not_unknown;

  procedure check_equal(
    constant got      : in real;
    constant expected : in real;
    constant msg      : in string := "";
    constant max_diff : in real := 0.0
  ) is
  begin
    check_near(got, expected, max_diff, msg);
  end procedure check_equal;

  procedure check_equal(
    constant got      : in character;
    constant expected : in character;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(character'image(got), character'image(expected), msg);
  end procedure check_equal;

  procedure check_equal(
    constant got      : in bit;
    constant expected : in bit;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(to_stdulogic(got), to_stdulogic(expected), msg);
  end procedure check_equal;

  procedure check_equal(
    constant got      : in bit_vector;
    constant expected : in bit_vector;
    constant msg      : in string := ""
  ) is
  begin
    check_eq(to_stdlogicvector(got), to_stdlogicvector(expected), msg);
  end procedure check_equal;

  procedure check_true(
    constant expr : in boolean;
    constant msg  : in string := ""
  ) is
  begin
    tbf.tbf_pkg.check_true(expr, msg);
  end procedure check_true;

  procedure check_false(
    constant expr : in boolean;
    constant msg  : in string := ""
  ) is
  begin
    tbf.tbf_pkg.check_true(not expr, msg);
  end procedure check_false;

end package body check_pkg;
