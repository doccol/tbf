--------------------------------------------------------------------------------
-- tb_tbf_sig.vhd
-- Wishbone BFM against dbg_sig_misr: ID/INFO, zlib CRC-32 window signatures
-- (100 xorshift32 beats, WIN = 8, flush of the partial window), the same
-- windows recomputed with tbf_sig_pkg, SKIP = 5, the first-N ring, and a
-- single-beat PERTURB that moves window 4 only.
-- Clock period is 10 ns. g_FAIL = 0 passes.
-- g_FAIL = 1 expects every window to match the unperturbed gold after the
-- beat-37 flip, so the run stops on TBF FAIL tb_tbf_sig.localize
-- sig window 4.
-- Run: lib/tbf/run.sh ghdl tb_tbf_sig
--      lib/tbf/run.sh ghdl tb_tbf_sig g_FAIL=1
-- Watchdog bound is 500 us.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_wb_pkg.all;

use work.tbf_sig_pkg.all;

entity tb_tbf_sig is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_sig;

architecture RTL of tb_tbf_sig is

  type t_slv32_arr is array (natural range <>) of std_logic_vector(31 downto 0);

  constant c_GOLD : t_slv32_arr(0 to 12) := (
    x"F4113246", x"6AF788AE", x"C17F957E", x"A5AC3365",
    x"89E1CEBA", x"DDC4A211", x"E9A53D47", x"D4C8FC94",
    x"48BC6938", x"E8E09EC4", x"0D2CA09F", x"3FCD3EAB",
    x"D29D2A69"
  );
  constant c_GOLD_TOTAL      : std_logic_vector(31 downto 0) := x"7683C0B1";
  constant c_GOLD_TOTAL_SKIP5 : std_logic_vector(31 downto 0) := x"8BB1F552";  -- window 8, skip 5, flush: 12 windows

  signal w_Clk   : std_logic := '0';
  signal w_Rst   : std_logic := '1';
  signal wb_m2s  : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal wb_s2m  : t_tbf_wb_s2m;
  signal w_Stb   : std_logic;
  signal r_En    : std_logic := '0';
  signal r_Probe : std_logic_vector(71 downto 0) := (others => '0');
  signal w_Sig   : std_logic_vector(31 downto 0);
  signal w_Win   : std_logic;

  function f_xs (x : unsigned(31 downto 0)) return unsigned is
    variable v : unsigned(31 downto 0);
  begin
    v := x;
    v := v xor (v sll 13);
    v := v xor (v srl 17);
    v := v xor (v sll 5);
    return v;
  end function f_xs;

  -- Beat n of the seed-1 xorshift32 stream. 72 bits: x3(7:0) & x2 & x.
  function f_probe (n : natural) return std_logic_vector is
    variable acc : unsigned(31 downto 0) := to_unsigned(1, 32);
    variable x   : unsigned(31 downto 0);
    variable x2  : unsigned(31 downto 0);
    variable x3  : unsigned(31 downto 0);
  begin
    for i in 0 to n loop
      x   := f_xs(acc);
      x2  := f_xs(x);
      x3  := f_xs(x2);
      acc := x3;
    end loop;
    return std_logic_vector(x3(7 downto 0)) & std_logic_vector(x2) & std_logic_vector(x);
  end function f_probe;

  function f_hex8 (v : std_logic_vector(31 downto 0)) return string is
    constant c_DIG : string := "0123456789ABCDEF";
    variable s : string(1 to 8);
    variable n : integer;
  begin
    for i in 0 to 7 loop
      n := to_integer(unsigned(v(31 - 4 * i downto 28 - 4 * i)));
      s(i + 1) := c_DIG(n + 1);
    end loop;
    return s;
  end function f_hex8;

