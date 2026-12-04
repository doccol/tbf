--------------------------------------------------------------------------------
-- tb_tbf_apb.vhd
-- Self-check of the 32-bit APB master BFM (tbf_apb_pkg):
--   1. record_api - SETUP/ACCESS with zero-wait and 2-wait PREADY, byte-lane
--      pstrb merge, PPROT, and an expected PSLVERR.
--   2. flat_pins  - discrete-pin overloads driving an 8-bit paddr slave.
-- g_FAIL = 0 passes.
-- g_FAIL = 1 expects the wrong value at address 0 (TBF FAIL).
-- Addresses are bytes. The slave uses paddr(5 downto 2) as the word index.
-- Words 4..7 insert two ACCESS wait states. Word 15 returns PSLVERR.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_apb_pkg.all;

entity tb_tbf_apb is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_apb;

architecture RTL of tb_tbf_apb is

  type t_mem16 is array (0 to 15) of std_logic_vector(31 downto 0);

  signal w_Clk : std_logic := '0';

  -- Slave 1: record APB with wait states on words 4..7 and PSLVERR on word 15
  signal w_M2s1    : t_tbf_apb_m2s := c_tbf_apb_idle;
  signal w_S2m1    : t_tbf_apb_s2m := c_tbf_apb_s2m_idle;
  signal r_Mem1    : t_mem16 := (others => (others => '0'));
  signal r_Idx1    : natural range 0 to 15 := 0;
  signal r_Write1  : std_logic := '0';
  signal r_WData1  : std_logic_vector(31 downto 0) := (others => '0');
  signal r_Strb1   : std_logic_vector(3 downto 0) := (others => '0');
  signal r_Prot1   : std_logic_vector(2 downto 0) := (others => '0');
  signal r_Pending1 : std_logic := '0';
  signal r_Stall1  : natural range 0 to 3 := 0;

  -- Slave 2: flat-pin APB, zero wait, 8-bit address
  signal w_Paddr2   : std_logic_vector(7 downto 0) := (others => '0');
  signal w_Pprot2   : std_logic_vector(2 downto 0) := (others => '0');
  signal w_Psel2    : std_logic := '0';
  signal w_Penable2 : std_logic := '0';
  signal w_Pwrite2  : std_logic := '0';
  signal w_Pwdata2  : std_logic_vector(31 downto 0) := (others => '0');
  signal w_Pstrb2   : std_logic_vector(3 downto 0) := (others => '0');
  signal w_Pready2  : std_logic := '0';
  signal w_Prdata2  : std_logic_vector(31 downto 0) := (others => '0');
  signal w_Pslverr2 : std_logic := '0';
  signal r_Mem2     : t_mem16 := (others => (others => '0'));
  signal r_Idx2     : natural range 0 to 15 := 0;
  signal r_Write2   : std_logic := '0';
  signal r_WData2   : std_logic_vector(31 downto 0) := (others => '0');
  signal r_Strb2    : std_logic_vector(3 downto 0) := (others => '0');
  signal r_Prot2    : std_logic_vector(2 downto 0) := (others => '0');
  signal r_Pending2 : std_logic := '0';

