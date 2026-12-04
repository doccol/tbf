--------------------------------------------------------------------------------
-- tb_tbf_mon.vhd
-- Observation monitors (tbf_mon_pkg): forbid, window (clocked and timed),
-- cycle_time, stable (vector and bit), pulse_width, tbf_mon_wb,
-- tbf_mon_axil and tbf_mon_axis. Every class has its own stimulus that is
-- legal except for ONE planted violation (3rd/4th event, or one bus beat)
-- selected by g_FAIL.
-- The pass run also disarms a monitor at run time over a window in which it
-- would trip and proves it neither checked nor tripped.
-- g_FAIL = 1 forbid, 2 window (cycles) late, 3 window (cycles) early,
--          4 cycle_time too short, 5 cycle_time too long, 6 stable,
--          7 pulse_width too short, 8 pulse_width too long,
--          9 window (time) late, 10 window (time) early,
--          11 Wishbone ack X, 12 stb without cyc,
--          13 request changed while stb is held, 14 ack timeout,
--          15 AXI4-Lite awvalid X, 16 awaddr changed while awvalid is held,
--          17 wvalid dropped before wready, 18 arvalid stall timeout,
--          19 AXI-Stream tvalid X, 20 tdata changed while tvalid is held,
--          21 tlast changed while tvalid is held, 22 tvalid dropped before
--          tready, 23 tvalid stall timeout.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_mon_pkg.all;
use tbf.tbf_wb_pkg.all;
use tbf.tbf_axil_pkg.all;

entity tb_tbf_mon is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_mon;

architecture sim of tb_tbf_mon is
  signal clk   : std_logic := '0';
  signal bad   : std_logic := '0';
  signal dbad  : std_logic := '0';
  signal req   : std_logic := '0';
  signal resp  : std_logic := '0';
  signal req2  : std_logic := '0';
  signal resp2 : std_logic := '0';
  signal tick  : std_logic := '0';
  signal valid : std_logic := '0';
  signal dbus  : std_logic_vector(7 downto 0) := x"00";
  signal sbit  : std_logic := '0';
  signal pw    : std_logic := '0';
  signal m2s   : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal s2m   : t_tbf_wb_s2m := c_tbf_wb_s2m_idle;
  signal am2s  : t_tbf_axil_m2s := c_tbf_axil_idle;
  signal as2m  : t_tbf_axil_s2m := c_tbf_axil_s2m_idle;
  signal xs_valid : std_logic := '0';
  signal xs_ready : std_logic := '0';
  signal xs_data  : std_logic_vector(7 downto 0) := x"00";
  signal xs_last  : std_logic := '0';
