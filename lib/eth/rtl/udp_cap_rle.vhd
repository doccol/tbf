-- udp_cap_rle: run-length encoder in front of the udpcap 8-bit sample FIFO.
--
-- Each record is two bytes written one byte per clock: [value][count-1].
-- count-1 = 0 means 1 sample of that value; count-1 = 255 means 256 samples.
-- A run longer than 256 samples, or a change of value, closes the open record
-- and starts another. The FIFO is 8-bit, so the two bytes never share a cycle
-- (a dual write would block RAM inference). The value byte is first.
-- o_Rec_Time is the sys tick of the first sample in the record and is valid
-- on the value-byte write.
--
-- i_Enable = '0' holds this block idle (o_Wr_En, o_Drop, o_Samp, o_Pending
-- are '0' and i_Valid / i_Flush / i_Stop are ignored). The parent uses that
-- path to bypass RLE for TYPE 1. i_Rst and i_Clr clear the open run and any
-- half-written record with no emit.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity udp_cap_rle is
  port (
    -- Clock and reset
    i_Clk   : in std_logic;
    i_Rst   : in std_logic;  -- sync, active-high
    i_Enable : in std_logic;
    i_Clr   : in std_logic;  -- sync clear, same effect as reset, no emit

    -- Sample stream (one logical sample when i_Valid = '1')
    i_Valid  : in std_logic;
    i_Sample : in std_logic_vector(7 downto 0);
    i_Time   : in unsigned(63 downto 0);  -- sys tick of this sample

    -- Close the open run
    i_Flush : in std_logic;  -- 1 ms idle timeout
    i_Stop  : in std_logic;  -- STOP / last samples must leave the encoder

    -- Parent FIFO has room for a full two-byte record
    i_Space_Ge2 : in std_logic;

    -- 8-bit FIFO write (pulse). Byte 0 is value, byte 1 is count-1.
    o_Wr_En    : out std_logic;
    o_Byte     : out std_logic_vector(7 downto 0);
    o_Rec_Time : out unsigned(63 downto 0);  -- valid with the value byte

    o_Drop    : out std_logic;  -- pulse: one dropped logical sample
    o_Samp    : out std_logic;  -- pulse: one accepted logical sample
    o_Pending : out std_logic   -- open run, or count byte still to write
  );
end entity udp_cap_rle;

architecture RTL of udp_cap_rle is

  -- Open run. r_Count is count-1: 0 => 1 sample, 255 => 256 samples.
  signal r_Open     : std_logic := '0';
  signal r_Value    : std_logic_vector(7 downto 0) := (others => '0');
  signal r_Count    : unsigned(7 downto 0) := (others => '0');
  signal r_Run_Time : unsigned(63 downto 0) := (others => '0');

  -- Second byte of a record already committed. '1' means the value byte was
  -- written and the count-1 byte is still due (the next enabled cycle).
  signal r_Emit_Left : std_logic := '0';
  signal r_Em_Value  : std_logic_vector(7 downto 0) := (others => '0');
  signal r_Em_Count  : unsigned(7 downto 0) := (others => '0');
  signal r_Em_Time   : unsigned(63 downto 0) := (others => '0');

  -- STOP that could not emit yet (write port busy or FIFO short of two bytes).
  -- Held so a one-cycle i_Stop still pushes the last accepted samples out.
  signal r_Stop_Arm : std_logic := '0';

