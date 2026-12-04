--------------------------------------------------------------------------------
-- tbf_vunit_pkg.vhd
-- Optional bridge so a VUnit test_runner bench can call tbf checks and still
-- report the verdict through VUnit. Not part of the tbf core.
-- tbf_vunit_init calls tbf_init with stop_on_fail false: VUnit owns the exit.
-- tbf_vunit_test copies the running VUnit test-case name into tbf_test.
-- tbf_vunit_finish calls VUnit check so a tbf failure fails the VUnit test.
-- Call it before test_runner_cleanup. Do not call tbf_finish here: that ends
-- the simulation before VUnit records the result.
--------------------------------------------------------------------------------
library vunit_lib;
context vunit_lib.vunit_context;

use work.tbf_pkg.all;

package tbf_vunit_pkg is
  procedure tbf_vunit_init (suite : string; seed : integer := 1);
  procedure tbf_vunit_test;
  procedure tbf_vunit_finish;
end package tbf_vunit_pkg;

package body tbf_vunit_pkg is

  procedure tbf_vunit_init (suite : string; seed : integer := 1) is
  begin
    tbf_init(suite, stop_on_fail => false, seed => seed, allow_no_checks => true);
  end procedure tbf_vunit_init;

  procedure tbf_vunit_test is
  begin
    if running_test_case'length > 0 then
      tbf_test(running_test_case);
    elsif active_test_case'length > 0 then
      tbf_test(active_test_case);
    end if;
  end procedure tbf_vunit_test;

  procedure tbf_vunit_finish is
  begin
    tbf_write_summary;
    check(tbf_failures = 0, "tbf failures");
  end procedure tbf_vunit_finish;

end package body tbf_vunit_pkg;