begin

  p_Clk : tbf_clk_gen(clk, 10 ns);

  -- forbid: 'bad' pulses for one cycle at 1000 ns only when planted
  p_Bad : process
  begin
    wait for 1000 ns;
    wait until rising_edge(clk);
    if g_FAIL = 1 then
      bad <= '1';
      wait until rising_edge(clk);
      bad <= '0';
    end if;
    wait;
  end process p_Bad;

  -- the monitor disarmed by the main process would trip on this window
  p_Dbad : process
  begin
    wait for 2000 ns;
    wait until rising_edge(clk);
    dbad <= '1';
    for i in 1 to 3 loop
      wait until rising_edge(clk);
    end loop;
    dbad <= '0';
    wait;
  end process p_Dbad;

  -- clocked window: response 2 cycles after request (edge 3), bounds 2..4
  p_Req : process
    variable d : natural;
  begin
    for i in 1 to 1000 loop
      for j in 1 to 8 loop
        wait until rising_edge(clk);
      end loop;
      req <= '1';
      d := 2;
      if i = 3 and g_FAIL = 2 then
        d := 5;
      elsif i = 3 and g_FAIL = 3 then
        d := 0;
      end if;
      for j in 1 to d loop
        wait until rising_edge(clk);
      end loop;
      resp <= '1';
      wait until rising_edge(clk);
      req  <= '0';
      resp <= '0';
    end loop;
    wait;
  end process p_Req;

  -- timed window: response 20 ns after request, bounds 10..60 ns
  p_Req2 : process
    variable d : time;
  begin
    for i in 1 to 1000 loop
      wait for 100 ns;
      req2 <= '1';
      d := 20 ns;
      if i = 3 and g_FAIL = 9 then
        d := 80 ns;
      elsif i = 3 and g_FAIL = 10 then
        d := 0 ns;
      end if;
      wait for d;
      resp2 <= '1';
      wait for 10 ns;
      req2  <= '0';
      resp2 <= '0';
    end loop;
    wait;
  end process p_Req2;

  -- cycle time: period 100 ns, bounds 80..120 ns
  p_Tick : process
    variable p : time;
  begin
    for i in 1 to 1000 loop
      p := 80 ns;
      if i = 4 and g_FAIL = 4 then
        p := 40 ns;
      elsif i = 4 and g_FAIL = 5 then
        p := 140 ns;
      end if;
      wait for p;
      tick <= '1';
      wait for 20 ns;
      tick <= '0';
    end loop;
    wait;
  end process p_Tick;

  -- stable: data only changes while valid = '0'
  p_Bus : process
  begin
    for i in 1 to 1000 loop
      wait for 50 ns;
      dbus <= std_logic_vector(unsigned(dbus) + 1);
      sbit <= not sbit;
      wait for 10 ns;
      valid <= '1';
      wait for 20 ns;
      if i = 3 and g_FAIL = 6 then
        dbus <= dbus xor x"FF";
      end if;
      wait for 20 ns;
      valid <= '0';
    end loop;
    wait;
  end process p_Bus;

  -- pulse width: 20 ns high, bounds 10..30 ns
  p_Pw : process
    variable w : time;
  begin
    for i in 1 to 1000 loop
      wait for 90 ns;
      pw <= '1';
      w := 20 ns;
      if i = 3 and g_FAIL = 7 then
        w := 5 ns;
      elsif i = 3 and g_FAIL = 8 then
        w := 50 ns;
      end if;
      wait for w;
      pw <= '0';
    end loop;
    wait;
  end process p_Pw;

  -- Wishbone: classic beats, ack one clock after stb. timeout is 4 edges.
  -- g_FAIL 11..14 plant one fault after four legal beats.
  p_Wb : process
    procedure p_beat is
    begin
      wait until rising_edge(clk);
      m2s <= (
        cyc => '1', stb => '1', we => '1',
        addr => x"00000010", wdata => x"000000A5", sel => "1111");
      s2m.ack <= '0';
      wait until rising_edge(clk);
      s2m.ack <= '1';
      wait until rising_edge(clk);
      m2s <= c_tbf_wb_idle;
      s2m <= c_tbf_wb_s2m_idle;
    end procedure p_beat;
  begin
    for i in 1 to 4 loop
      p_beat;
    end loop;
    if g_FAIL = 11 then
      wait until rising_edge(clk);
      s2m.ack <= 'X';
      wait;
    elsif g_FAIL = 12 then
      wait until rising_edge(clk);
      m2s.stb <= '1';
      m2s.cyc <= '0';
      wait;
    elsif g_FAIL = 13 then
      wait until rising_edge(clk);
      m2s <= (
        cyc => '1', stb => '1', we => '1',
        addr => x"00000010", wdata => x"000000A5", sel => "1111");
      s2m.ack <= '0';
      wait until rising_edge(clk);
      m2s.addr <= x"00000020";
      wait;
    elsif g_FAIL = 14 then
      wait until rising_edge(clk);
      m2s <= (
        cyc => '1', stb => '1', we => '0',
        addr => x"00000020", wdata => x"00000000", sel => "1111");
      s2m.ack <= '0';
      wait;
    else
      -- Zero-wait beats, then one ack after stb drops (cyc still high).
      wait until rising_edge(clk);
      m2s <= (
        cyc => '1', stb => '1', we => '1',
        addr => x"00000030", wdata => x"00000001", sel => "1111");
      s2m.ack <= '1';
      wait until rising_edge(clk);
      m2s.addr <= x"00000034";
      m2s.wdata <= x"00000002";
      wait until rising_edge(clk);
      m2s.stb <= '0';
      m2s.we <= '0';
      wait until rising_edge(clk);
      m2s <= c_tbf_wb_idle;
      s2m <= c_tbf_wb_s2m_idle;
    end if;
    loop
      p_beat;
    end loop;
  end process p_Wb;

  -- AXI4-Lite: one-cycle ready stalls, then the handshake. timeout is 4 edges.
  -- g_FAIL 15..18 plant one fault after two legal writes.
  p_Axil : process
    procedure p_wr (
      constant addr : std_logic_vector(31 downto 0);
      constant data : std_logic_vector(31 downto 0)
    ) is
    begin
      wait until rising_edge(clk);
      am2s <= (
        awaddr => addr, awprot => "000", awvalid => '1',
        wdata => data, wstrb => "1111", wvalid => '1',
        bready => '1',
        araddr => (others => '0'), arprot => "000", arvalid => '0',
        rready => '0');
      as2m <= c_tbf_axil_s2m_idle;
      wait until rising_edge(clk);
      as2m.awready <= '1';
      as2m.wready <= '1';
      wait until rising_edge(clk);
      am2s.awvalid <= '0';
      am2s.wvalid <= '0';
      as2m.awready <= '0';
      as2m.wready <= '0';
      as2m.bvalid <= '1';
      as2m.bresp <= "00";
      wait until rising_edge(clk);
      as2m.bvalid <= '0';
      am2s.bready <= '0';
    end procedure p_wr;
  begin
    p_wr(x"00000010", x"000000A5");
    p_wr(x"00000014", x"0000005A");
    if g_FAIL = 15 then
      wait until rising_edge(clk);
      am2s.awvalid <= 'X';
      wait;
    elsif g_FAIL = 16 then
      wait until rising_edge(clk);
      am2s <= (
        awaddr => x"00000010", awprot => "000", awvalid => '1',
        wdata => (others => '0'), wstrb => "0000", wvalid => '0',
        bready => '0',
        araddr => (others => '0'), arprot => "000", arvalid => '0',
        rready => '0');
      as2m <= c_tbf_axil_s2m_idle;
      wait until rising_edge(clk);
      am2s.awaddr <= x"00000020";
      wait;
    elsif g_FAIL = 17 then
      wait until rising_edge(clk);
      am2s <= (
        awaddr => (others => '0'), awprot => "000", awvalid => '0',
        wdata => x"000000A5", wstrb => "1111", wvalid => '1',
        bready => '0',
        araddr => (others => '0'), arprot => "000", arvalid => '0',
        rready => '0');
      as2m <= c_tbf_axil_s2m_idle;
      wait until rising_edge(clk);
      am2s.wvalid <= '0';
      wait;
    elsif g_FAIL = 18 then
      wait until rising_edge(clk);
      am2s <= (
        awaddr => (others => '0'), awprot => "000", awvalid => '0',
        wdata => (others => '0'), wstrb => "0000", wvalid => '0',
        bready => '0',
        araddr => x"00000004", arprot => "000", arvalid => '1',
        rready => '0');
      as2m <= c_tbf_axil_s2m_idle;
      wait;
    else
      -- Read with a one-cycle AR stall and a one-cycle R stall, then a
      -- same-cycle AW/W handshake (ready already high).
      wait until rising_edge(clk);
      am2s <= (
        awaddr => (others => '0'), awprot => "000", awvalid => '0',
        wdata => (others => '0'), wstrb => "0000", wvalid => '0',
        bready => '0',
        araddr => x"00000008", arprot => "000", arvalid => '1',
        rready => '0');
      as2m <= c_tbf_axil_s2m_idle;
      wait until rising_edge(clk);
      as2m.arready <= '1';
      wait until rising_edge(clk);
      am2s.arvalid <= '0';
      as2m.arready <= '0';
      as2m.rvalid <= '1';
      as2m.rdata <= x"0000005A";
      as2m.rresp <= "00";
      wait until rising_edge(clk);
      am2s.rready <= '1';
      wait until rising_edge(clk);
      as2m.rvalid <= '0';
      am2s.rready <= '0';
      wait until rising_edge(clk);
      am2s <= (
        awaddr => x"00000030", awprot => "000", awvalid => '1',
        wdata => x"00000001", wstrb => "1111", wvalid => '1',
        bready => '1',
        araddr => (others => '0'), arprot => "000", arvalid => '0',
        rready => '0');
      as2m.awready <= '1';
      as2m.wready <= '1';
      wait until rising_edge(clk);
      am2s.awvalid <= '0';
      am2s.wvalid <= '0';
      as2m.awready <= '0';
      as2m.wready <= '0';
      as2m.bvalid <= '1';
      as2m.bresp <= "00";
      wait until rising_edge(clk);
      as2m.bvalid <= '0';
      am2s.bready <= '0';
    end if;
    loop
      p_wr(x"00000010", x"000000A5");
    end loop;
  end process p_Axil;

  -- AXI-Stream: one idle cycle of backpressure, then tready. timeout is 4
  -- edges. g_FAIL 19..23 plant one fault after two legal beats. tdata and
  -- tlast stay put while tvalid is held and tready is low.
  p_Axis : process
    procedure p_beat (
      constant data : std_logic_vector(7 downto 0);
      constant last : std_logic
    ) is
    begin
      wait until rising_edge(clk);
      xs_data <= data;
      xs_last <= last;
      xs_valid <= '1';
      xs_ready <= '0';
      wait until rising_edge(clk);
      wait until rising_edge(clk);
      xs_ready <= '1';
      wait until rising_edge(clk);
      xs_valid <= '0';
      xs_last <= '0';
      xs_ready <= '0';
    end procedure p_beat;
  begin
    p_beat(x"A5", '0');
    p_beat(x"5A", '1');
    if g_FAIL = 19 then
      wait until rising_edge(clk);
      xs_valid <= 'X';
      wait;
    elsif g_FAIL = 20 then
      wait until rising_edge(clk);
      xs_data <= x"A5";
      xs_last <= '0';
      xs_valid <= '1';
      xs_ready <= '0';
      wait until rising_edge(clk);
      xs_data <= x"5A";
      wait;
    elsif g_FAIL = 21 then
      wait until rising_edge(clk);
      xs_data <= x"A5";
      xs_last <= '0';
      xs_valid <= '1';
      xs_ready <= '0';
      wait until rising_edge(clk);
      xs_last <= '1';
      wait;
    elsif g_FAIL = 22 then
      wait until rising_edge(clk);
      xs_data <= x"A5";
      xs_last <= '0';
      xs_valid <= '1';
      xs_ready <= '0';
      wait until rising_edge(clk);
      xs_valid <= '0';
      wait;
    elsif g_FAIL = 23 then
      wait until rising_edge(clk);
      xs_data <= x"A5";
      xs_last <= '1';
      xs_valid <= '1';
      xs_ready <= '0';
      wait;
    else
      -- Same-cycle handshake (tready already high), payload may change
      -- because the previous beat completed.
      wait until rising_edge(clk);
      xs_ready <= '1';
      wait until rising_edge(clk);
      xs_data <= x"11";
      xs_last <= '0';
      xs_valid <= '1';
      wait until rising_edge(clk);
      xs_valid <= '0';
      xs_last <= '0';
      xs_ready <= '0';
    end if;
    loop
      p_beat(x"A5", '0');
    end loop;
  end process p_Axis;

  tbf_mon_forbid("forbid_bad", clk, bad);
  tbf_mon_forbid("dis_forbid", clk, dbad);
  tbf_mon_window("win_cyc", clk, req, resp, 2, 4);
  tbf_mon_window("win_time", req2, resp2, 10 ns, 60 ns);
  tbf_mon_cycle_time("cyc_time", tick, 80 ns, 120 ns);
  tbf_mon_stable("stable_bus", dbus, valid);
  tbf_mon_stable("stable_bit", sbit, valid);
  tbf_mon_pulse_width("pulse_pw", pw, 10 ns, 30 ns);
  tbf_mon_wb("wb_bus", clk, m2s, s2m, 4);
  tbf_mon_axil("axil_bus", clk, am2s, as2m, 4);
  tbf_mon_axis("axis_bus", clk, xs_valid, xs_ready, xs_data, xs_last, 4);

  p_Main : process
    variable v_dis : natural;
  begin
    tbf_init("tb_tbf_mon");
    tbf_test("mon");
    tbf_evt_clear;

    wait for 1 us;
    tbf_mon_disarm("dis_forbid");
    check_false(tbf_mon_is_armed("dis_forbid"), "disarmed");
    check_true(tbf_mon_is_armed("forbid_bad"), "others_stay_armed");
    v_dis := tbf_mon_checks("dis_forbid");
    wait for 1500 ns;
    check_eq(tbf_mon_checks("dis_forbid"), v_dis, "disarmed_no_checks");
    check_eq(tbf_mon_trips("dis_forbid"), 0, "disarmed_no_trip");
    tbf_mon_arm("dis_forbid");
    check_true(tbf_mon_is_armed("dis_forbid"), "rearmed");
    wait for 500 ns;

    check_true(tbf_mon_checks("forbid_bad") > 0, "forbid_checked");
    check_true(tbf_mon_checks("win_cyc") > 0, "win_cyc_checked");
    check_true(tbf_mon_checks("win_time") > 0, "win_time_checked");
    check_true(tbf_mon_checks("cyc_time") > 0, "cyc_time_checked");
    check_true(tbf_mon_checks("stable_bus") > 0, "stable_bus_checked");
    check_true(tbf_mon_checks("stable_bit") > 0, "stable_bit_checked");
    check_true(tbf_mon_checks("pulse_pw") > 0, "pulse_pw_checked");
    check_true(tbf_mon_checks("wb_bus") > 0, "wb_checked");
    check_true(tbf_mon_checks("axil_bus") > 0, "axil_checked");
    check_true(tbf_mon_checks("axis_bus") > 0, "axis_checked");
    check_eq(tbf_mon_total_trips, 0, "no_trips");
    check_eq(tbf_evt_count, 0, "no_trip_events");
    tbf_mon_report;
    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
