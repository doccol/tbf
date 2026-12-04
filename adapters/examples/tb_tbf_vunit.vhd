--------------------------------------------------------------------------------
-- tb_tbf_vunit.vhd
-- One passing VUnit test and one that fails a tbf check. The adapter reports
-- that failure through VUnit's check before test_runner_cleanup.
--------------------------------------------------------------------------------
library vunit_lib;
context vunit_lib.vunit_context;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_vunit_pkg.all;

entity tb_tbf_vunit is
  generic (runner_cfg : string);
end entity tb_tbf_vunit;

architecture sim of tb_tbf_vunit is
begin
  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    tbf_vunit_init("tb_tbf_vunit");
    while test_suite loop
      if run("pass") then
        tbf_vunit_test;
        check_eq(1, 1, "one");
      elsif run("fail") then
        tbf_vunit_test;
        check_eq(0, 1, "deliberate");
      end if;
    end loop;
    tbf_vunit_finish;
    test_runner_cleanup(runner);
    wait;
  end process main;
end architecture sim;
