--------------------------------------------------------------------------------
-- dbg_sig_misr.vhd
-- On-chip window signature. Each accepted beat (i_En and ARM) is
-- sig_nbytes(g_PROBE_W) little-endian bytes of i_Probe, folded with
-- tbf_sig_pkg (zlib CRC-32, reflected poly 0xEDB88320). SKIP beats after
-- CLEAR are counted but not folded. A window closes after WIN folded beats
-- (a stored WIN of 0 counts as 1), or on FLUSH if at least one beat is in
-- the open window. The signature is sig_final of the running CRC. The ring
-- keeps the FIRST N windows after CLEAR (window k in slot k while k < N, so a
-- host bisecting with SKIP always finds the first divergent window) and is
-- not cleared. TOTAL covers every window, so a soak of any length is judged
-- by one word. TOTAL folds each
-- completed signature as four little-endian bytes one cycle later; the host
-- reads sig_final(r_Total).
-- Example: g_WIN = 16 and a 72-bit probe is 9 bytes per beat, so window 0
-- is beats 0..15 (SKIP = 0) and o_Win pulses on the fold cycle of beat 15.
-- Registers (byte offsets, registered ack, same handshake as dbg_frame_crc):
--   0x00 ID      RO 0xDB61C600
--   0x04 CTRL    RW bit0 ARM; write bit1 pulses CLEAR, bit2 pulses FLUSH
--   0x08 WIN     RW beats per window (0 is treated as 1)
--   0x0C SKIP    RW beats ignored after CLEAR before window 0
--   0x10 BEATS   RO accepted beats since CLEAR
--   0x14 COUNT   RO completed windows since CLEAR
--   0x18 TOTAL   RO sig_final of the running total
--   0x1C WIN_IDX RW index read through WIN_SIG (low g_N_LOG2 bits)
--   0x20 WIN_SIG RO ring slot WIN_IDX mod N (windows 0..N-1 after CLEAR)
--   0x24 PERTURB RW bit31 enable, bits 30:0 beat index whose probe bit 0 flips
--   0x28 INFO    RO bits 15:0 = N, bits 23:16 = bytes per beat
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.tbf_sig_pkg.all;

entity dbg_sig_misr is
  generic (
    g_PROBE_W : positive := 72;
    g_WIN     : positive := 16;               -- reset value of WIN
    g_N_LOG2  : positive range 1 to 10 := 6;  -- ring of N = 2**g_N_LOG2 window signatures
    g_ARM     : boolean := true               -- ARM value after reset
  );
  port (
    -- Clock and reset
    i_Clk   : in  std_logic;
    i_Rst   : in  std_logic;                  -- sync, active-high
    -- Probe
    i_En    : in  std_logic;                  -- one beat per cycle with i_En = '1'
    i_Probe : in  std_logic_vector(g_PROBE_W - 1 downto 0);
    -- Register bus (registered ack, same handshake as dbg_frame_crc)
    i_Stb   : in  std_logic;
    i_We    : in  std_logic;
    i_Addr  : in  std_logic_vector(7 downto 0);
    i_WData : in  std_logic_vector(31 downto 0);
    o_RData : out std_logic_vector(31 downto 0);
    o_Ack   : out std_logic;
    o_Sig   : out std_logic_vector(31 downto 0);  -- last completed window signature
    o_Win   : out std_logic                       -- 1-cycle pulse when a window completes
  );
end entity dbg_sig_misr;

