--------------------------------------------------------------------------------
-- tb_tbf_mon_glitch.vhd
-- Self-check for tbf_mon_glitch (std_logic and std_logic_vector overloads).
-- g_FAIL = 0: clean wide pulse >= 20 ns and clean bus transition pass.
-- g_FAIL = 1: 0 ns delta-cycle glitch on std_logic trips gl_mon.
-- g_FAIL = 2: 5 ns short pulse on std_logic_vector (< 20 ns) trips gl_vec.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_mon_pkg.all;

entity tb_tbf_mon_glitch is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_mon_glitch;

architecture sim of tb_tbf_mon_glitch is
  signal gl_sig : std_logic := '0';
  signal gl_vec : std_logic_vector(3 downto 0) := "0000";
begin

  tbf_watchdog(1 ms);

  m_Sig : tbf_mon_glitch("gl_mon", gl_sig, 20 ns, true);
  m_Vec : tbf_mon_glitch("gl_vec", gl_vec, 20 ns, true);

  p_Stim : process
  begin
    wait for 20 ns;
    if g_FAIL = 1 then
      gl_sig <= '1';
      wait for 0 ns;
      gl_sig <= '0';
      wait for 20 ns;
    elsif g_FAIL = 2 then
      gl_vec <= "1010";
      wait for 5 ns;
      gl_vec <= "0000";
      wait for 20 ns;
    else
      gl_sig <= '1';
      gl_vec <= "0101";
      wait for 50 ns;
      gl_sig <= '0';
      gl_vec <= "0000";
      wait for 30 ns;
    end if;
    wait;
  end process p_Stim;

  p_Main : process
  begin
    tbf_init("tb_tbf_mon_glitch");
    tbf_test("glitch_watch");
    wait for 120 ns;
    tbf_mon_report;
    check_eq(tbf_mon_trips("gl_mon"), 0, "gl_mon_trips");
    check_eq(tbf_mon_trips("gl_vec"), 0, "gl_vec_trips");
    check_true(tbf_mon_checks("gl_mon") > 0, "gl_mon_ran");
    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
