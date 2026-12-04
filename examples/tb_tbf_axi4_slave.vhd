--------------------------------------------------------------------------------
-- tb_tbf_axi4_slave.vhd
-- Self-checking testbench for tbf_axi4_slave_pkg (AXI4 burst read/write slave
-- backed by tbf_mem_pkg).
-- Exercises 4-beat INCR write/read burst with ID echo, FIXED burst, and
-- out-of-range DECERR. g_FAIL=1 expects a wrong beat in the read burst.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_axil_pkg.all;
use tbf.tbf_mem_pkg.all;
use tbf.tbf_axi4_slave_pkg.all;

entity tb_tbf_axi4_slave is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_axi4_slave;

architecture sim of tb_tbf_axi4_slave is
  constant c_Clk_Period : time := 10 ns;
  signal w_Clk : std_logic := '0';
  signal w_Rst : std_logic := '1';
  signal w_M2s     : t_tbf_axi4_m2s := c_tbf_axi4_idle;
  signal w_S2m     : t_tbf_axi4_s2m;
  signal w_M2s_Ooo : t_tbf_axi4_m2s := c_tbf_axi4_idle;
  signal w_S2m_Ooo : t_tbf_axi4_s2m;

  shared variable v_Mem     : t_tbf_mem;
  shared variable v_Mem_Ooo : t_tbf_mem;
