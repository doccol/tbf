--------------------------------------------------------------------------------
-- tb_tbf_blob.vhd
-- 1518-byte frame through the portable blob arena, a file-of-character
-- save/load, and PHY-side RMII loopback addressed as blob:<id>. Also writes
-- tbf_events.jsonl with blob_id set on the frame events.
-- g_FAIL = 1: expect an unknown blob id (tbf_fail on the endpoint).
-- g_FAIL = 2: tbf_blob_load of a missing file.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_hal_pkg.all;
use tbf.tbf_blob_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_ep_pkg.all;
use tbf.tbf_ep_rmii_pkg.all;

entity tb_tbf_blob is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_blob;

architecture sim of tb_tbf_blob is
  signal clk    : std_logic := '0';
  signal rxd    : std_logic_vector(1 downto 0) := "00";
  signal crs_dv : std_logic := '0';
  signal txd    : std_logic_vector(1 downto 0) := "00";
  signal tx_en  : std_logic := '0';
begin

  p_Clk : tbf_clk_gen(clk, 20 ns);
  txd   <= rxd;
  tx_en <= crs_dv;

  p_Tx : tbf_ep_rmii_tx("phy_tx", clk, rxd, crs_dv, tbf_ep_done_sig, 48);
  p_Rx : tbf_ep_rmii_rx("phy_rx", clk, txd, tx_en, tbf_ep_done_sig);

  p_Main : process
    constant c_len : natural := 1518;
    variable frame : t_tbf_u8(0 to c_len - 1);
    variable back  : t_tbf_u8(0 to c_len - 1);
    variable id    : integer;
    variable id2   : integer;
    variable n     : natural;
    variable st    : integer;
    variable ev_t  : time;
    variable ev_src, ev_kind : string(1 to 24);
    variable ev_val, ev_blob : integer;
    variable idx   : natural;
    variable found : boolean;
  begin
    tbf_init("tb_tbf_blob");
    tbf_test("blob");
    tbf_evt_clear;
    tbf_blob_clear;
    tbf_ep_clear_all;

    for i in 0 to c_len - 1 loop
      frame(i) := i rem 256;
    end loop;

    if g_FAIL = 1 then
      tbf_ep_cmd("phy_rx", "expect blob:99 1000");
      tbf_ep_wait_all_idle(50 us);
    elsif g_FAIL = 2 then
      id := tbf_blob_load("blob_missing.bin");
    else
      id := tbf_blob_put(frame);
      check_true(id > 0, "put id");
      check_eq(tbf_blob_len(id), c_len, "len");
      tbf_blob_get(id, back, n, st);
      check_eq(st, TBF_HAL_OK, "get");
      check_eq(n, c_len, "get n");
      for i in 0 to c_len - 1 loop
        if back(i) /= frame(i) then
          tbf_fail("blob byte " & tbf_str(i));
          exit;
        end if;
      end loop;

      tbf_blob_save(id, "frame_1518.bin");
      id2 := tbf_blob_load("frame_1518.bin");
      check_true(id2 /= id, "load new id");
      check_eq(tbf_blob_len(id2), c_len, "load len");
      back := (others => 0);
      tbf_blob_get(id2, back, n, st);
      check_eq(st, TBF_HAL_OK, "load get");
      for i in 0 to c_len - 1 loop
        if back(i) /= frame(i) then
          tbf_fail("file byte " & tbf_str(i));
          exit;
        end if;
      end loop;

      tbf_ep_cmd("phy_tx", "tx blob:" & tbf_str(id));
      tbf_ep_cmd("phy_rx", "expect blob:" & tbf_str(id2) & " 500000");
      tbf_ep_wait_all_idle(1 ms);

      tbf_evt_dump_jsonl;
      -- tx sfd, rx sfd, tx frame, rx frame (same order as tb_tbf_ep_rmii)
      check_eq(tbf_evt_count, 4, "evt_count");
      tbf_evt_find("phy_tx", "frame", 0, idx, found);
      check_true(found, "tx frame evt");
      tbf_evt_get(idx, ev_t, ev_src, ev_kind, ev_val, ev_blob);
      check_eq(ev_val, c_len, "tx len");
      check_true(ev_blob > 0, "tx blob_id");
      check_eq(tbf_blob_len(ev_blob), c_len, "tx blob len");
      tbf_evt_find("phy_rx", "frame", 0, idx, found);
      check_true(found, "rx frame evt");
      tbf_evt_get(idx, ev_t, ev_src, ev_kind, ev_val, ev_blob);
      check_eq(ev_val, c_len, "rx len");
      check_true(ev_blob > 0, "rx blob_id");
      back := (others => 0);
      tbf_blob_get(ev_blob, back, n, st);
      check_eq(st, TBF_HAL_OK, "rx blob get");
      for i in 0 to c_len - 1 loop
        if back(i) /= frame(i) then
          tbf_fail("rx byte " & tbf_str(i));
          exit;
        end if;
      end loop;
    end if;

    tbf_finish;
    wait;
  end process;

end architecture sim;
