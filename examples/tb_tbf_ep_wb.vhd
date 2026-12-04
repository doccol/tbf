--------------------------------------------------------------------------------
-- tb_tbf_ep_wb.vhd
-- Wishbone endpoint: 16-word slave, ack after 1..3 cycles, address 0xF0 never
-- acks. Commands on endpoint "wb0".
-- g_FAIL = 1: expect mismatch.
-- g_FAIL = 2: read of the non-acking address (BFM ack timeout).
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_ep_pkg.all;
use tbf.tbf_wb_pkg.all;
use tbf.tbf_ep_wb_pkg.all;

entity tb_tbf_ep_wb is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_ep_wb;

architecture sim of tb_tbf_ep_wb is
  signal clk : std_logic := '0';
  signal m2s : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal s2m : t_tbf_wb_s2m := c_tbf_wb_s2m_idle;
  type t_mem is array (0 to 15) of std_logic_vector(31 downto 0);
  signal mem : t_mem := (others => (others => '0'));
begin

  p_Clk : tbf_clk_gen(clk, 10 ns);

  ep : tbf_ep_wb("wb0", clk, m2s, s2m, tbf_ep_done_sig, 64);

  -- Registered ack. Latency is 1, 2 or 3 cycles from the word index.
  -- Address 0xF0 is a hole and never acks.
  p_Slv : process (clk)
    variable v_wait : natural := 0;
    variable v_need : natural := 1;
    variable v_idx  : integer := 0;
    variable v_hole : boolean;
  begin
    if rising_edge(clk) then
      s2m.ack <= '0';
      if m2s.cyc = '1' and m2s.stb = '1' and s2m.ack = '0' then
        v_hole := m2s.addr = x"000000F0";
        v_idx := to_integer(unsigned(m2s.addr(5 downto 2)));
        if v_wait = 0 then
          v_need := (v_idx mod 3) + 1;
        end if;
        if v_hole then
          v_wait := v_wait + 1;
        elsif v_wait + 1 >= v_need then
          if m2s.we = '1' and v_idx >= 0 and v_idx < 16 then
            mem(v_idx) <= m2s.wdata;
          end if;
          if v_idx >= 0 and v_idx < 16 then
            s2m.rdata <= mem(v_idx);
          end if;
          s2m.ack <= '1';
          v_wait := 0;
        else
          v_wait := v_wait + 1;
        end if;
      else
        v_wait := 0;
      end if;
    end if;
  end process p_Slv;

  p_Main : process
    variable t : time;
    variable src, kind : string(1 to 24);
    variable value : integer;
  begin
    tbf_init("tb_tbf_ep_wb");
    tbf_test("wb");
    tbf_evt_clear;
    tbf_ep_clear_all;

    if g_FAIL = 1 then
      tbf_ep_cmd("wb0", "write 0 42");
      tbf_ep_cmd("wb0", "expect 0 99");
    elsif g_FAIL = 2 then
      tbf_ep_cmd("wb0", "read 0xF0");
    else
      tbf_ep_cmd("wb0", "write 0 0x11");
      tbf_ep_cmd("wb0", "read 0");
      tbf_ep_cmd("wb0", "expect 0 0x11");
      tbf_ep_cmd("wb0", "write 4 447 15");
      tbf_ep_cmd("wb0", "expect 4 0xB0 0xF0");
      tbf_ep_cmd("wb0", "wait 3");
      tbf_ep_cmd("wb0", "burst_w 8 0000000A0000000B");
      tbf_ep_cmd("wb0", "burst_r 8 2");
    end if;

    tbf_ep_wait_idle("wb0", 20 us);

    if g_FAIL = 0 then
      tbf_evt_expect_seq(
        "wb0.write, wb0.read, wb0.read, wb0.write, wb0.read, wb0.write, wb0.write, wb0.read, wb0.read",
        20 us);
      tbf_evt_get(0, t, src, kind, value);
      check_eq(value, 16#11#, "evt_write0");
      tbf_evt_get(1, t, src, kind, value);
      check_eq(value, 16#11#, "evt_read0");
      tbf_evt_get(3, t, src, kind, value);
      check_eq(value, 447, "evt_write_mask");
      tbf_evt_get(4, t, src, kind, value);
      check_eq(value, 447, "evt_expect_mask");
      tbf_evt_get(5, t, src, kind, value);
      check_eq(value, 10, "evt_bw0");
      tbf_evt_get(6, t, src, kind, value);
      check_eq(value, 11, "evt_bw1");
      tbf_evt_get(7, t, src, kind, value);
      check_eq(value, 10, "evt_br0");
      tbf_evt_get(8, t, src, kind, value);
      check_eq(value, 11, "evt_br1");
      check_eq(tbf_evt_count, 9, "evt_count");
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