begin

  -- Pending tracks the registers directly so it is high in the same cycle
  -- the run is open or the count byte is outstanding. Disabled: idle.
  o_Pending <= '0' when i_Enable = '0' else (r_Open or r_Emit_Left);

  -- Purpose: fold samples into a run and emit [value][count-1] as two writes.
  p_Rle : process (i_Clk)
    variable v_Open      : std_logic;
    variable v_Value     : std_logic_vector(7 downto 0);
    variable v_Count     : unsigned(7 downto 0);
    variable v_Run_Time  : unsigned(63 downto 0);
    variable v_Emit_Left : std_logic;
    variable v_Em_Value  : std_logic_vector(7 downto 0);
    variable v_Em_Count  : unsigned(7 downto 0);
    variable v_Em_Time   : unsigned(63 downto 0);
    variable v_Stop_Arm  : std_logic;
    variable v_Busy      : std_logic;
    variable v_Stop      : std_logic;
  begin
    if rising_edge(i_Clk) then
      -- Pulses default low. o_Byte / o_Rec_Time hold their last value.
      o_Wr_En <= '0';
      o_Drop  <= '0';
      o_Samp  <= '0';

      if (i_Rst = '1') or (i_Clr = '1') then
        r_Open      <= '0';
        r_Value     <= (others => '0');
        r_Count     <= (others => '0');
        r_Run_Time  <= (others => '0');
        r_Emit_Left <= '0';
        r_Em_Value  <= (others => '0');
        r_Em_Count  <= (others => '0');
        r_Em_Time   <= (others => '0');
        r_Stop_Arm  <= '0';
        o_Byte      <= (others => '0');
        o_Rec_Time  <= (others => '0');

      elsif i_Enable = '0' then
        -- Idle. Parent bypasses this block. Keep state, emit nothing.

      else
        v_Open      := r_Open;
        v_Value     := r_Value;
        v_Count     := r_Count;
        v_Run_Time  := r_Run_Time;
        v_Emit_Left := r_Emit_Left;
        v_Em_Value  := r_Em_Value;
        v_Em_Count  := r_Em_Count;
        v_Em_Time   := r_Em_Time;
        v_Stop_Arm  := r_Stop_Arm;
        v_Busy      := '0';

        -- Count-1 byte of a record that already took a FIFO slot for value.
        -- Space was checked when the emit started, so this write is committed.
        if v_Emit_Left = '1' then
          o_Wr_En    <= '1';
          o_Byte     <= std_logic_vector(v_Em_Count);
          v_Emit_Left := '0';
          v_Busy      := '1';
        end if;

        -- Logical sample. A write already used this cycle (count byte) cannot
        -- also start a record; the sample then joins an open run or is dropped.
        if i_Valid = '1' then
          if v_Open = '0' then
            v_Open     := '1';
            v_Value    := i_Sample;
            v_Count    := (others => '0');
            v_Run_Time := i_Time;
            o_Samp     <= '1';

          elsif i_Sample = v_Value then
            if v_Count /= to_unsigned(255, v_Count'length) then
              v_Count := v_Count + 1;
              o_Samp  <= '1';
            elsif (v_Busy = '0') and (i_Space_Ge2 = '1') then
              -- 256 already stored. Close it and open the next run on this sample.
              v_Em_Value  := v_Value;
              v_Em_Count  := v_Count;
              v_Em_Time   := v_Run_Time;
              o_Wr_En     <= '1';
              o_Byte      <= v_Em_Value;
              o_Rec_Time  <= v_Em_Time;
              v_Emit_Left := '1';
              v_Busy      := '1';
              v_Value     := i_Sample;
              v_Count     := (others => '0');
              v_Run_Time  := i_Time;
              v_Open      := '1';
              o_Samp      <= '1';
            else
              o_Drop <= '1';
            end if;

          elsif (v_Busy = '0') and (i_Space_Ge2 = '1') then
            v_Em_Value  := v_Value;
            v_Em_Count  := v_Count;
            v_Em_Time   := v_Run_Time;
            o_Wr_En     <= '1';
            o_Byte      <= v_Em_Value;
            o_Rec_Time  <= v_Em_Time;
            v_Emit_Left := '1';
            v_Busy      := '1';
            v_Value     := i_Sample;
            v_Count     := (others => '0');
            v_Run_Time  := i_Time;
            v_Open      := '1';
            o_Samp      <= '1';
          else
            o_Drop <= '1';
          end if;
        end if;

        -- Flush closes an idle open run. It does not cut a run on a sample
        -- cycle (the timeout is for gaps). STOP includes the sample first
        -- (above) and then closes, including a STOP that arrived while the
        -- count byte of an older record was in flight.
        v_Stop := i_Stop or v_Stop_Arm;

        if (v_Open = '1') and (v_Busy = '0') and (v_Emit_Left = '0') and (i_Space_Ge2 = '1') then
          if (v_Stop = '1') or ((i_Flush = '1') and (i_Valid = '0')) then
            v_Em_Value  := v_Value;
            v_Em_Count  := v_Count;
            v_Em_Time   := v_Run_Time;
            o_Wr_En     <= '1';
            o_Byte      <= v_Em_Value;
            o_Rec_Time  <= v_Em_Time;
            v_Emit_Left := '1';
            v_Busy      := '1';
            v_Open      := '0';
          end if;
        end if;

        -- A STOP that still has an open run (port busy, or fewer than two
        -- free bytes) stays armed until that run is written out.
        if v_Open = '0' then
          v_Stop_Arm := '0';
        elsif v_Stop = '1' then
          v_Stop_Arm := '1';
        end if;

        r_Open      <= v_Open;
        r_Value     <= v_Value;
        r_Count     <= v_Count;
        r_Run_Time  <= v_Run_Time;
        r_Emit_Left <= v_Emit_Left;
        r_Em_Value  <= v_Em_Value;
        r_Em_Count  <= v_Em_Count;
        r_Em_Time   <= v_Em_Time;
        r_Stop_Arm  <= v_Stop_Arm;
      end if;
    end if;
  end process p_Rle;

end architecture RTL;
