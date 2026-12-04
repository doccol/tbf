--------------------------------------------------------------------------------
-- fsm_ctrl_pkg.vhd
-- Shared package for fsm_ctrl_toy: FSM state enum + Wishbone register map.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

package fsm_ctrl_pkg is

  type t_fsm_state is (ST_IDLE, ST_ARMED, ST_ACTIVE, ST_COOLDOWN);

  function fsm_state_img (s : t_fsm_state) return string;

  -- Register addresses and field constants (consumed by tbf SignalCatalog)
  constant C_CTRL           : integer := 16#0000#;
  constant C_CTRL_EN_BIT    : natural := 0;
  constant C_CTRL_GO_BIT    : natural := 1;
  constant C_CTRL_MODE_LO   : natural := 2;
  constant C_CTRL_MODE_HI   : natural := 3;

  constant C_STATUS          : integer := 16#0004#;
  constant C_STATUS_STATE_LO : natural := 0;
  constant C_STATUS_STATE_HI : natural := 1;
  constant C_STATUS_OUT_BIT  : natural := 4;

  constant C_HOLD_CYCLES     : integer := 16#0008#;

end package fsm_ctrl_pkg;

package body fsm_ctrl_pkg is

  function fsm_state_img (s : t_fsm_state) return string is
  begin
    case s is
      when ST_IDLE     => return "ST_IDLE";
      when ST_ARMED    => return "ST_ARMED";
      when ST_ACTIVE   => return "ST_ACTIVE";
      when ST_COOLDOWN => return "ST_COOLDOWN";
    end case;
  end function fsm_state_img;

end package body fsm_ctrl_pkg;
