--------------------------------------------------------------------------------
-- tb_tbf_ep.vhd
-- Endpoint contract (tbf_ep_pkg): command FIFO per endpoint, token/int/bytes
-- parsing, busy/idle, wait_idle with a tiny endpoint process, clear_all.
-- g_FAIL = 1: the endpoint never finishes, wait_idle times out.
-- g_FAIL = 2: a command carries a bad hex token.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_ep_pkg.all;

entity tb_tbf_ep is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_ep;

architecture sim of tb_tbf_ep is
  signal clk : std_logic := '0';
  signal done_count : natural := 0;
begin

  p_Clk : tbf_clk_gen(clk, 10 ns);

  -- Minimal endpoint "dev": each "work <n>" command takes n clocks and posts dev.done.
  p_Dev : process
    variable n : integer;
  begin
    loop
      wait until rising_edge(clk);
      if tbf_ep_pending("dev") > 0 then
        tbf_ep_busy("dev", true);
        n := tbf_ep_int(tbf_ep_take("dev"), 1);
        for k in 1 to n loop
          wait until rising_edge(clk);
        end loop;
        if g_FAIL = 1 then
          wait;
        end if;
        tbf_ep_post("dev", "done", n);
        done_count <= done_count + 1;
        tbf_ep_busy("dev", false);
      end if;
    end loop;
  end process p_Dev;

  p_Main : process
    variable t : time;
    variable src, kind : string(1 to 24);
    variable value : integer;
  begin
    tbf_init("tb_tbf_ep");
    tbf_test("ep");
    tbf_evt_clear;
    tbf_ep_clear_all;

    -- parsing
    check_eq(tbf_ep_token("tx  0xDEAD   beef", 0), "tx", "tok0");
    check_eq(tbf_ep_token("tx  0xDEAD   beef", 2), "beef", "tok2");
    check_eq(tbf_ep_token("tx 1", 5), "", "tok_absent");
    check_eq(tbf_ep_int("op 42", 1), 42, "int_dec");
    check_eq(tbf_ep_int("op -7", 1), -7, "int_neg");
    check_eq(tbf_ep_int("op 0x1F", 1), 31, "int_hex");
    check_eq(tbf_ep_int("op", 1, 9), 9, "int_default");
    check_eq(tbf_ep_bytes("tx a1b2c3", 1), x"a1b2c3", "bytes");
    check_eq(tbf_ep_hex(x"00ff7A"), "00ff7a", "hex");

    -- FIFO order, pending, take on empty
    check_true(tbf_ep_is_idle("q"), "idle_empty");
    tbf_ep_cmd("q", "first 1");
    tbf_ep_cmd("q", "second 2");
    check_eq(tbf_ep_pending("q"), 2, "pending2");
    check_false(tbf_ep_is_idle("q"), "not_idle_pending");
    check_eq(tbf_ep_take("q"), "first 1", "take1");
    check_eq(tbf_ep_take("q"), "second 2", "take2");
    check_eq(tbf_ep_take("q"), "", "take_empty");
    tbf_ep_busy("q", true);
    check_false(tbf_ep_is_idle("q"), "busy_not_idle");
    check_false(tbf_ep_all_idle, "all_not_idle");
    tbf_ep_busy("q", false);
    check_true(tbf_ep_all_idle, "all_idle");

    -- long endpoint names are truncated to the same slot
    tbf_ep_cmd("abcdefghijklmnopqrstuvwxyz", "x");
    check_eq(tbf_ep_pending("abcdefghijklmnopqrstuvwx"), 1, "name_trunc");
    tbf_ep_clear_all;
    check_eq(tbf_ep_pending("abcdefghijklmnopqrstuvwx"), 0, "cleared");

    if g_FAIL = 2 then
      check_eq(tbf_ep_bytes("tx zz", 1), x"00", "bad_hex");
    end if;

    -- a real endpoint process: three commands run back to back
    tbf_ep_cmd("dev", "work 3");
    tbf_ep_cmd("dev", "work 5");
    tbf_ep_cmd("dev", "work 2");
    check_false(tbf_ep_is_idle("dev"), "dev_busy");
    tbf_ep_wait_idle("dev", 2 us);
    check_true(tbf_ep_is_idle("dev"), "dev_idle");
    check_eq(done_count, 3, "dev_done");
    tbf_evt_get(0, t, src, kind, value);
    check_eq(value, 3, "evt0");
    tbf_evt_get(2, t, src, kind, value);
    check_eq(value, 2, "evt2");
    tbf_evt_expect_seq("dev.done, dev.done, dev.done", 2 us);

    tbf_ep_wait_all_idle(1 us);
    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