begin

  tbf_clk_gen(w_Clk, 10 ns);
  tbf_watchdog(500 us);

  -- PREADY is driven in SETUP for a zero-wait beat so the master samples it
  -- on the first ACCESS edge. A non-zero stall holds PREADY low for that many
  -- ACCESS edges, then presents PREADY, PRDATA and PSLVERR one edge before
  -- the completing sample. The write commits on the completing edge.
  p_Slave1 : process (w_Clk)
    variable v_idx  : natural range 0 to 15;
    variable v_need : natural range 0 to 3;
    variable v_word : std_logic_vector(31 downto 0);
  begin
    if rising_edge(w_Clk) then
      if w_M2s1.psel = '0' then
        w_S2m1.pready  <= '0';
        w_S2m1.pslverr <= '0';
        r_Pending1     <= '0';
        r_Stall1       <= 0;
      elsif w_M2s1.penable = '0' then
        v_idx      := to_integer(unsigned(w_M2s1.paddr(5 downto 2)));
        r_Idx1     <= v_idx;
        r_Write1   <= w_M2s1.pwrite;
        r_WData1   <= w_M2s1.pwdata;
        r_Strb1    <= w_M2s1.pstrb;
        r_Prot1    <= w_M2s1.pprot;
        r_Pending1 <= '1';
        if v_idx >= 4 and v_idx <= 7 then
          v_need := 2;
        else
          v_need := 0;
        end if;
        r_Stall1 <= v_need;
        if v_need = 0 then
          w_S2m1.pready <= '1';
          w_S2m1.prdata <= r_Mem1(v_idx);
          if v_idx = 15 then
            w_S2m1.pslverr <= c_apb_resp_err;
          else
            w_S2m1.pslverr <= c_apb_resp_ok;
          end if;
        else
          w_S2m1.pready  <= '0';
          w_S2m1.pslverr <= c_apb_resp_ok;
        end if;
      elsif w_S2m1.pready = '1' then
        if r_Pending1 = '1' and r_Write1 = '1' then
          v_word := r_Mem1(r_Idx1);
          for b in 0 to 3 loop
            if r_Strb1(b) = '1' then
              v_word(8 * b + 7 downto 8 * b) := r_WData1(8 * b + 7 downto 8 * b);
            end if;
          end loop;
          r_Mem1(r_Idx1) <= v_word;
        end if;
        r_Pending1     <= '0';
        w_S2m1.pready  <= '0';
        w_S2m1.pslverr <= c_apb_resp_ok;
      elsif r_Stall1 > 1 then
        r_Stall1       <= r_Stall1 - 1;
        w_S2m1.pready  <= '0';
        w_S2m1.pslverr <= c_apb_resp_ok;
      else
        w_S2m1.pready <= '1';
        w_S2m1.prdata <= r_Mem1(r_Idx1);
        if r_Idx1 = 15 then
          w_S2m1.pslverr <= c_apb_resp_err;
        else
          w_S2m1.pslverr <= c_apb_resp_ok;
        end if;
        r_Stall1 <= 0;
      end if;
    end if;
  end process p_Slave1;

  p_Slave2 : process (w_Clk)
    variable v_idx  : natural range 0 to 15;
    variable v_word : std_logic_vector(31 downto 0);
  begin
    if rising_edge(w_Clk) then
      if w_Psel2 = '0' then
        w_Pready2  <= '0';
        w_Pslverr2 <= '0';
        r_Pending2 <= '0';
      elsif w_Penable2 = '0' then
        v_idx      := to_integer(unsigned(w_Paddr2(5 downto 2)));
        r_Idx2     <= v_idx;
        r_Write2   <= w_Pwrite2;
        r_WData2   <= w_Pwdata2;
        r_Strb2    <= w_Pstrb2;
        r_Prot2    <= w_Pprot2;
        r_Pending2 <= '1';
        w_Pready2  <= '1';
        w_Prdata2  <= r_Mem2(v_idx);
        w_Pslverr2 <= c_apb_resp_ok;
      elsif w_Pready2 = '1' then
        if r_Pending2 = '1' and r_Write2 = '1' then
          v_word := r_Mem2(r_Idx2);
          for b in 0 to 3 loop
            if r_Strb2(b) = '1' then
              v_word(8 * b + 7 downto 8 * b) := r_WData2(8 * b + 7 downto 8 * b);
            end if;
          end loop;
          r_Mem2(r_Idx2) <= v_word;
        end if;
        r_Pending2 <= '0';
        w_Pready2  <= '0';
        w_Pslverr2 <= c_apb_resp_ok;
      end if;
    end if;
  end process p_Slave2;

  p_Main : process
    variable v_Rd : std_logic_vector(31 downto 0);
  begin
    tbf_init("tb_tbf_apb");
    await_cycles(w_Clk, 2);

    if tbf_run("record_api") then
      tbf_apb_write(w_Clk, w_M2s1, w_S2m1, 16#00#, x"CAFEBABE", prot => "010", timeout => 16);
      check_eq(r_Prot1, std_logic_vector'("010"), "pprot");
      if g_FAIL = 1 then
        tbf_apb_expect(w_Clk, w_M2s1, w_S2m1, 16#00#, x"DEAD0000", what => "reg0", timeout => 16);
      else
        tbf_apb_expect(w_Clk, w_M2s1, w_S2m1, 16#00#, x"CAFEBABE", what => "reg0", timeout => 16);
      end if;

      -- Word 4 (addr 0x10) stalls PREADY for two ACCESS cycles.
      tbf_apb_write(w_Clk, w_M2s1, w_S2m1, 16#10#, x"11223344", timeout => 16);
      tbf_apb_write(w_Clk, w_M2s1, w_S2m1, 16#10#, x"AABBCCDD", strb => "1010", timeout => 16);
      tbf_apb_expect(w_Clk, w_M2s1, w_S2m1, 16#10#, x"AA22CC44", what => "wstrb merge", timeout => 16);

      tbf_apb_write(w_Clk, w_M2s1, w_S2m1, 16#04#, x"AABBCCDD", timeout => 16);
      tbf_apb_expect(
        w_Clk, w_M2s1, w_S2m1, 16#04#, x"00BB0000",
        mask => x"00FF0000", what => "masked", timeout => 16
      );

      tbf_apb_write(w_Clk, w_M2s1, w_S2m1, 16#20#, 16#55667788#, timeout => 16);
      tbf_apb_read(w_Clk, w_M2s1, w_S2m1, 16#20#, v_Rd, timeout => 16);
      check_eq(v_Rd, std_logic_vector'(x"55667788"), "readback");

      tbf_apb_write(
        w_Clk, w_M2s1, w_S2m1, 16#3C#, x"00000001",
        timeout => 16, exp_slverr => c_apb_resp_err
      );
      tbf_apb_read(
        w_Clk, w_M2s1, w_S2m1, 16#3C#, v_Rd,
        timeout => 16, exp_slverr => c_apb_resp_err
      );
      check_eq(v_Rd, std_logic_vector'(x"00000001"), "slverr readback");
    end if;

    if tbf_run("flat_pins") then
      tbf_apb_write(
        w_Clk,
        w_Paddr2, w_Pprot2, w_Psel2, w_Penable2, w_Pwrite2, w_Pwdata2, w_Pstrb2,
        w_Pready2, w_Pslverr2,
        16#08#, x"12345678", prot => "001", timeout => 16
      );
      check_eq(r_Prot2, std_logic_vector'("001"), "flat pprot");
      tbf_apb_write(
        w_Clk,
        w_Paddr2, w_Pprot2, w_Psel2, w_Penable2, w_Pwrite2, w_Pwdata2, w_Pstrb2,
        w_Pready2, w_Pslverr2,
        16#08#, x"0000FF00", strb => "0010", timeout => 16
      );
      tbf_apb_expect(
        w_Clk,
        w_Paddr2, w_Pprot2, w_Psel2, w_Penable2, w_Pwrite2, w_Pwdata2, w_Pstrb2,
        w_Pready2, w_Prdata2, w_Pslverr2,
        16#08#, x"1234FF78", what => "flat reg2", timeout => 16
      );
      tbf_apb_read(
        w_Clk,
        w_Paddr2, w_Pprot2, w_Psel2, w_Penable2, w_Pwrite2, w_Pwdata2, w_Pstrb2,
        w_Pready2, w_Prdata2, w_Pslverr2,
        16#08#, v_Rd, timeout => 16
      );
      check_eq(v_Rd, std_logic_vector'(x"1234FF78"), "flat readback");
    end if;

    tbf_finish;
  end process p_Main;

end architecture RTL;
