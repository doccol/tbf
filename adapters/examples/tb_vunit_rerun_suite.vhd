--------------------------------------------------------------------------------
-- tb_vunit_rerun_suite.vhd
-- VUnit twin of examples/tb_tbf_rerun_suite.vhd: case_01 .. case_64 and token.
-- Each name is a string literal so VUnit's scanner lists it. The token test
-- reads c_RERUN_TOKEN, the same edit point the tbf rerun bench uses.
-- This is real VUnit (vunit_lib.vunit_context, test_suite, run, check,
-- check_equal). It does not use the tbf vunit_compat shim or tbf.tbf_pkg.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_rerun_suite is
  generic (runner_cfg : string := "");
end entity tb_vunit_rerun_suite;

architecture sim of tb_vunit_rerun_suite is

  -- EDIT POINT for rerun benchmarks
  constant c_RERUN_TOKEN : integer := 1;

begin

  main : process
  begin
    test_runner_setup(runner, runner_cfg);
    while test_suite loop
      if run("case_01") then
        check(true, "case_01");
        check_equal(1, 1, "case_01");
      elsif run("case_02") then
        check(true, "case_02");
        check_equal(2, 2, "case_02");
      elsif run("case_03") then
        check(true, "case_03");
        check_equal(3, 3, "case_03");
      elsif run("case_04") then
        check(true, "case_04");
        check_equal(4, 4, "case_04");
      elsif run("case_05") then
        check(true, "case_05");
        check_equal(5, 5, "case_05");
      elsif run("case_06") then
        check(true, "case_06");
        check_equal(6, 6, "case_06");
      elsif run("case_07") then
        check(true, "case_07");
        check_equal(7, 7, "case_07");
      elsif run("case_08") then
        check(true, "case_08");
        check_equal(8, 8, "case_08");
      elsif run("case_09") then
        check(true, "case_09");
        check_equal(9, 9, "case_09");
      elsif run("case_10") then
        check(true, "case_10");
        check_equal(10, 10, "case_10");
      elsif run("case_11") then
        check(true, "case_11");
        check_equal(11, 11, "case_11");
      elsif run("case_12") then
        check(true, "case_12");
        check_equal(12, 12, "case_12");
      elsif run("case_13") then
        check(true, "case_13");
        check_equal(13, 13, "case_13");
      elsif run("case_14") then
        check(true, "case_14");
        check_equal(14, 14, "case_14");
      elsif run("case_15") then
        check(true, "case_15");
        check_equal(15, 15, "case_15");
      elsif run("case_16") then
        check(true, "case_16");
        check_equal(16, 16, "case_16");
      elsif run("case_17") then
        check(true, "case_17");
        check_equal(17, 17, "case_17");
      elsif run("case_18") then
        check(true, "case_18");
        check_equal(18, 18, "case_18");
      elsif run("case_19") then
        check(true, "case_19");
        check_equal(19, 19, "case_19");
      elsif run("case_20") then
        check(true, "case_20");
        check_equal(20, 20, "case_20");
      elsif run("case_21") then
        check(true, "case_21");
        check_equal(21, 21, "case_21");
      elsif run("case_22") then
        check(true, "case_22");
        check_equal(22, 22, "case_22");
      elsif run("case_23") then
        check(true, "case_23");
        check_equal(23, 23, "case_23");
      elsif run("case_24") then
        check(true, "case_24");
        check_equal(24, 24, "case_24");
      elsif run("case_25") then
        check(true, "case_25");
        check_equal(25, 25, "case_25");
      elsif run("case_26") then
        check(true, "case_26");
        check_equal(26, 26, "case_26");
      elsif run("case_27") then
        check(true, "case_27");
        check_equal(27, 27, "case_27");
      elsif run("case_28") then
        check(true, "case_28");
        check_equal(28, 28, "case_28");
      elsif run("case_29") then
        check(true, "case_29");
        check_equal(29, 29, "case_29");
      elsif run("case_30") then
        check(true, "case_30");
        check_equal(30, 30, "case_30");
      elsif run("case_31") then
        check(true, "case_31");
        check_equal(31, 31, "case_31");
      elsif run("case_32") then
        check(true, "case_32");
        check_equal(32, 32, "case_32");
      elsif run("case_33") then
        check(true, "case_33");
        check_equal(33, 33, "case_33");
      elsif run("case_34") then
        check(true, "case_34");
        check_equal(34, 34, "case_34");
      elsif run("case_35") then
        check(true, "case_35");
        check_equal(35, 35, "case_35");
      elsif run("case_36") then
        check(true, "case_36");
        check_equal(36, 36, "case_36");
      elsif run("case_37") then
        check(true, "case_37");
        check_equal(37, 37, "case_37");
      elsif run("case_38") then
        check(true, "case_38");
        check_equal(38, 38, "case_38");
      elsif run("case_39") then
        check(true, "case_39");
        check_equal(39, 39, "case_39");
      elsif run("case_40") then
        check(true, "case_40");
        check_equal(40, 40, "case_40");
      elsif run("case_41") then
        check(true, "case_41");
        check_equal(41, 41, "case_41");
      elsif run("case_42") then
        check(true, "case_42");
        check_equal(42, 42, "case_42");
      elsif run("case_43") then
        check(true, "case_43");
        check_equal(43, 43, "case_43");
      elsif run("case_44") then
        check(true, "case_44");
        check_equal(44, 44, "case_44");
      elsif run("case_45") then
        check(true, "case_45");
        check_equal(45, 45, "case_45");
      elsif run("case_46") then
        check(true, "case_46");
        check_equal(46, 46, "case_46");
      elsif run("case_47") then
        check(true, "case_47");
        check_equal(47, 47, "case_47");
      elsif run("case_48") then
        check(true, "case_48");
        check_equal(48, 48, "case_48");
      elsif run("case_49") then
        check(true, "case_49");
        check_equal(49, 49, "case_49");
      elsif run("case_50") then
        check(true, "case_50");
        check_equal(50, 50, "case_50");
      elsif run("case_51") then
        check(true, "case_51");
        check_equal(51, 51, "case_51");
      elsif run("case_52") then
        check(true, "case_52");
        check_equal(52, 52, "case_52");
      elsif run("case_53") then
        check(true, "case_53");
        check_equal(53, 53, "case_53");
      elsif run("case_54") then
        check(true, "case_54");
        check_equal(54, 54, "case_54");
      elsif run("case_55") then
        check(true, "case_55");
        check_equal(55, 55, "case_55");
      elsif run("case_56") then
        check(true, "case_56");
        check_equal(56, 56, "case_56");
      elsif run("case_57") then
        check(true, "case_57");
        check_equal(57, 57, "case_57");
      elsif run("case_58") then
        check(true, "case_58");
        check_equal(58, 58, "case_58");
      elsif run("case_59") then
        check(true, "case_59");
        check_equal(59, 59, "case_59");
      elsif run("case_60") then
        check(true, "case_60");
        check_equal(60, 60, "case_60");
      elsif run("case_61") then
        check(true, "case_61");
        check_equal(61, 61, "case_61");
      elsif run("case_62") then
        check(true, "case_62");
        check_equal(62, 62, "case_62");
      elsif run("case_63") then
        check(true, "case_63");
        check_equal(63, 63, "case_63");
      elsif run("case_64") then
        check(true, "case_64");
        check_equal(64, 64, "case_64");
      elsif run("token") then
        check(true, "token");
        check_equal(c_RERUN_TOKEN, c_RERUN_TOKEN, "token");
      end if;
    end loop;
    test_runner_cleanup(runner);
    wait;
  end process main;

end architecture sim;
