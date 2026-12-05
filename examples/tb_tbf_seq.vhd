--------------------------------------------------------------------------------
-- tb_tbf_seq.vhd
-- Self-check for tbf_seq_pkg and tbf_seq_enum_pkg (pure tbf_pkg base; runs
-- on NVC, GHDL, and Questa).
-- g_FAIL = 0: nominal pass across hold, hold_clk, transition, change, pulse,
--             bounce, burst, IGNORE_DELTA / WARN_DELTA, and FSM enum path.
-- g_FAIL = 1: 0 ns delta-cycle glitch caught by TBF_GLITCH_STRICT hold.
-- g_FAIL = 2: real-time mid-hold drop caught by hold.
-- g_FAIL = 3: premature transition before t_min caught by expect_transition.
-- g_FAIL = 4: late timeout past t_max caught by expect_transition.
-- g_FAIL = 5: illegal intermediate FSM state caught by fsm_seq.expect_path.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_seq_pkg.all;

entity tb_tbf_seq is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_seq;

architecture sim of tb_tbf_seq is
  type t_fsm is (ST_IDLE, ST_ARM, ST_RUN, ST_COOL, ST_ERR);

  function f_fsm_img (s : t_fsm) return string is
  begin
    return t_fsm'image(s);
  end function f_fsm_img;

  package fsm_seq is new tbf.tbf_seq_enum_pkg
    generic map (t_state => t_fsm, state_img => f_fsm_img);

  signal clk       : std_logic := '0';
  signal out_en    : std_logic := '0';
  signal bus_sig   : std_logic_vector(7 downto 0) := x"A5";
  signal trig_sig  : std_logic := '0';
  signal bnc_sig   : std_logic := '0';
  signal brst_sig  : std_logic := '0';
  signal ig_sig    : std_logic := '1';
  signal wn_sig    : std_logic := '1';
  signal dgl_sig   : std_logic := '1';
  signal rgl_sig   : std_logic := '1';
  signal early_sig : std_logic := '1';
  signal late_sig  : std_logic := '1';
  signal fsm_state : t_fsm := ST_IDLE;

  signal go_out    : boolean := false;
  signal go_pulse  : boolean := false;
  signal go_ig     : boolean := false;
  signal go_wn     : boolean := false;
  signal go_fsm    : boolean := false;
  signal go_fail1  : boolean := false;
  signal go_fail2  : boolean := false;
  signal go_fail3  : boolean := false;
