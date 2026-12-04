--------------------------------------------------------------------------------
-- tb_vunit_compat_min.vhd
-- Two named tests on the vunit_lib shim. while test_suite walks each
-- run("name") into tbf_run / tbf_test, so tbf run <tb>::<name> runs one
-- branch and --list-tests lists both. "pass" calls check and check_equal
-- (integer and std_logic_vector), which forward to tbf check_true / check_eq.
-- "fail" is a deliberate check_equal mismatch: a TBF FAIL line, then a
-- non-zero finish. tbf_summary.json records failures >= 1.
-- runner_cfg defaults to "" so tbf run can elaborate without Python vunit.
-- runner is the package signal from vunit_lib.run_pkg, via vunit_context.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library vunit_lib;
context vunit_lib.vunit_context;

library tbf;
use tbf.tbf_pkg.all;

entity tb_vunit_compat_min is
  generic (runner_cfg : string := "");
end entity tb_vunit_compat_min;

architecture sim of tb_vunit_compat_min is
begin
  main : process
    constant c_byte : std_logic_vector(7 downto 0) := x"A5";
  begin
    test_runner_setup(runner, runner_cfg);
    while test_suite loop
      if run("pass") then
        tbf_info("vunit_compat pass branch");
        check(true, "pass check");
        check_equal(1, 1, "pass int");
        check_equal(c_byte, std_logic_vector'(x"A5"), "pass slv");
      elsif run("fail") then
        tbf_info("vunit_compat fail branch");
        check_equal(0, 1, "fail branch");
      end if;
    end loop;
    test_runner_cleanup(runner);
    wait;
  end process main;
end architecture sim;
