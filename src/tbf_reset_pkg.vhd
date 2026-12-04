--------------------------------------------------------------------------------
-- tbf_reset_pkg.vhd
-- Unified DUT-reset hook registry. Ad-hoc per-endpoint reset handling is
-- replaced by a registered sequence of hooks run by tbf_reset_flow.
-- Default (no hooks registered): disarm every monitor, then pulse rst.
-- That preserves the rule that a reset must disarm monitors first, so a
-- sticky DUT output cannot false-trip a forbid/window that tbf_mon_reset
-- would have re-armed (see projects/de10_eth/tbf/eth_flows.py _reset).
-- tbf_mon_reset is not a default hook and is not offered here: it re-arms
-- every monitor. Re-arm individually after the pulse, as eth_flows does.
-- tbf_reset itself is unchanged (pulse only). Analyse after tbf_ep_pkg.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

package tbf_reset_pkg is

  type t_tbf_reset_hook is (
    TBF_HOOK_MON_DISARM,
    TBF_HOOK_RST_PULSE,
    TBF_HOOK_EP_CLEAR,
    TBF_HOOK_EVT_CLEAR,
    TBF_HOOK_BLOB_CLEAR
  );

  procedure tbf_reset_flow_register (hook : t_tbf_reset_hook);
  procedure tbf_reset_flow_clear_hooks;
  impure function tbf_reset_flow_hook_count return natural;
  impure function tbf_reset_flow_hook (i : natural) return t_tbf_reset_hook;

  -- Run the registered hooks in order. If none are registered, run the
  -- default sequence MON_DISARM then RST_PULSE.
  procedure tbf_reset_flow (
    signal rst : out std_logic;
    signal clk : in std_logic;
    cycles     : positive := 4;
    active     : std_logic := '1'
  );

end package tbf_reset_pkg;

library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_blob_pkg.all;
use tbf.tbf_mon_pkg.all;
use tbf.tbf_ep_pkg.all;

package body tbf_reset_pkg is

  constant c_Hook_Cap : natural := 16;

  type t_hooks is protected
    procedure add (hook : t_tbf_reset_hook);
    procedure clear;
    impure function count return natural;
    impure function get (i : natural) return t_tbf_reset_hook;
  end protected t_hooks;

  type t_hooks is protected body
    type t_arr is array (0 to c_Hook_Cap - 1) of t_tbf_reset_hook;
    variable v_n : natural := 0;
    variable v_h : t_arr;
    procedure add (hook : t_tbf_reset_hook) is
    begin
      if v_n >= c_Hook_Cap then
        tbf_fail("tbf_reset_flow hook registry full");
        return;
      end if;
      v_h(v_n) := hook;
      v_n := v_n + 1;
    end procedure add;
    procedure clear is
    begin
      v_n := 0;
    end procedure clear;
    impure function count return natural is
    begin
      return v_n;
    end function count;
    impure function get (i : natural) return t_tbf_reset_hook is
    begin
      return v_h(i);
    end function get;
  end protected body t_hooks;

  shared variable g_hooks : t_hooks;

  procedure tbf_reset_flow_register (hook : t_tbf_reset_hook) is
  begin
    g_hooks.add(hook);
  end procedure tbf_reset_flow_register;

  procedure tbf_reset_flow_clear_hooks is
  begin
    g_hooks.clear;
  end procedure tbf_reset_flow_clear_hooks;

  impure function tbf_reset_flow_hook_count return natural is
  begin
    return g_hooks.count;
  end function tbf_reset_flow_hook_count;

  impure function tbf_reset_flow_hook (i : natural) return t_tbf_reset_hook is
  begin
    return g_hooks.get(i);
  end function tbf_reset_flow_hook;

  procedure p_one (
    hook       : t_tbf_reset_hook;
    signal rst : out std_logic;
    signal clk : in std_logic;
    cycles     : positive;
    active     : std_logic
  ) is
  begin
    case hook is
      when TBF_HOOK_MON_DISARM =>
        tbf_mon_disarm_all;
      when TBF_HOOK_RST_PULSE =>
        tbf_reset(rst, clk, cycles, active);
      when TBF_HOOK_EP_CLEAR =>
        tbf_ep_clear_all;
      when TBF_HOOK_EVT_CLEAR =>
        tbf_evt_clear;
      when TBF_HOOK_BLOB_CLEAR =>
        tbf_blob_clear;
    end case;
  end procedure p_one;

  procedure tbf_reset_flow (
    signal rst : out std_logic;
    signal clk : in std_logic;
    cycles     : positive := 4;
    active     : std_logic := '1'
  ) is
    variable n : natural;
  begin
    n := g_hooks.count;
    if n = 0 then
      p_one(TBF_HOOK_MON_DISARM, rst, clk, cycles, active);
      p_one(TBF_HOOK_RST_PULSE, rst, clk, cycles, active);
    else
      for i in 0 to n - 1 loop
        p_one(g_hooks.get(i), rst, clk, cycles, active);
      end loop;
    end if;
  end procedure tbf_reset_flow;

end package body tbf_reset_pkg;
