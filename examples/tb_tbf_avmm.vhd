--------------------------------------------------------------------------------
-- tb_tbf_avmm.vhd
-- Self-check of the 32-bit Avalon-MM master BFM (tbf_avmm_pkg):
--   1. record_api - readLatency 0 with zero-wait and 2-edge waitrequest,
--      byte-lane byteenable merge, and an expected SLAVEERROR response.
--   2. flat_pins  - discrete-pin overloads driving an 8-bit address slave.
-- g_FAIL = 0 passes.
-- g_FAIL = 1 expects the wrong value at address 0 (TBF FAIL).
-- Addresses are bytes. The slave uses address(5 downto 2) as the word index.
-- Words 4..7 hold waitrequest high for two rising edges, then accept on the
-- next rising edge. Word 15 returns response SLAVEERROR. readdata is the
-- addressed word, valid on the accepting edge.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_avmm_pkg.all;

entity tb_tbf_avmm is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_avmm;

architecture RTL of tb_tbf_avmm is

  type t_mem16 is array (0 to 15) of std_logic_vector(31 downto 0);

  signal w_Clk : std_logic := '0';

  -- Slave 1: record Avalon-MM. Words 4..7 stall waitrequest for two rising
  -- edges. Word 15 returns SLAVEERROR. readdata and response are
  -- combinational so they are stable on the accepting edge (readLatency 0).
  signal w_M2s1   : t_tbf_avmm_m2s := c_tbf_avmm_idle;
  signal w_S2m1   : t_tbf_avmm_s2m := c_tbf_avmm_s2m_idle;
  signal r_Mem1   : t_mem16 := (others => (others => '0'));
  signal r_Armed1 : std_logic := '0';
  signal r_Left1  : natural range 0 to 3 := 0;

  -- Slave 2: flat-pin Avalon-MM, zero wait, 8-bit address
  signal w_Addr2  : std_logic_vector(7 downto 0) := (others => '0');
  signal w_Be2    : std_logic_vector(3 downto 0) := (others => '0');
  signal w_Read2  : std_logic := '0';
  signal w_Write2 : std_logic := '0';
  signal w_Wdata2 : std_logic_vector(31 downto 0) := (others => '0');
  signal w_Wait2  : std_logic := '0';
  signal w_Rdata2 : std_logic_vector(31 downto 0) := (others => '0');
  signal w_Resp2  : std_logic_vector(1 downto 0) := c_avmm_resp_okay;
  signal r_Mem2   : t_mem16 := (others => (others => '0'));