architecture RTL of dbg_sig_misr is

  function arm_bit return std_logic is
  begin
    if g_ARM then
      return '1';
    else
      return '0';
    end if;
  end function arm_bit;

  constant c_N  : positive := 2 ** g_N_LOG2;
  constant c_ID : std_logic_vector(31 downto 0) := x"DB61C600";

  type t_Ring is array (0 to c_N - 1) of std_logic_vector(31 downto 0);

  signal r_Ring : t_Ring;

  signal r_Arm     : std_logic := arm_bit;
  signal r_Beats   : unsigned(31 downto 0) := (others => '0');
  signal r_Count   : unsigned(31 downto 0) := (others => '0');
  signal r_In_Win  : unsigned(31 downto 0) := (others => '0');
  signal r_Crc     : std_logic_vector(31 downto 0) := c_SIG_INIT;
  signal r_Total   : std_logic_vector(31 downto 0) := c_SIG_INIT;
  signal r_Last    : std_logic_vector(31 downto 0) := (others => '0');
  signal r_Win     : unsigned(31 downto 0) := to_unsigned(g_WIN, 32);
  signal r_Skip    : unsigned(31 downto 0) := (others => '0');
  signal r_Pert    : std_logic_vector(31 downto 0) := (others => '0');
  signal r_Win_Idx : unsigned(31 downto 0) := (others => '0');

  signal r_S1_En    : std_logic := '0';
  signal r_S1_Skip  : std_logic := '0';
  signal r_S1_Probe : std_logic_vector(g_PROBE_W - 1 downto 0) := (others => '0');

  signal r_Win_P  : std_logic := '0';
  signal r_Ack    : std_logic := '0';
  signal r_Clear  : std_logic := '0';
  signal r_Flush  : std_logic := '0';
  signal r_RData  : std_logic_vector(31 downto 0) := (others => '0');
  signal r_Ring_Q : std_logic_vector(31 downto 0) := (others => '0');

  signal w_Do_Fold  : std_logic;
  signal w_Win_Lim  : unsigned(31 downto 0);
  signal w_In_After : unsigned(31 downto 0);
  signal w_Fold_Crc : std_logic_vector(31 downto 0);
  signal w_Sig      : std_logic_vector(31 downto 0);
  signal w_Close    : std_logic;

