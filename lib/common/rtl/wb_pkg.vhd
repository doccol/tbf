--------------------------------------------------------------------------------
-- wb_pkg.vhd
-- Shared Wishbone-like types and the default peripheral map.
-- 16-bit host address; high byte selects a 256-byte window.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

package wb_pkg is
  constant WB_SLV_UART : integer := 0;
  constant WB_SLV_SPI  : integer := 1;
  constant WB_SLV_I2C  : integer := 2;
  constant WB_SLV_GPIO : integer := 3;
  constant WB_SLV_TIM  : integer := 4;
  constant WB_SLV_CAN  : integer := 5;
  constant WB_SLV_RAM  : integer := 6;
  constant WB_SLV_TRC  : integer := 7;
  constant WB_NSLV     : integer := 8;

  -- 256-byte window per slave. High byte of the 16-bit address selects.
  constant WB_BASE_UART : std_logic_vector(7 downto 0) := x"00";
  constant WB_BASE_SPI  : std_logic_vector(7 downto 0) := x"01";
  constant WB_BASE_I2C  : std_logic_vector(7 downto 0) := x"02";
  constant WB_BASE_GPIO : std_logic_vector(7 downto 0) := x"03";
  constant WB_BASE_TIM  : std_logic_vector(7 downto 0) := x"04";
  constant WB_BASE_RAM  : std_logic_vector(7 downto 0) := x"05";
  constant WB_BASE_TRC  : std_logic_vector(7 downto 0) := x"06";
  constant WB_BASE_CAN  : std_logic_vector(7 downto 0) := x"08";

  type t_WB_Data_Array is array (natural range <>) of std_logic_vector(31 downto 0);
  type t_WB_Addr_Array is array (natural range <>) of std_logic_vector(7 downto 0);

  -- Default slot -> window map. wb_bus takes any t_WB_Addr_Array as g_MAP;
  -- generated SoCs (tools/gen_soc.py) pass their own.
  constant WB_DEFAULT_MAP : t_WB_Addr_Array(0 to WB_NSLV - 1) := (
    WB_SLV_UART => WB_BASE_UART,
    WB_SLV_SPI  => WB_BASE_SPI,
    WB_SLV_I2C  => WB_BASE_I2C,
    WB_SLV_GPIO => WB_BASE_GPIO,
    WB_SLV_TIM  => WB_BASE_TIM,
    WB_SLV_CAN  => WB_BASE_CAN,
    WB_SLV_RAM  => WB_BASE_RAM,
    WB_SLV_TRC  => WB_BASE_TRC
  );

  function to_01_bit (s : std_logic) return std_logic;
end package wb_pkg;

package body wb_pkg is
  function to_01_bit (s : std_logic) return std_logic is
    variable x : std_logic;
  begin
    x := to_x01(s);
    if x = '0' then
      return '0';
    else
      return '1';
    end if;
  end function;
end package body wb_pkg;
