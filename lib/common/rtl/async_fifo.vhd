--------------------------------------------------------------------------------
-- async_fifo.vhd
-- Dual-clock FIFO. i_Wr_Clk and i_Rd_Clk are unrelated; do not assume a ratio.
--
-- Pointers are binary counts with one extra wrap bit, Gray-coded before they
-- cross domains. Only the Gray vector is synchronized (2-FF). A Gray code
-- changes one bit per step, so the synchronizer can sample a legal code or a
-- single-bit-stale code, never a mixed multi-bit value.
--
-- g_DEPTH must be a power of two (the extra wrap bit divides the circle in
-- half). g_WIDTH is the data word width. Example: g_WIDTH = 8, g_DEPTH = 16
-- holds sixteen bytes.
--
-- o_Rd_Data is registered: it is valid the cycle after a successful i_Rd_En
-- (i_Rd_En high while o_Rd_Empty was low). A write while o_Wr_Full is high is
-- dropped and o_Wr_Overflow sticks until i_Wr_Rst.
-- o_Wr_Err (write domain) and o_Rd_Err (read domain) are sticky until the
-- matching domain reset. Each is set when that domain's Gray pointer is not
-- f_Bin2Gray of its binary pointer, or when occupancy computed from the local
-- binary pointer and the synchronized far pointer is greater than g_DEPTH.
--
-- SDC wildcard targets (do not rename):
--   r_Wr_Gray, r_Wr_Gray_S1, r_Wr_Gray_S2
--   r_Rd_Gray, r_Rd_Gray_S1, r_Rd_Gray_S2
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity async_fifo is
  generic (
    g_WIDTH : positive := 8;
    g_DEPTH : positive := 16  -- MUST be a power of two
  );
  port (
    -- Write clock domain
    i_Wr_Clk      : in  std_logic;
    i_Wr_Rst      : in  std_logic;  -- sync, active-high, write domain
    i_Wr_En       : in  std_logic;
    i_Wr_Data     : in  std_logic_vector(g_WIDTH - 1 downto 0);
    o_Wr_Full     : out std_logic;
    o_Wr_Overflow : out std_logic;  -- sticky until i_Wr_Rst
    -- Read clock domain
    i_Rd_Clk      : in  std_logic;
    i_Rd_Rst      : in  std_logic;  -- sync, active-high, read domain
    i_Rd_En       : in  std_logic;
    o_Rd_Data     : out std_logic_vector(g_WIDTH - 1 downto 0);
    o_Rd_Empty    : out std_logic;
    o_Wr_Err      : out std_logic := '0';  -- sticky until i_Wr_Rst; write-domain pointer error
    o_Rd_Err      : out std_logic := '0'   -- sticky until i_Rd_Rst; read-domain pointer error
  );
end entity async_fifo;

