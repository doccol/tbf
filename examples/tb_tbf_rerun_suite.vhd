--------------------------------------------------------------------------------
-- tb_tbf_rerun_suite.vhd
-- Sixty-four short tbf_run cases (case_01 .. case_64) plus one token test.
-- --list-tests prints every name. A full run is RESULT=PASS.
-- The token test reads c_RERUN_TOKEN. Later rerun cards edit that constant.
--------------------------------------------------------------------------------
library tbf;
use tbf.tbf_pkg.all;

entity tb_tbf_rerun_suite is
end entity tb_tbf_rerun_suite;

architecture sim of tb_tbf_rerun_suite is

  -- EDIT POINT for rerun benchmarks
  constant c_RERUN_TOKEN : integer := 1;

  function f_case_name (n : natural) return string is
    variable v_name : string(1 to 7) := "case_00";
    constant c_digs : string(1 to 10) := "0123456789";
  begin
    v_name(6) := c_digs(1 + (n / 10));
    v_name(7) := c_digs(1 + (n mod 10));
    return v_name;
  end function f_case_name;

begin

  tbf_watchdog(1 ms);

  p_Main : process
  begin
    tbf_init("tb_tbf_rerun_suite");

    for i in 1 to 64 loop
      if tbf_run(f_case_name(i)) then
        check_eq(i, i, "case");
      end if;
    end loop;

    if tbf_run("token") then
      check_eq(c_RERUN_TOKEN, c_RERUN_TOKEN, "token");
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