begin

  tbf_clk_gen(w_Clk, 10 ns);

  tbf_watchdog(500 us);

  w_Stb <= wb_m2s.stb and wb_m2s.cyc;

  -- Purpose: dbg_sig_misr on the tbf Wishbone records. Address is the low byte.
  u_Sig : entity work.dbg_sig_misr
    generic map (
      g_PROBE_W => 72,
      g_WIN     => 8,
      g_N_LOG2  => 4,
      g_ARM     => false
    )
    port map (
      i_Clk   => w_Clk,
      i_Rst   => w_Rst,
      i_En    => r_En,
      i_Probe => r_Probe,
      i_Stb   => w_Stb,
      i_We    => wb_m2s.we,
      i_Addr  => wb_m2s.addr(7 downto 0),
      i_WData => wb_m2s.wdata,
      o_RData => wb_s2m.rdata,
      o_Ack   => wb_s2m.ack,
      o_Sig   => w_Sig,
      o_Win   => w_Win
    );

  -- Purpose: Register checks, golden windows, package model, skip, ring, perturb.
  p_Main : process

    procedure play (n : natural) is
    begin
      for beat in 0 to n - 1 loop
        wait until rising_edge(w_Clk);
        r_Probe <= f_probe(beat);
        r_En    <= '1';
        if beat >= 20 then
          wait until rising_edge(w_Clk);
          r_En <= '0';
          wait until rising_edge(w_Clk);
        end if;
      end loop;
      wait until rising_edge(w_Clk);
      r_En <= '0';
      for i in 1 to 5 loop
        wait until rising_edge(w_Clk);
      end loop;
    end procedure play;

    procedure prep (win : natural; skip : natural; pert : std_logic_vector(31 downto 0)) is
    begin
      tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#04#, x"00000002");
      tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#08#, std_logic_vector(to_unsigned(win, 32)));
      tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#0C#, std_logic_vector(to_unsigned(skip, 32)));
      tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#24#, pert);
      tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#04#, x"00000001");
    end procedure prep;

    variable v_Data  : std_logic_vector(31 downto 0);
    variable v_Crc   : std_logic_vector(31 downto 0);
    variable v_In    : integer;
    variable v_K     : integer;
    variable v_Bad   : integer;
    variable v_First : integer;
    variable v_Sig   : std_logic_vector(31 downto 0);
  begin
    tbf_init("tb_tbf_sig");
    tbf_reset(w_Rst, w_Clk, 5);
    await_cycles(w_Clk, 1);

    tbf_test("id_info");
    tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#00#, v_Data);
    check_eq(v_Data, x"DB61C600", "ID");
    tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#28#, v_Data);
    check_eq(v_Data, x"00090010", "INFO");

    tbf_test("golden_windows");
    prep(8, 0, x"00000000");
    play(100);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#04#, x"00000004");
    await_cycles(w_Clk, 3);
    tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#10#, v_Data);
    check_eq(v_Data, x"00000064", "BEATS");
    tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#14#, v_Data);
    check_eq(v_Data, x"0000000D", "COUNT");
    tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#18#, v_Data);
    check_eq(v_Data, c_GOLD_TOTAL, "TOTAL");
    for k in 0 to 12 loop
      tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#1C#, std_logic_vector(to_unsigned(k, 32)));
      tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#20#, v_Data);
      report "SIGWIN " & integer'image(k) & " " & f_hex8(v_Data);
      check_eq(v_Data, c_GOLD(k), "window " & integer'image(k));
    end loop;

    tbf_test("pkg_model");
    v_Crc := c_SIG_INIT;
    v_In  := 0;
    v_K   := 0;
    for beat in 0 to 99 loop
      v_Crc := sig_fold(v_Crc, f_probe(beat), 9);
      v_In  := v_In + 1;
      if v_In = 8 then
        check_eq(sig_final(v_Crc), c_GOLD(v_K), "pkg window " & integer'image(v_K));
        v_Crc := c_SIG_INIT;
        v_In  := 0;
        v_K   := v_K + 1;
      end if;
    end loop;
    check_eq(v_In, 4, "pkg partial beats");
    check_eq(sig_final(v_Crc), c_GOLD(12), "pkg window 12");

    tbf_test("skip");
    prep(8, 5, x"00000000");
    play(100);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#04#, x"00000004");
    await_cycles(w_Clk, 3);
    tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#10#, v_Data);
    check_eq(v_Data, x"00000064", "BEATS");
    tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#14#, v_Data);
    check_eq(v_Data, x"0000000C", "COUNT");
    tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#18#, v_Data);
    check_eq(v_Data, c_GOLD_TOTAL_SKIP5, "TOTAL");

    tbf_test("ring_first_n");
    prep(1, 0, x"00000000");
    play(100);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#04#, x"00000004");
    await_cycles(w_Clk, 3);
    tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#14#, v_Data);
    check_eq(v_Data, x"00000064", "COUNT");
    for k in 0 to 15 loop
      v_Sig := sig_final(sig_fold(c_SIG_INIT, f_probe(k), 9));
      tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#1C#, std_logic_vector(to_unsigned(k, 32)));
      tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#20#, v_Data);
      check_eq(v_Data, v_Sig, "ring " & integer'image(k));
    end loop;

    tbf_test("localize");
    prep(8, 0, x"80000025");
    play(100);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#04#, x"00000004");
    await_cycles(w_Clk, 3);
    tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#24#, x"00000000");
    v_Bad   := 0;
    v_First := -1;
    for k in 0 to 12 loop
      tbf_wb_write(w_Clk, wb_m2s, wb_s2m, 16#1C#, std_logic_vector(to_unsigned(k, 32)));
      tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#20#, v_Data);
      if g_FAIL = 1 then
        check_eq(v_Data, c_GOLD(k), "sig window " & integer'image(k));
      else
        if v_Data /= c_GOLD(k) then
          v_Bad := v_Bad + 1;
          if v_First < 0 then
            v_First := k;
          end if;
        end if;
      end if;
    end loop;
    if g_FAIL = 0 then
      check_eq(v_First, 4, "first divergent window");
      check_eq(v_Bad, 1, "divergent windows");
      tbf_wb_read(w_Clk, wb_m2s, wb_s2m, 16#18#, v_Data);
      check_eq(v_Data /= c_GOLD_TOTAL, true, "TOTAL changed");
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