architecture RTL of async_fifo is

  -- Smallest n with 2**n >= n_val. g_DEPTH must already be a power of two.
  function f_Log2(n_val : positive) return natural is
    variable v_n : natural := 0;
    variable v_v : positive := 1;
  begin
    while v_v < n_val loop
      v_v := v_v * 2;
      v_n := v_n + 1;
    end loop;
    return v_n;
  end function f_Log2;

  function f_Bin2Gray(b : unsigned) return unsigned is
  begin
    return b xor shift_right(b, 1);
  end function f_Bin2Gray;

  function f_Gray2Bin(g : unsigned) return unsigned is
    variable v_b : unsigned(g'range);
  begin
    v_b(v_b'high) := g(g'high);
    for i in v_b'high - 1 downto 0 loop
      v_b(i) := v_b(i + 1) xor g(i);
    end loop;
    return v_b;
  end function f_Gray2Bin;

  constant c_ADDR_W : natural := f_Log2(g_DEPTH);

  type t_Mem is array (0 to g_DEPTH - 1) of std_logic_vector(g_WIDTH - 1 downto 0);
  signal r_Mem : t_Mem := (others => (others => '0'));

  -- Binary pointers are one bit wider than the address so full and empty
  -- differ: equal pointers mean empty; equal addresses with the wrap bit
  -- flipped mean full.
  signal r_Wr_Bin      : unsigned(c_ADDR_W downto 0) := (others => '0');
  signal r_Wr_Gray     : unsigned(c_ADDR_W downto 0) := (others => '0');
  signal r_Wr_Full     : std_logic := '0';
  signal r_Wr_Overflow : std_logic := '0';
  signal r_Wr_Err      : std_logic := '0';

  signal r_Rd_Bin   : unsigned(c_ADDR_W downto 0) := (others => '0');
  signal r_Rd_Gray  : unsigned(c_ADDR_W downto 0) := (others => '0');
  signal r_Rd_Empty : std_logic := '1';
  signal r_Rd_Err   : std_logic := '0';
  signal r_Rd_Data  : std_logic_vector(g_WIDTH - 1 downto 0) := (others => '0');

  signal r_Rd_Gray_S1 : unsigned(c_ADDR_W downto 0) := (others => '0');
  signal r_Rd_Gray_S2 : unsigned(c_ADDR_W downto 0) := (others => '0');
  signal r_Wr_Gray_S1 : unsigned(c_ADDR_W downto 0) := (others => '0');
  signal r_Wr_Gray_S2 : unsigned(c_ADDR_W downto 0) := (others => '0');

  signal w_Rd_Bin_Sync : unsigned(c_ADDR_W downto 0);
  signal w_Wr_Bin_Sync : unsigned(c_ADDR_W downto 0);
  signal w_Wr_Bin_N    : unsigned(c_ADDR_W downto 0);
  signal w_Rd_Bin_N    : unsigned(c_ADDR_W downto 0);

begin

  assert (2 ** c_ADDR_W) = g_DEPTH
    report "async_fifo: g_DEPTH must be a power of two"
    severity failure;

  -- Next pointer if this cycle accepts a beat; otherwise the pointer we already hold.
  w_Wr_Bin_N <= (r_Wr_Bin + 1) when (i_Wr_En = '1' and r_Wr_Full = '0') else r_Wr_Bin;
  w_Rd_Bin_N <= (r_Rd_Bin + 1) when (i_Rd_En = '1' and r_Rd_Empty = '0') else r_Rd_Bin;

  w_Rd_Bin_Sync <= f_Gray2Bin(r_Rd_Gray_S2);
  w_Wr_Bin_Sync <= f_Gray2Bin(r_Wr_Gray_S2);

  o_Wr_Full     <= r_Wr_Full;
  o_Wr_Overflow <= r_Wr_Overflow;
  o_Wr_Err      <= r_Wr_Err;
  o_Rd_Empty    <= r_Rd_Empty;
  o_Rd_Err      <= r_Rd_Err;
  o_Rd_Data     <= r_Rd_Data;

  -- Purpose: Write-port RAM. Same enable as the pointer increment. No read port here.
  p_Mem_Wr : process (i_Wr_Clk)
  begin
    if rising_edge(i_Wr_Clk) then
      if i_Wr_Rst = '0' then
        if i_Wr_En = '1' and r_Wr_Full = '0' then
          r_Mem(to_integer(r_Wr_Bin(c_ADDR_W - 1 downto 0))) <= i_Wr_Data;
        end if;
      end if;
    end if;
  end process p_Mem_Wr;

  -- Purpose: Registered RAM read on the read clock (dual-clock RAM template).
  -- Data is the word at the current pointer, captured only on a successful read,
  -- so it stays valid after that beat and an empty read does not invent a word.
  p_Mem_Rd : process (i_Rd_Clk)
  begin
    if rising_edge(i_Rd_Clk) then
      if i_Rd_Rst = '1' then
        r_Rd_Data <= (others => '0');
      elsif i_Rd_En = '1' and r_Rd_Empty = '0' then
        r_Rd_Data <= r_Mem(to_integer(r_Rd_Bin(c_ADDR_W - 1 downto 0)));
      end if;
    end if;
  end process p_Mem_Rd;

  -- Purpose: Write pointer, Gray code, full, and sticky overflow. Full compares
  -- the next write pointer with the synced read pointer, wrap bit inverted.
  p_Write : process (i_Wr_Clk)
  begin
    if rising_edge(i_Wr_Clk) then
      if i_Wr_Rst = '1' then
        r_Wr_Bin      <= (others => '0');
        r_Wr_Gray     <= (others => '0');
        r_Wr_Full     <= '0';
        r_Wr_Overflow <= '0';
        r_Wr_Err      <= '0';
      else
        if r_Wr_Gray /= f_Bin2Gray(r_Wr_Bin) then
          r_Wr_Err <= '1';
        end if;
        if (r_Wr_Bin - w_Rd_Bin_Sync) > g_DEPTH then
          r_Wr_Err <= '1';
        end if;

        if i_Wr_En = '1' and r_Wr_Full = '0' then
          r_Wr_Bin  <= r_Wr_Bin + 1;
          r_Wr_Gray <= f_Bin2Gray(r_Wr_Bin + 1);
        elsif i_Wr_En = '1' and r_Wr_Full = '1' then
          r_Wr_Overflow <= '1';
        end if;

        -- Full when the next write pointer lands on the read pointer with the
        -- wrap bit flipped. A write is accepted only while r_Wr_Full is still
        -- low, so the beat that fills the FIFO is the last one stored.
        if w_Wr_Bin_N = ((not w_Rd_Bin_Sync(c_ADDR_W)) &
                         w_Rd_Bin_Sync(c_ADDR_W - 1 downto 0)) then
          r_Wr_Full <= '1';
        else
          r_Wr_Full <= '0';
        end if;
      end if;
    end if;
  end process p_Write;

  -- Purpose: Read pointer, Gray code, and empty. Empty compares the next read
  -- pointer with the synced write pointer. i_Rd_En while empty does not wrap.
  p_Read : process (i_Rd_Clk)
  begin
    if rising_edge(i_Rd_Clk) then
      if i_Rd_Rst = '1' then
        r_Rd_Bin   <= (others => '0');
        r_Rd_Gray  <= (others => '0');
        r_Rd_Empty <= '1';
        r_Rd_Err   <= '0';
      else
        if r_Rd_Gray /= f_Bin2Gray(r_Rd_Bin) then
          r_Rd_Err <= '1';
        end if;
        if (w_Wr_Bin_Sync - r_Rd_Bin) > g_DEPTH then
          r_Rd_Err <= '1';
        end if;

        if i_Rd_En = '1' and r_Rd_Empty = '0' then
          r_Rd_Bin  <= r_Rd_Bin + 1;
          r_Rd_Gray <= f_Bin2Gray(r_Rd_Bin + 1);
        end if;

        if w_Rd_Bin_N = w_Wr_Bin_Sync then
          r_Rd_Empty <= '1';
        else
          r_Rd_Empty <= '0';
        end if;
      end if;
    end if;
  end process p_Read;

  -- Purpose: Two-FF synchronizer. Read Gray pointer into the write clock.
  p_Sync_Rd_Gray : process (i_Wr_Clk)
  begin
    if rising_edge(i_Wr_Clk) then
      if i_Wr_Rst = '1' then
        r_Rd_Gray_S1 <= (others => '0');
        r_Rd_Gray_S2 <= (others => '0');
      else
        r_Rd_Gray_S1 <= r_Rd_Gray;
        r_Rd_Gray_S2 <= r_Rd_Gray_S1;
      end if;
    end if;
  end process p_Sync_Rd_Gray;

  -- Purpose: Two-FF synchronizer. Write Gray pointer into the read clock.
  p_Sync_Wr_Gray : process (i_Rd_Clk)
  begin
    if rising_edge(i_Rd_Clk) then
      if i_Rd_Rst = '1' then
        r_Wr_Gray_S1 <= (others => '0');
        r_Wr_Gray_S2 <= (others => '0');
      else
        r_Wr_Gray_S1 <= r_Wr_Gray;
        r_Wr_Gray_S2 <= r_Wr_Gray_S1;
      end if;
    end if;
  end process p_Sync_Wr_Gray;


  -- Formal properties (PSL comments; ignored by synthesis). Required for
  -- SymbiYosys: ghdl -fpsl, otherwise these are dropped and proofs are vacuous.
  -- One default clock per VHDL block; GHDL rejects a second default clock
  -- in the same region and does not support inner "@(rising_edge)".

  b_Formal_Wr : block
  begin
    -- psl default clock is rising_edge(i_Wr_Clk);
    -- psl a_occ_max_w   : assert always (r_Wr_Bin - r_Rd_Bin) <= g_DEPTH;
    -- psl a_occ_full_w  : assert always (r_Wr_Bin - r_Rd_Bin) = g_DEPTH -> r_Wr_Full = '1';
    -- psl a_occ_empty_w : assert always (r_Wr_Bin - r_Rd_Bin) = 0 -> r_Rd_Empty = '1';
    -- psl a_not_empty_w : assert always r_Rd_Empty = '0' -> (r_Wr_Bin - r_Rd_Bin) /= 0;
    -- A reset may change several Gray bits. Allow that edge and the one
    -- after it (prev(rst)), so a pulse that is sampled just after the
    -- pointer clear is not flagged as a multi-bit step.
    -- psl a_wr_gray_one : assert always i_Wr_Rst = '1' or prev(i_Wr_Rst) = '1' or
    --     (((r_Wr_Gray xor prev(r_Wr_Gray)) and
    --       ((r_Wr_Gray xor prev(r_Wr_Gray)) - 1)) = 0);
    -- psl a_wr_bin_step : assert always i_Wr_Rst = '1' or prev(i_Wr_Rst) = '1' or
    --     r_Wr_Bin = prev(r_Wr_Bin) or r_Wr_Bin = prev(r_Wr_Bin) + 1;
    -- psl a_wr_gray_eq  : assert always r_Wr_Gray = f_Bin2Gray(r_Wr_Bin);
    -- psl a_ovf_set     : assert always (i_Wr_Rst = '0' and i_Wr_En = '1' and r_Wr_Full = '1') ->
    --     next r_Wr_Overflow = '1';
    -- psl a_ovf_sticky  : assert always (i_Wr_Rst = '0' and r_Wr_Overflow = '1') ->
    --     next r_Wr_Overflow = '1';
    -- psl a_no_wr_full  : assert always (i_Wr_Rst = '0' and i_Wr_En = '1' and r_Wr_Full = '1') ->
    --     next r_Wr_Bin = prev(r_Wr_Bin);
    -- psl c_full : cover {r_Wr_Full = '1'};
    -- psl c_ovf  : cover {r_Wr_Overflow = '1'};
  end block b_Formal_Wr;

  b_Formal_Rd : block
  begin
    -- psl default clock is rising_edge(i_Rd_Clk);
    -- psl a_occ_max_r   : assert always (r_Wr_Bin - r_Rd_Bin) <= g_DEPTH;
    -- psl a_occ_full_r  : assert always (r_Wr_Bin - r_Rd_Bin) = g_DEPTH -> r_Wr_Full = '1';
    -- psl a_occ_empty_r : assert always (r_Wr_Bin - r_Rd_Bin) = 0 -> r_Rd_Empty = '1';
    -- psl a_not_empty_r : assert always r_Rd_Empty = '0' -> (r_Wr_Bin - r_Rd_Bin) /= 0;
    -- psl a_rd_gray_one : assert always i_Rd_Rst = '1' or prev(i_Rd_Rst) = '1' or
    --     (((r_Rd_Gray xor prev(r_Rd_Gray)) and
    --       ((r_Rd_Gray xor prev(r_Rd_Gray)) - 1)) = 0);
    -- psl a_rd_bin_step : assert always i_Rd_Rst = '1' or prev(i_Rd_Rst) = '1' or
    --     r_Rd_Bin = prev(r_Rd_Bin) or r_Rd_Bin = prev(r_Rd_Bin) + 1;
    -- psl a_rd_gray_eq  : assert always r_Rd_Gray = f_Bin2Gray(r_Rd_Bin);
    -- psl a_no_rd_empty : assert always (i_Rd_Rst = '0' and i_Rd_En = '1' and r_Rd_Empty = '1') ->
    --     next r_Rd_Bin = prev(r_Rd_Bin);
  end block b_Formal_Rd;

end architecture RTL;