begin

  tbf_watchdog(2 ms);
  p_Clk : tbf_clk_gen(clk, 10 ns);

  p_Out : process
  begin
    wait until go_out;
    wait for 20 ns;
    out_en <= '1';
    wait for 300 ns;
    out_en <= '0';
    wait;
  end process p_Out;

  p_Pulse : process
  begin
    wait until go_pulse;
    wait for 30 ns;
    tbf_drive_pulse(trig_sig, '1', 40 ns);
    wait;
  end process p_Pulse;

  p_Ig : process
  begin
    wait until go_ig;
    wait for 20 ns;
    tbf_drive_glitch(ig_sig, 0 ns);
    wait;
  end process p_Ig;

  p_Wn : process
  begin
    wait until go_wn;
    wait for 20 ns;
    tbf_drive_glitch(wn_sig, 0 ns);
    wait;
  end process p_Wn;

  p_Fsm : process
  begin
    wait until go_fsm;
    wait for 20 ns;
    fsm_state <= ST_ARM;
    wait for 40 ns;
    fsm_state <= ST_RUN;
    wait for 80 ns;
    if g_FAIL = 5 then
      fsm_state <= ST_ERR;
      wait for 20 ns;
    end if;
    fsm_state <= ST_COOL;
    wait for 40 ns;
    fsm_state <= ST_IDLE;
    wait;
  end process p_Fsm;

  p_Fail1 : process
  begin
    wait until go_fail1;
    wait for 30 ns;
    tbf_drive_glitch(dgl_sig, 0 ns);
    wait;
  end process p_Fail1;

  p_Fail2 : process
  begin
    wait until go_fail2;
    wait for 30 ns;
    tbf_drive_pulse(rgl_sig, '0', 15 ns);
    wait;
  end process p_Fail2;

  p_Fail3 : process
  begin
    wait until go_fail3;
    wait for 40 ns;
    early_sig <= '0';
    wait;
  end process p_Fail3;

  p_Main : process
  begin
    tbf_init("tb_tbf_seq");

    if g_FAIL = 1 then
      tbf_test("delta_glitch_fail");
      go_fail1 <= true;
      wait for 0 ns;
      tbf_expect_hold(dgl_sig, '1', 100 ns, "dgl_strict", glitch => TBF_GLITCH_STRICT);
      tbf_finish;
      wait;
    elsif g_FAIL = 2 then
      tbf_test("real_glitch_fail");
      go_fail2 <= true;
      wait for 0 ns;
      tbf_expect_hold(rgl_sig, '1', 100 ns, "rgl_strict");
      tbf_finish;
      wait;
    elsif g_FAIL = 3 then
      tbf_test("early_transition_fail");
      go_fail3 <= true;
      wait for 0 ns;
      tbf_expect_transition(early_sig, '1', '0', 100 ns, 200 ns, "early_drop");
      tbf_finish;
      wait;
    elsif g_FAIL = 4 then
      tbf_test("late_transition_fail");
      tbf_expect_transition(late_sig, '1', '0', 40 ns, 120 ns, "late_drop");
      tbf_finish;
      wait;
    elsif g_FAIL = 5 then
      tbf_test("fsm_illegal_state_fail");
      go_fsm <= true;
      wait for 0 ns;
      fsm_seq.expect_change(fsm_state, ST_ARM, 50 ns, what => "enter_arm");
      fsm_seq.expect_path(
        fsm_state,
        fsm_seq.t_state_vec'(ST_ARM, ST_RUN, ST_COOL, ST_IDLE),
        fsm_seq.t_time_vec'(20 ns, 60 ns, 20 ns),
        fsm_seq.t_time_vec'(80 ns, 120 ns, 80 ns),
        "fsm_bad_path",
        glitch => TBF_GLITCH_STRICT
      );
      tbf_finish;
      wait;
    end if;

    tbf_test("hold_and_transition");
    go_out <= true;
    wait for 0 ns;
    tbf_expect_change(out_en, '1', t_max => 50 ns, what => "out_en_rise");
    tbf_expect_hold(out_en, '1', t_hold => 100 ns, what => "out_en_hold");
    tbf_expect_transition(out_en, '1', '0', t_min => 100 ns, t_max => 250 ns, what => "out_en_turnoff");

    tbf_test("slv_and_clk_hold");
    tbf_expect_hold(bus_sig, x"A5", 50 ns, "bus_hold");
    tbf_expect_hold_clk(clk, bus_sig, x"A5", 3, "bus_hold_clk");

    tbf_test("pulse_and_stimuli");
    go_pulse <= true;
    wait for 0 ns;
    tbf_expect_pulse(trig_sig, '1', 30 ns, 60 ns, 200 ns, "pulse_ok");
    tbf_drive_bounce(bnc_sig, '1', 5, 10 ns, 30 ns, seed => 42);
    check_eq(bnc_sig, '1', "bounce_final");
    tbf_drive_burst(brst_sig, 3, 20 ns, 20 ns, '0');
    check_eq(brst_sig, '0', "burst_idle");

    tbf_test("delta_glitch_modes");
    go_ig <= true;
    wait for 0 ns;
    tbf_expect_hold(ig_sig, '1', 60 ns, "ig_hold", glitch => TBF_GLITCH_IGNORE_DELTA);
    go_wn <= true;
    wait for 0 ns;
    tbf_expect_hold(wn_sig, '1', 60 ns, "wn_hold", glitch => TBF_GLITCH_WARN_DELTA);

    tbf_test("fsm_enum_path");
    go_fsm <= true;
    wait for 0 ns;
    fsm_seq.expect_hold(fsm_state, ST_IDLE, 10 ns, "fsm_idle_hold");
    fsm_seq.expect_change(fsm_state, ST_ARM, 50 ns, what => "fsm_enter_arm");
    fsm_seq.expect_path(
      fsm_state,
      fsm_seq.t_state_vec'(ST_ARM, ST_RUN, ST_COOL, ST_IDLE),
      fsm_seq.t_time_vec'(20 ns, 60 ns, 20 ns),
      fsm_seq.t_time_vec'(80 ns, 120 ns, 80 ns),
      "fsm_nominal",
      glitch => TBF_GLITCH_STRICT
    );

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