begin

  o_Sig   <= r_Last;
  o_Win   <= r_Win_P;
  o_Ack   <= r_Ack;
  o_RData <= r_RData;

  -- Fold decision is shared by p_Fold and the ring write so both see this beat.
  w_Do_Fold  <= r_S1_En and not r_S1_Skip;
  w_Win_Lim  <= r_Win when r_Win /= to_unsigned(0, 32) else to_unsigned(1, 32);
  w_In_After <= r_In_Win + 1 when w_Do_Fold = '1' else r_In_Win;
  w_Fold_Crc <= sig_fold(r_Crc, r_S1_Probe, sig_nbytes(g_PROBE_W)) when w_Do_Fold = '1' else r_Crc;
  w_Sig      <= sig_final(w_Fold_Crc);
  w_Close    <= '1' when i_Rst = '0' and r_Clear = '0' and
                         ((w_Do_Fold = '1' and w_In_After = w_Win_Lim) or
                          (r_Flush = '1' and w_In_After > 0))
                else '0';

  -- Purpose: Sample one beat. Index j is r_Beats before it increments.
  p_Sample : process (i_Clk)
    variable v_Probe : std_logic_vector(g_PROBE_W - 1 downto 0);
  begin
    if rising_edge(i_Clk) then
      if i_Rst = '1' or r_Clear = '1' then
        r_Beats    <= (others => '0');
        r_S1_En    <= '0';
        r_S1_Skip  <= '0';
        r_S1_Probe <= (others => '0');
      else
        r_S1_En <= i_En and r_Arm;
        v_Probe := i_Probe;
        -- Corrupt one chosen beat so hardware can prove which window moved.
        if r_Pert(31) = '1' and i_En = '1' and r_Arm = '1' and
           r_Beats = resize(unsigned(r_Pert(30 downto 0)), 32) then
          v_Probe(0) := not v_Probe(0);
        end if;
        r_S1_Probe <= v_Probe;
        if r_Beats < r_Skip then
          r_S1_Skip <= '1';
        else
          r_S1_Skip <= '0';
        end if;
        if i_En = '1' and r_Arm = '1' then
          r_Beats <= r_Beats + 1;
        end if;
      end if;
    end if;
  end process p_Sample;

  -- Purpose: Fold a kept beat into the open window and close on WIN or FLUSH.
  p_Fold : process (i_Clk)
  begin
    if rising_edge(i_Clk) then
      r_Win_P <= '0';
      if i_Rst = '1' or r_Clear = '1' then
        r_Count  <= (others => '0');
        r_In_Win <= (others => '0');
        r_Crc    <= c_SIG_INIT;
      elsif w_Close = '1' then
        r_Last   <= w_Sig;
        r_Crc    <= c_SIG_INIT;
        r_In_Win <= (others => '0');
        r_Count  <= r_Count + 1;
        r_Win_P  <= '1';
      else
        r_Crc <= w_Fold_Crc;
        if w_Do_Fold = '1' then
          r_In_Win <= r_In_Win + 1;
        end if;
      end if;
    end if;
  end process p_Fold;

  -- Purpose: Inferred ring RAM. Write the first N closes; sync read, no reset.
  p_Ring : process (i_Clk)
  begin
    if rising_edge(i_Clk) then
      if w_Close = '1' and r_Count < c_N then
        r_Ring(to_integer(r_Count(g_N_LOG2 - 1 downto 0))) <= w_Sig;
      end if;
      r_Ring_Q <= r_Ring(to_integer(r_Win_Idx(g_N_LOG2 - 1 downto 0)));
    end if;
  end process p_Ring;

  -- Purpose: Fold the signature that closed last cycle into TOTAL.
  p_Total : process (i_Clk)
  begin
    if rising_edge(i_Clk) then
      if i_Rst = '1' or r_Clear = '1' then
        r_Total <= c_SIG_INIT;
      elsif r_Win_P = '1' then
        r_Total <= sig_fold_word(r_Total, r_Last);
      end if;
    end if;
  end process p_Total;

  -- Purpose: Register file. Ack is one cycle; CLEAR and FLUSH are pulses.
  p_Bus : process (i_Clk)
    variable v_Rd : std_logic_vector(31 downto 0);
  begin
    if rising_edge(i_Clk) then
      r_Ack   <= '0';
      r_Clear <= '0';
      r_Flush <= '0';
      if i_Rst = '1' then
        r_Arm     <= arm_bit;
        r_Win     <= to_unsigned(g_WIN, 32);
        r_Skip    <= (others => '0');
        r_Pert    <= (others => '0');
        r_Win_Idx <= (others => '0');
        r_RData   <= (others => '0');
      elsif i_Stb = '1' and r_Ack = '0' then
        r_Ack <= '1';
        v_Rd := (others => '0');
        case to_integer(unsigned(i_Addr)) is
          when 16#00# =>
            v_Rd := c_ID;
          when 16#04# =>
            v_Rd(0) := r_Arm;
          when 16#08# =>
            v_Rd := std_logic_vector(r_Win);
          when 16#0C# =>
            v_Rd := std_logic_vector(r_Skip);
          when 16#10# =>
            v_Rd := std_logic_vector(r_Beats);
          when 16#14# =>
            v_Rd := std_logic_vector(r_Count);
          when 16#18# =>
            v_Rd := sig_final(r_Total);
          when 16#1C# =>
            v_Rd := std_logic_vector(r_Win_Idx);
          when 16#20# =>
            v_Rd := r_Ring_Q;
          when 16#24# =>
            v_Rd := r_Pert;
          when 16#28# =>
            v_Rd(15 downto 0)  := std_logic_vector(to_unsigned(c_N, 16));
            v_Rd(23 downto 16) := std_logic_vector(to_unsigned(sig_nbytes(g_PROBE_W), 8));
          when others =>
            null;
        end case;
        r_RData <= v_Rd;
        if i_We = '1' then
          case to_integer(unsigned(i_Addr)) is
            when 16#04# =>
              r_Arm <= i_WData(0);
              if i_WData(1) = '1' then
                r_Clear <= '1';
              end if;
              if i_WData(2) = '1' then
                r_Flush <= '1';
              end if;
            when 16#08# =>
              r_Win <= unsigned(i_WData);
            when 16#0C# =>
              r_Skip <= unsigned(i_WData);
            when 16#1C# =>
              r_Win_Idx <= unsigned(i_WData);
            when 16#24# =>
              r_Pert <= i_WData;
            when others =>
              null;
          end case;
        end if;
      end if;
    end if;
  end process p_Bus;

end architecture RTL;
