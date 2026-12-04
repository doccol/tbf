--------------------------------------------------------------------------------
-- fir_sync.vhd
-- Synchronous integer FIR. dout and valid_out are registered: they update on
-- the rising edge that samples din and valid_in (one cycle of latency).
-- Tap 0 multiplies the current sample. Older samples come from a shift
-- register that resets to zero, matching tbf_fir in tbf_vecmath_pkg.
-- The accumulator is a VHDL integer. SHIFT is an arithmetic right shift that
-- floors (toward -infinity), the same rule as tbf_fir and Python's int >> n.
-- The shifted result is resized into DATA_W bits.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity fir_sync is
  generic (
    DATA_W : positive := 16;
    SHIFT  : natural := 0;
    TAPS   : integer_vector := (0 => 1)
  );
  port (
    clk       : in  std_logic;
    rst       : in  std_logic;
    valid_in  : in  std_logic;
    din       : in  signed(DATA_W - 1 downto 0);
    valid_out : out std_logic;
    dout      : out signed(DATA_W - 1 downto 0)
  );
end entity fir_sync;

architecture rtl of fir_sync is

  function f_floor_shr(v : integer; sh : natural) return integer is
    variable d : integer;
  begin
    if sh = 0 then
      return v;
    end if;
    d := 2 ** sh;
    if v >= 0 then
      return v / d;
    end if;
    return (v - (d - 1)) / d;
  end function f_floor_shr;

  type t_sr is array (0 to TAPS'length - 1) of signed(DATA_W - 1 downto 0);
  signal r_sr    : t_sr := (others => (others => '0'));
  signal r_valid : std_logic := '0';
  signal r_dout  : signed(DATA_W - 1 downto 0) := (others => '0');

begin

  valid_out <= r_valid;
  dout <= r_dout;

  -- Purpose: Registered multiply-accumulate. History is r_sr, sample 0 is din.
  p_Mac : process (clk)
    variable acc : integer;
    variable xn  : integer;
    variable y   : integer;
  begin
    if rising_edge(clk) then
      if rst = '1' then
        r_sr <= (others => (others => '0'));
        r_valid <= '0';
        r_dout <= (others => '0');
      else
        acc := 0;
        for k in 0 to TAPS'length - 1 loop
          if k = 0 then
            xn := to_integer(din);
          else
            xn := to_integer(r_sr(k - 1));
          end if;
          acc := acc + TAPS(TAPS'low + k) * xn;
        end loop;
        y := f_floor_shr(acc, SHIFT);
        r_dout <= to_signed(y, DATA_W);
        r_valid <= valid_in;
        r_sr(0) <= din;
        if TAPS'length > 1 then
          for k in 1 to TAPS'length - 1 loop
            r_sr(k) <= r_sr(k - 1);
          end loop;
        end if;
      end if;
    end if;
  end process p_Mac;

end architecture rtl;
