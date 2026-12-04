--------------------------------------------------------------------------------
-- tb_tbf_evt.vhd
-- Event log: known timestamps (one past 2.2 s), order, delta, wildcard find,
-- a 5000-post wrap of the 4096 ring (904 dropped), and clear.
-- g_FAIL = 1: expect_seq names a missing item on the TBF FAIL line.
-- g_FAIL = 2: get outside the retained window fails.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;

entity tb_tbf_evt is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_evt;

architecture sim of tb_tbf_evt is
begin

  p_Main : process
    variable t     : time;
    variable src   : string(1 to 24);
    variable kind  : string(1 to 24);
    variable value : integer;
    variable idx   : natural;
    variable found : boolean;
    variable npost : natural;
  begin
    tbf_init("tb_tbf_evt");
    tbf_test("evt");
    tbf_evt_clear;

    if g_FAIL = 1 then
      tbf_evt_post("mon", "start", 1);
      tbf_evt_expect_seq("mon.missing");
    elsif g_FAIL = 2 then
      tbf_evt_post("mon", "start", 1);
      tbf_evt_get(5, t, src, kind, value);
    else
      wait for 10 ns;
      tbf_evt_post("mon", "start", 1);
      wait for 20 ns;
      tbf_evt_post("ep", "beat", 2);
      wait for 30 ns;
      tbf_evt_post("mon", "stop", 3);
      wait for 2200 ms;
      tbf_evt_post("mon", "late", 4);

      check_eq(tbf_evt_count, 4, "count");
      check_eq(tbf_evt_dropped, 0, "dropped_before_wrap");

      tbf_evt_get(0, t, src, kind, value);
      check_eq(t, 10 ns, "t_start");
      check_eq(src(1 to 3), "mon", "src_start");
      check_eq(kind(1 to 5), "start", "kind_start");
      check_eq(value, 1, "val_start");

      tbf_evt_get(1, t, src, kind, value);
      check_eq(t, 30 ns, "t_beat");
      check_eq(src(1 to 2), "ep", "src_beat");
      check_eq(kind(1 to 4), "beat", "kind_beat");
      check_eq(value, 2, "val_beat");

      tbf_evt_get(3, t, src, kind, value);
      check_eq(t, 2200 ms + 60 ns, "t_late");
      check_eq(kind(1 to 4), "late", "kind_late");
      check_eq(value, 4, "val_late");

      check_eq(tbf_evt_delta("mon", "start", "ep", "beat"), 20 ns, "delta_beat");
      check_eq(tbf_evt_delta("mon", "start", "mon", "late"), 2200 ms + 50 ns, "delta_late");
      check_eq(tbf_evt_delta("nope", "start", "ep", "beat"), -1 ns, "delta_absent");

      tbf_evt_find("", "beat", 0, idx, found);
      check_true(found, "find_kind");
      check_eq(idx, 1, "find_kind_idx");
      tbf_evt_find("mon", "", 1, idx, found);
      check_true(found, "find_src");
      check_eq(idx, 2, "find_src_idx");
      tbf_evt_find("ep", "stop", 0, idx, found);
      check_false(found, "find_miss");

      tbf_evt_expect_seq("mon.start, ep.beat, mon.stop", 1 us);
      tbf_evt_expect_seq("mon.late");
      tbf_evt_cursor_reset;
      tbf_evt_expect_seq("mon.start,ep.beat,mon.stop,mon.late");
      tbf_evt_dump;

      tbf_evt_clear;
      check_eq(tbf_evt_count, 0, "cleared_count");
      check_eq(tbf_evt_dropped, 0, "cleared_dropped");

      npost := 5000;
      for i in 0 to npost - 1 loop
        tbf_evt_post("w", "k", i);
      end loop;
      check_eq(tbf_evt_count, npost, "wrap_count");
      check_eq(tbf_evt_dropped, npost - c_tbf_evt_cap, "wrap_dropped");
      tbf_evt_get(npost - c_tbf_evt_cap, t, src, kind, value);
      check_eq(value, npost - c_tbf_evt_cap, "wrap_oldest");
      check_eq(src(1 to 1), "w", "wrap_src");
      check_eq(kind(1 to 1), "k", "wrap_kind");
      tbf_evt_get(npost - 1, t, src, kind, value);
      check_eq(value, npost - 1, "wrap_newest");
      tbf_evt_clear;
      check_eq(tbf_evt_count, 0, "wrap_cleared");
      check_eq(tbf_evt_dropped, 0, "wrap_cleared_dropped");
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