begin

  tbf_clk_gen(w_Clk, 10 ns);
  tbf_watchdog(500 us);

  -- waitrequest is combinational so a slow address stalls the first sample.
  -- r_Left1 > 0 keeps it high for the remaining stall edges. Once the stall
  -- is armed and the count has expired, waitrequest falls and the next
  -- rising edge accepts. A zero-wait address accepts on the first edge.
  p_Comb1 : process (w_M2s1, r_Mem1, r_Armed1, r_Left1)
    variable v_idx  : natural range 0 to 15;
    variable v_slow : boolean;
  begin
    v_idx  := to_integer(unsigned(w_M2s1.address(5 downto 2)));
    v_slow := v_idx >= 4 and v_idx <= 7;
    w_S2m1.readdata <= r_Mem1(v_idx);
    if v_idx = 15 then
      w_S2m1.response <= c_avmm_resp_slverr;
    else
      w_S2m1.response <= c_avmm_resp_okay;
    end if;
    if w_M2s1.read = '0' and w_M2s1.write = '0' then
      w_S2m1.waitrequest <= '0';
    elsif r_Left1 > 0 then
      w_S2m1.waitrequest <= '1';
    elsif r_Armed1 = '0' and v_slow then
      w_S2m1.waitrequest <= '1';
    else
      w_S2m1.waitrequest <= '0';
    end if;
  end process p_Comb1;

  p_Slave1 : process (w_Clk)
    variable v_idx  : natural range 0 to 15;
    variable v_word : std_logic_vector(31 downto 0);
  begin
    if rising_edge(w_Clk) then
      if w_M2s1.read = '0' and w_M2s1.write = '0' then
        r_Armed1 <= '0';
        r_Left1  <= 0;
      elsif w_S2m1.waitrequest = '1' then
        if r_Armed1 = '0' then
          r_Armed1 <= '1';
          r_Left1  <= 1;
        elsif r_Left1 > 0 then
          r_Left1 <= r_Left1 - 1;
        end if;
      else
        if w_M2s1.write = '1' then
          v_idx  := to_integer(unsigned(w_M2s1.address(5 downto 2)));
          v_word := r_Mem1(v_idx);
          for b in 0 to 3 loop
            if w_M2s1.byteenable(b) = '1' then
              v_word(8 * b + 7 downto 8 * b) := w_M2s1.writedata(8 * b + 7 downto 8 * b);
            end if;
          end loop;
          r_Mem1(v_idx) <= v_word;
        end if;
        r_Armed1 <= '0';
        r_Left1  <= 0;
      end if;
    end if;
  end process p_Slave1;

  w_Wait2 <= '0';
  w_Resp2 <= c_avmm_resp_okay;
  w_Rdata2 <= r_Mem2(to_integer(unsigned(w_Addr2(5 downto 2))));

  p_Slave2 : process (w_Clk)
    variable v_idx  : natural range 0 to 15;
    variable v_word : std_logic_vector(31 downto 0);
  begin
    if rising_edge(w_Clk) then
      if w_Write2 = '1' and w_Wait2 = '0' then
        v_idx  := to_integer(unsigned(w_Addr2(5 downto 2)));
        v_word := r_Mem2(v_idx);
        for b in 0 to 3 loop
          if w_Be2(b) = '1' then
            v_word(8 * b + 7 downto 8 * b) := w_Wdata2(8 * b + 7 downto 8 * b);
          end if;
        end loop;
        r_Mem2(v_idx) <= v_word;
      end if;
    end if;
  end process p_Slave2;

  p_Main : process
    variable v_Rd : std_logic_vector(31 downto 0);
  begin
    tbf_init("tb_tbf_avmm");
    await_cycles(w_Clk, 2);

    if tbf_run("record_api") then
      tbf_avmm_write(w_Clk, w_M2s1, w_S2m1, 16#00#, x"CAFEBABE", timeout => 16);
      if g_FAIL = 1 then
        tbf_avmm_expect(w_Clk, w_M2s1, w_S2m1, 16#00#, x"DEAD0000", what => "reg0", timeout => 16);
      else
        tbf_avmm_expect(w_Clk, w_M2s1, w_S2m1, 16#00#, x"CAFEBABE", what => "reg0", timeout => 16);
      end if;

      -- Word 4 (addr 0x10) holds waitrequest high for two rising edges.
      tbf_avmm_write(w_Clk, w_M2s1, w_S2m1, 16#10#, x"11223344", timeout => 16);
      tbf_avmm_write(w_Clk, w_M2s1, w_S2m1, 16#10#, x"AABBCCDD", byteenable => "1010", timeout => 16);
      tbf_avmm_expect(w_Clk, w_M2s1, w_S2m1, 16#10#, x"AA22CC44", what => "byteenable merge", timeout => 16);

      tbf_avmm_write(w_Clk, w_M2s1, w_S2m1, 16#04#, x"AABBCCDD", timeout => 16);
      tbf_avmm_expect(
        w_Clk, w_M2s1, w_S2m1, 16#04#, x"00BB0000",
        mask => x"00FF0000", what => "masked", timeout => 16
      );

      tbf_avmm_write(w_Clk, w_M2s1, w_S2m1, 16#20#, 16#55667788#, timeout => 16);
      tbf_avmm_read(w_Clk, w_M2s1, w_S2m1, 16#20#, v_Rd, timeout => 16);
      check_eq(v_Rd, std_logic_vector'(x"55667788"), "readback");

      tbf_avmm_write(
        w_Clk, w_M2s1, w_S2m1, 16#3C#, x"00000001",
        timeout => 16, exp_resp => c_avmm_resp_slverr
      );
      tbf_avmm_read(
        w_Clk, w_M2s1, w_S2m1, 16#3C#, v_Rd,
        timeout => 16, exp_resp => c_avmm_resp_slverr
      );
      check_eq(v_Rd, std_logic_vector'(x"00000001"), "slverr readback");
    end if;

    if tbf_run("flat_pins") then
      tbf_avmm_write(
        w_Clk,
        w_Addr2, w_Be2, w_Read2, w_Write2, w_Wdata2,
        w_Wait2, w_Resp2,
        16#08#, x"12345678", timeout => 16
      );
      tbf_avmm_write(
        w_Clk,
        w_Addr2, w_Be2, w_Read2, w_Write2, w_Wdata2,
        w_Wait2, w_Resp2,
        16#08#, x"0000FF00", be => "0010", timeout => 16
      );
      tbf_avmm_expect(
        w_Clk,
        w_Addr2, w_Be2, w_Read2, w_Write2, w_Wdata2,
        w_Wait2, w_Rdata2, w_Resp2,
        16#08#, x"1234FF78", what => "flat reg2", timeout => 16
      );
      tbf_avmm_read(
        w_Clk,
        w_Addr2, w_Be2, w_Read2, w_Write2, w_Wdata2,
        w_Wait2, w_Rdata2, w_Resp2,
        16#08#, v_Rd, timeout => 16
      );
      check_eq(v_Rd, std_logic_vector'(x"1234FF78"), "flat readback");
    end if;

    tbf_finish;
  end process p_Main;

end architecture RTL;