begin

  w_Clk <= not w_Clk after c_Clk_Period / 2;

  tbf_axi4_mem_slave(
    clk    => w_Clk,
    rst    => w_Rst,
    m2s    => w_M2s,
    s2m    => w_S2m,
    mem    => v_Mem,
    wr_lat => 1,
    rd_lat => 1
  );

  tbf_axi4_mem_slave(
    clk      => w_Clk,
    rst      => w_Rst,
    m2s      => w_M2s_Ooo,
    s2m      => w_S2m_Ooo,
    mem      => v_Mem_Ooo,
    wr_lat   => 0,
    rd_lat   => 3,
    ooo_mode => true
  );

  p_Main : process
    type t_word_arr is array (0 to 3) of std_logic_vector(31 downto 0);
    constant c_Words : t_word_arr := (
      x"10000001", x"20000002", x"30000003", x"40000004"
    );
    variable v_r_cnt  : natural := 0;
    variable v_id0    : std_logic_vector(3 downto 0);
    variable v_id1    : std_logic_vector(3 downto 0);
    variable v_id2    : std_logic_vector(3 downto 0);
    variable v_d0     : std_logic_vector(31 downto 0);
    variable v_d1     : std_logic_vector(31 downto 0);
    variable v_d2     : std_logic_vector(31 downto 0);
  begin
    tbf_init("tb_tbf_axi4_slave");
    v_Mem.clear;
    v_Mem.set_span(4096);
    v_Mem.init_fill(x"00");

    v_Mem_Ooo.clear;
    v_Mem_Ooo.set_span(4096);
    v_Mem_Ooo.init_fill(x"00");

    w_Rst <= '1';
    for i in 0 to 2 loop
      wait until rising_edge(w_Clk);
    end loop;
    w_Rst <= '0';
    wait until rising_edge(w_Clk);

    if tbf_run("incr_burst_write_read") then
      -- Issue 4-beat INCR write at 0x0040 with ID=0x5
      w_M2s.awid    <= x"5";
      w_M2s.awaddr  <= x"00000040";
      w_M2s.awlen   <= x"03";
      w_M2s.awsize  <= "010";
      w_M2s.awburst <= c_axi4_burst_incr;
      w_M2s.awvalid <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.awready = '1';
      end loop;
      w_M2s.awvalid <= '0';

      for i in 0 to 3 loop
        w_M2s.wdata  <= c_Words(i);
        w_M2s.wstrb  <= "1111";
        w_M2s.wvalid <= '1';
        if i = 3 then
          w_M2s.wlast <= '1';
        else
          w_M2s.wlast <= '0';
        end if;
        loop
          wait until rising_edge(w_Clk);
          exit when w_S2m.wready = '1';
        end loop;
      end loop;
      w_M2s.wvalid <= '0';
      w_M2s.wlast  <= '0';

      w_M2s.bready <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.bvalid = '1';
      end loop;
      check_eq(w_S2m.bid, x"5", "bid_echo");
      check_eq(w_S2m.bresp, c_axil_resp_okay, "bresp_ok");
      w_M2s.bready <= '0';

      -- Issue 4-beat INCR read at 0x0040 with ID=0xA
      w_M2s.arid    <= x"A";
      w_M2s.araddr  <= x"00000040";
      w_M2s.arlen   <= x"03";
      w_M2s.arsize  <= "010";
      w_M2s.arburst <= c_axi4_burst_incr;
      w_M2s.arvalid <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.arready = '1';
      end loop;
      w_M2s.arvalid <= '0';

      w_M2s.rready <= '1';
      for i in 0 to 3 loop
        loop
          wait until rising_edge(w_Clk);
          exit when w_S2m.rvalid = '1';
        end loop;
        check_eq(w_S2m.rid, x"A", "rid_echo");
        check_eq(w_S2m.rresp, c_axil_resp_okay, "rresp_ok");
        if g_FAIL = 1 and i = 2 then
          check_eq(w_S2m.rdata, x"BAD00000", "deliberate_beat_mismatch");
        else
          check_eq(w_S2m.rdata, c_Words(i), "rbeat_" & integer'image(i));
        end if;
        if i = 3 then
          check_eq(w_S2m.rlast, '1', "rlast_high");
        else
          check_eq(w_S2m.rlast, '0', "rlast_low");
        end if;
      end loop;
      w_M2s.rready <= '0';
    end if;

    if tbf_run("out_of_range_decerr") then
      w_M2s.arid    <= x"3";
      w_M2s.araddr  <= x"00002000";
      w_M2s.arlen   <= x"00";
      w_M2s.arsize  <= "010";
      w_M2s.arburst <= c_axi4_burst_incr;
      w_M2s.arvalid <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.arready = '1';
      end loop;
      w_M2s.arvalid <= '0';

      w_M2s.rready <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.rvalid = '1';
      end loop;
      check_eq(w_S2m.rid, x"3", "decerr_rid");
      check_eq(w_S2m.rresp, c_axil_resp_decerr, "decerr_rresp");
      check_eq(w_S2m.rlast, '1', "decerr_rlast");
      w_M2s.rready <= '0';
    end if;

    if tbf_run("wrap_burst") then
      -- Preload 0x0100..0x010C (4 words = 16B wrap window)
      v_Mem.write(16#0100#, x"AAA00000");
      v_Mem.write(16#0104#, x"BBB00001");
      v_Mem.write(16#0108#, x"CCC00002");
      v_Mem.write(16#010C#, x"DDD00003");

      -- 4-beat WRAP write starting at 0x0108 overwrites 0x0108, 0x010C, 0x0100, 0x0104
      w_M2s.awid    <= x"6";
      w_M2s.awaddr  <= x"00000108";
      w_M2s.awlen   <= x"03";
      w_M2s.awsize  <= "010";
      w_M2s.awburst <= c_axi4_burst_wrap;
      w_M2s.awvalid <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.awready = '1';
      end loop;
      w_M2s.awvalid <= '0';

      for i in 0 to 3 loop
        if i = 0 then
          w_M2s.wdata <= x"22222222";
        elsif i = 1 then
          w_M2s.wdata <= x"33333333";
        elsif i = 2 then
          w_M2s.wdata <= x"00000000";
        else
          w_M2s.wdata <= x"11111111";
        end if;
        w_M2s.wstrb  <= "1111";
        w_M2s.wvalid <= '1';
        w_M2s.wlast  <= '1' when i = 3 else '0';
        loop
          wait until rising_edge(w_Clk);
          exit when w_S2m.wready = '1';
        end loop;
      end loop;
      w_M2s.wvalid <= '0';
      w_M2s.wlast  <= '0';
      w_M2s.bready <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.bvalid = '1';
      end loop;
      check_eq(w_S2m.bresp, c_axil_resp_okay, "wrap_bresp");
      w_M2s.bready <= '0';

      -- Read back starting at 0x010C: expects 0x010C, 0x0100, 0x0104, 0x0108
      w_M2s.arid    <= x"7";
      w_M2s.araddr  <= x"0000010C";
      w_M2s.arlen   <= x"03";
      w_M2s.arsize  <= "010";
      w_M2s.arburst <= c_axi4_burst_wrap;
      w_M2s.arvalid <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.arready = '1';
      end loop;
      w_M2s.arvalid <= '0';
      w_M2s.rready  <= '1';
      for i in 0 to 3 loop
        loop
          wait until rising_edge(w_Clk);
          exit when w_S2m.rvalid = '1';
        end loop;
        if i = 0 then
          check_eq(w_S2m.rdata, x"33333333", "wrap_rd_10C");
        elsif i = 1 then
          check_eq(w_S2m.rdata, x"00000000", "wrap_rd_100");
        elsif i = 2 then
          check_eq(w_S2m.rdata, x"11111111", "wrap_rd_104");
        else
          check_eq(w_S2m.rdata, x"22222222", "wrap_rd_108");
          check_eq(w_S2m.rlast, '1', "wrap_rlast");
        end if;
      end loop;
      w_M2s.rready <= '0';
    end if;

    if tbf_run("narrow_unaligned") then
      -- Initialize word at 0x0200 with 0xAABBCCDD
      v_Mem.write(16#0200#, x"AABBCCDD");
      -- 2-beat unaligned halfword (arsize="001", 2B) write starting at 0x0201:
      -- beat 0 at 0x0201 touches lane 1 only (CC -> 55), next aligned -> 0x0202
      -- beat 1 at 0x0202 touches lanes 2..3 (AABB -> 1234)
      w_M2s.awid    <= x"8";
      w_M2s.awaddr  <= x"00000201";
      w_M2s.awlen   <= x"01";
      w_M2s.awsize  <= "001";
      w_M2s.awburst <= c_axi4_burst_incr;
      w_M2s.awvalid <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.awready = '1';
      end loop;
      w_M2s.awvalid <= '0';

      w_M2s.wdata  <= x"FF0055EE";
      w_M2s.wstrb  <= "1111";
      w_M2s.wlast  <= '0';
      w_M2s.wvalid <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.wready = '1';
      end loop;
      w_M2s.wdata  <= x"12340000";
      w_M2s.wstrb  <= "1111";
      w_M2s.wlast  <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.wready = '1';
      end loop;
      w_M2s.wvalid <= '0';
      w_M2s.wlast  <= '0';

      w_M2s.bready <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.bvalid = '1';
      end loop;
      w_M2s.bready <= '0';

      -- Lane 0 (DD) must be untouched, lane 1 = 55, lanes 2..3 = 1234
      v_Mem.expect(16#0200#, x"123455DD", "narrow_unaligned_mem");

      -- Narrow 1-byte read at 0x0201 (2 beats: 0x0201 lane 1, then 0x0202 lane 2)
      w_M2s.arid    <= x"9";
      w_M2s.araddr  <= x"00000201";
      w_M2s.arlen   <= x"01";
      w_M2s.arsize  <= "000";
      w_M2s.arburst <= c_axi4_burst_incr;
      w_M2s.arvalid <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.arready = '1';
      end loop;
      w_M2s.arvalid <= '0';
      w_M2s.rready  <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.rvalid = '1';
      end loop;
      check_eq(w_S2m.rdata(15 downto 8), std_logic_vector'(x"55"), "narrow_rd_b0_lane1");
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m.rvalid = '1';
      end loop;
      check_eq(w_S2m.rdata(23 downto 16), std_logic_vector'(x"34"), "narrow_rd_b1_lane2");
      check_eq(w_S2m.rlast, '1', "narrow_rd_rlast");
      w_M2s.rready <= '0';
    end if;

    if tbf_run("ooo_read_ids") then
      v_Mem_Ooo.write(16#0000#, x"11110001");
      v_Mem_Ooo.write(16#0010#, x"22220002");
      v_Mem_Ooo.write(16#0020#, x"11110003");

      -- Hold rready='0' while pipelining 3 ARs: id=1 (0x00), id=2 (0x10), id=1 (0x20)
      w_M2s_Ooo.rready <= '0';
      w_M2s_Ooo.arlen  <= x"00";
      w_M2s_Ooo.arsize <= "010";
      w_M2s_Ooo.arburst <= c_axi4_burst_incr;

      w_M2s_Ooo.arid    <= x"1";
      w_M2s_Ooo.araddr  <= x"00000000";
      w_M2s_Ooo.arvalid <= '1';
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m_Ooo.arready = '1';
      end loop;

      w_M2s_Ooo.arid    <= x"2";
      w_M2s_Ooo.araddr  <= x"00000010";
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m_Ooo.arready = '1';
      end loop;

      w_M2s_Ooo.arid    <= x"1";
      w_M2s_Ooo.araddr  <= x"00000020";
      loop
        wait until rising_edge(w_Clk);
        exit when w_S2m_Ooo.arready = '1';
      end loop;
      w_M2s_Ooo.arvalid <= '0';

      -- Let all 3 queued reads clear rd_lat
      for k in 0 to 4 loop
        wait until rising_edge(w_Clk);
      end loop;

      -- Now collect 3 responses: id=2 must overtake id=1, while id=1 keeps 0x00 before 0x20
      w_M2s_Ooo.rready <= '1';
      v_r_cnt := 0;
      while v_r_cnt < 3 loop
        wait until rising_edge(w_Clk);
        if w_S2m_Ooo.rvalid = '1' then
          if v_r_cnt = 0 then
            v_id0 := w_S2m_Ooo.rid;
            v_d0  := w_S2m_Ooo.rdata;
          elsif v_r_cnt = 1 then
            v_id1 := w_S2m_Ooo.rid;
            v_d1  := w_S2m_Ooo.rdata;
          else
            v_id2 := w_S2m_Ooo.rid;
            v_d2  := w_S2m_Ooo.rdata;
          end if;
          v_r_cnt := v_r_cnt + 1;
        end if;
      end loop;
      w_M2s_Ooo.rready <= '0';

      check_eq(v_id0, std_logic_vector'(x"2"), "ooo_first_rid_2");
      check_eq(v_d0,  std_logic_vector'(x"22220002"), "ooo_first_data");
      check_eq(v_id1, std_logic_vector'(x"1"), "ooo_second_rid_1");
      check_eq(v_d1,  std_logic_vector'(x"11110001"), "ooo_second_same_id_order");
      check_eq(v_id2, std_logic_vector'(x"1"), "ooo_third_rid_1");
      check_eq(v_d2,  std_logic_vector'(x"11110003"), "ooo_third_same_id_order");
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;

