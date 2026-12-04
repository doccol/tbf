--------------------------------------------------------------------------------
-- tb_tbf_mon_pipe.vhd
-- tbf_mon_window_pipe (8 in-flight deadline FIFO) and tbf_mon_quiet_window.
-- g_FAIL = 0 passes: eight overlapping request/response pairs all land inside
-- t_max, and a quiet window holds its start value.
-- g_FAIL = 1 is a deliberate late-response fail after the eight succeed.
-- g_FAIL = 2 trips quiet_window when the observed signal changes early.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_mon_pkg.all;

entity tb_tbf_mon_pipe is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_mon_pipe;

architecture sim of tb_tbf_mon_pipe is
  signal clk  : std_logic := '0';
  signal req  : std_logic := '0';
  signal resp : std_logic := '0';
  signal qtrg : std_logic := '0';
  signal qsig : std_logic := '0';
begin

  tbf_clk_gen(clk, 10 ns);
  tbf_watchdog(20 us);

  tbf_mon_window_pipe("pipe8", req, resp, 0 ns, 100 ns, 8);
  tbf_mon_quiet_window("quiet", qtrg, qsig, 50 ns);

  p_Main : process
  begin
    tbf_init("tb_tbf_mon_pipe", true, "tbf_summary.json");
    tbf_test("pipe_and_quiet");

    -- 8 in-flight: triggers 100,110,..170 ns; responses 90 ns later at 190..260.
    wait for 100 ns;
    for i in 0 to 7 loop
      req <= '1';
      wait for 1 ns;
      req <= '0';
      wait for 9 ns;
    end loop;
    wait for 10 ns;
    for i in 0 to 7 loop
      resp <= '1';
      wait for 1 ns;
      resp <= '0';
      wait for 9 ns;
    end loop;
    wait for 20 ns;
    check_true(tbf_mon_checks("pipe8") >= 8, "pipe8_checked");
    check_eq(tbf_mon_trips("pipe8"), 0, "pipe8_no_trip");

    if g_FAIL = 1 then
      -- One late response: trigger at 300 ns, t_max 100 ns -> trip at 400 ns.
      wait for 300 ns - now;
      req <= '1';
      wait for 1 ns;
      req <= '0';
      wait for 150 ns;
      resp <= '1';
      wait for 1 ns;
      resp <= '0';
      wait;
    end if;

    -- Quiet window: trigger at 400 ns, t_quiet 50 ns.
    wait for 400 ns - now;
    qsig <= '0';
    qtrg <= '1';
    wait for 1 ns;
    qtrg <= '0';
    if g_FAIL = 2 then
      wait for 19 ns;
      qsig <= '1';
      wait;
    end if;
    wait for 60 ns;
    check_true(tbf_mon_checks("quiet") >= 1, "quiet_checked");
    check_eq(tbf_mon_trips("quiet"), 0, "quiet_no_trip");
    check_eq(tbf_mon_total_trips, 0, "no_trips");

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
