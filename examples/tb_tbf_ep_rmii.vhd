--------------------------------------------------------------------------------
-- tb_tbf_ep_rmii.vhd
-- Loopback of tbf_ep_rmii_tx into tbf_ep_rmii_rx (50 MHz, 48-dibit IPG).
-- g_FAIL = 1: expect a payload that was not sent.
-- g_FAIL = 2: expect times out because nothing is sent.
-- g_FAIL = 3: expect_none while a frame is on the wire.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_ep_pkg.all;
use tbf.tbf_ep_rmii_pkg.all;

entity tb_tbf_ep_rmii is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_ep_rmii;

architecture sim of tb_tbf_ep_rmii is
  signal clk    : std_logic := '0';
  signal rxd    : std_logic_vector(1 downto 0) := "00";
  signal crs_dv : std_logic := '0';
  signal txd    : std_logic_vector(1 downto 0) := "00";
  signal tx_en  : std_logic := '0';
begin

  p_Clk : tbf_clk_gen(clk, 20 ns);

  -- Drive is committed 1 ns after the edge; the receiver samples on the edge,
  -- so it sees the previous dibit. The concurrent assign is the loopback wire.
  txd   <= rxd;
  tx_en <= crs_dv;

  p_Tx : tbf_ep_rmii_tx("phy_tx", clk, rxd, crs_dv, tbf_ep_done_sig, 48);
  p_Rx : tbf_ep_rmii_rx("phy_rx", clk, txd, tx_en, tbf_ep_done_sig);

  p_Main : process
    variable ev_t : time;
    variable ev_src, ev_kind : string(1 to 24);
    variable ev_val : integer;
  begin
    tbf_init("tb_tbf_ep_rmii");
    tbf_test("rmii");
    tbf_evt_clear;
    tbf_ep_clear_all;

    if g_FAIL = 1 then
      tbf_ep_cmd("phy_tx", "tx 0102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f202122232425262728292a2b2c2d2e2f303132333435363738393a3b");
      tbf_ep_cmd("phy_rx", "expect 00 20000");
    elsif g_FAIL = 2 then
      tbf_ep_cmd("phy_rx", "expect 0102 1000");
    elsif g_FAIL = 3 then
      tbf_ep_cmd("phy_tx", "tx 0102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f202122232425262728292a2b2c2d2e2f303132333435363738393a3b");
      tbf_ep_cmd("phy_rx", "expect_none 20000");
    else
      -- 60-byte payload (legal Ethernet length, no pad in the endpoint).
      tbf_ep_cmd("phy_tx", "tx 0102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f202122232425262728292a2b2c2d2e2f303132333435363738393a3b");
      tbf_ep_cmd("phy_rx", "expect 0102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f202122232425262728292a2b2c2d2e2f303132333435363738393a3b 20000");
      tbf_ep_cmd("phy_tx", "tx_bad_crc aabb");
      tbf_ep_wait_all_idle(50 us);
      tbf_ep_cmd("phy_rx", "flush");
      tbf_ep_cmd("phy_tx", "gap 16");
      tbf_ep_cmd("phy_rx", "expect_none 2000");
    end if;

    tbf_ep_wait_all_idle(50 us);

    if g_FAIL = 0 then
      -- tx sfd, rx sfd, tx frame, rx frame, then the same for the bad-CRC
      -- frame plus rx crc_err.
      check_eq(tbf_evt_count, 9, "evt_count");
      tbf_evt_get(0, ev_t, ev_src, ev_kind, ev_val);
      check_eq(ev_val, 0, "evt0_sfd");
      tbf_evt_get(2, ev_t, ev_src, ev_kind, ev_val);
      check_eq(ev_val, 59, "evt2_tx_len");
      tbf_evt_get(7, ev_t, ev_src, ev_kind, ev_val);
      check_eq(ev_val, 2, "evt7_crc_err");
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
