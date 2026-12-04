--------------------------------------------------------------------------------
-- tb_tbf_axil.vhd
-- Self-check of the 32-bit AXI4-Lite master BFM (tbf_axil_pkg) and multi-task
-- owner queue (tbf_axilq_pkg) across three tbf_run() sub-tests:
--   1. record_api  - record m2s/s2m with independent AW/W/B and AR/R stalls
--                    and byte-lane wstrb masking.
--   2. flat_pins   - discrete-pin overloads driving an 8-bit awaddr/araddr slave
--                    without wrapper records.
--   3. task_queue  - concurrent worker tasks sharing tbf_axil_serve under R4
--                    deterministic (submit_time, submitter_id, seq) ordering.
-- g_FAIL = 0 passes.
-- g_FAIL = 1 expects the wrong register value.
-- g_FAIL = 2 triggers an unexpected SLVERR ("10") response.
-- g_FAIL = 3 stalls the slave past the BFM timeout.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_axil_pkg.all;
use tbf.tbf_axilq_pkg.all;
use tbf.tbf_task_pkg.all;

entity tb_tbf_axil is
  generic (
    g_FAIL : integer := 0
  );
end entity tb_tbf_axil;

architecture RTL of tb_tbf_axil is

  type t_mem16 is array (0 to 15) of std_logic_vector(31 downto 0);

  signal w_Clk : std_logic := '0';

  -- Slave 1: record-based AXI4-Lite slave with asymmetric AW/W stalls
  signal w_M2s1    : t_tbf_axil_m2s := c_tbf_axil_idle;
  signal w_S2m1    : t_tbf_axil_s2m := c_tbf_axil_s2m_idle;
  signal r_Mem1    : t_mem16 := (others => (others => '0'));
  signal r_AwSeen1 : std_logic := '0';
  signal r_WSeen1  : std_logic := '0';
  signal r_AwAddr1 : natural range 0 to 15 := 0;
  signal r_WData1  : std_logic_vector(31 downto 0) := (others => '0');
  signal r_WStrb1  : std_logic_vector(3 downto 0) := (others => '0');
  signal r_AwWait1 : natural range 0 to 3 := 0;
  signal r_WWait1  : natural range 0 to 3 := 0;
  signal r_ArWait1 : natural range 0 to 3 := 0;

  -- Slave 2: flat-pin AXI4-Lite slave with narrow 8-bit address ports
  signal w_AwAddr2  : std_logic_vector(7 downto 0) := (others => '0');
  signal w_AwValid2 : std_logic := '0';
  signal w_AwReady2 : std_logic := '0';
  signal w_WData2   : std_logic_vector(31 downto 0) := (others => '0');
  signal w_WStrb2   : std_logic_vector(3 downto 0) := (others => '0');
  signal w_WValid2  : std_logic := '0';
  signal w_WReady2  : std_logic := '0';
  signal w_BResp2   : std_logic_vector(1 downto 0) := c_axil_resp_okay;
  signal w_BValid2  : std_logic := '0';
  signal w_BReady2  : std_logic := '0';
  signal w_ArAddr2  : std_logic_vector(7 downto 0) := (others => '0');
  signal w_ArValid2 : std_logic := '0';
  signal w_ArReady2 : std_logic := '0';
  signal w_RData2   : std_logic_vector(31 downto 0) := (others => '0');
  signal w_RResp2   : std_logic_vector(1 downto 0) := c_axil_resp_okay;
  signal w_RValid2  : std_logic := '0';
  signal w_RReady2  : std_logic := '0';
  signal r_Mem2     : t_mem16 := (others => (others => '0'));

  -- Slave 3: multi-task queue AXI4-Lite slave owned by tbf_axil_serve
  signal w_M2sQ : t_tbf_axil_m2s := c_tbf_axil_idle;
  signal w_S2mQ : t_tbf_axil_s2m := c_tbf_axil_s2m_idle;
  signal r_MemQ : t_mem16 := (others => (others => '0'));

begin

  -- Free-running 10 ns clock
  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  tbf_watchdog(500 us);

  -- Slave 1: Independent AW and W channel stalls depending on word index:
  --   idx 0..3  : AW ready immediately, W ready immediately
  --   idx 4..7  : AW stalls 2 cycles, W ready immediately
  --   idx 8..11 : AW ready immediately, W stalls 2 cycles
  --   idx 12..15: returns SLVERR when g_FAIL = 2 (or tested explicitly)
  p_Slave1 : process (w_Clk)
    variable v_idx  : natural range 0 to 15;
    variable v_word : std_logic_vector(31 downto 0);
  begin
    if rising_edge(w_Clk) then
      w_S2m1.awready <= '0';
      w_S2m1.wready  <= '0';
      w_S2m1.arready <= '0';

      if w_S2m1.bvalid = '1' and w_M2s1.bready = '1' then
        w_S2m1.bvalid <= '0';
      end if;
      if w_S2m1.rvalid = '1' and w_M2s1.rready = '1' then
        w_S2m1.rvalid <= '0';
      end if;

      if g_FAIL /= 3 then
        -- AW channel
        if w_M2s1.awvalid = '1' and r_AwSeen1 = '0' and w_S2m1.bvalid = '0' then
          v_idx := to_integer(unsigned(w_M2s1.awaddr(5 downto 2)));
          if v_idx >= 4 and v_idx <= 7 and r_AwWait1 < 2 then
            r_AwWait1 <= r_AwWait1 + 1;
          elsif w_S2m1.awready = '0' then
            w_S2m1.awready <= '1';
            r_AwSeen1      <= '1';
            r_AwAddr1      <= v_idx;
            r_AwWait1      <= 0;
          end if;
        end if;

        -- W channel
        if w_M2s1.wvalid = '1' and r_WSeen1 = '0' and w_S2m1.bvalid = '0' then
          if r_AwSeen1 = '1' and r_AwAddr1 >= 8 and r_AwAddr1 <= 11 and r_WWait1 < 2 then
            r_WWait1 <= r_WWait1 + 1;
          elsif w_M2s1.awvalid = '1' and to_integer(unsigned(w_M2s1.awaddr(5 downto 2))) >= 8
                and to_integer(unsigned(w_M2s1.awaddr(5 downto 2))) <= 11 and r_WWait1 < 2 then
            r_WWait1 <= r_WWait1 + 1;
          elsif w_S2m1.wready = '0' then
            w_S2m1.wready <= '1';
            r_WSeen1      <= '1';
            r_WData1      <= w_M2s1.wdata;
            r_WStrb1      <= w_M2s1.wstrb;
            r_WWait1      <= 0;
          end if;
        end if;

        -- Commit write when both AW and W have completed
        if r_AwSeen1 = '1' and r_WSeen1 = '1' and w_S2m1.bvalid = '0' then
          v_word := r_Mem1(r_AwAddr1);
          for b in 0 to 3 loop
            if r_WStrb1(b) = '1' then
              v_word(8 * b + 7 downto 8 * b) := r_WData1(8 * b + 7 downto 8 * b);
            end if;
          end loop;
          r_Mem1(r_AwAddr1) <= v_word;
          r_AwSeen1         <= '0';
          r_WSeen1          <= '0';
          w_S2m1.bvalid     <= '1';
          if r_AwAddr1 = 15 or g_FAIL = 2 then
            w_S2m1.bresp <= c_axil_resp_slverr;
          else
            w_S2m1.bresp <= c_axil_resp_okay;
          end if;
        end if;

        -- AR / R channels
        if w_M2s1.arvalid = '1' and w_S2m1.arready = '0' and w_S2m1.rvalid = '0' then
          if r_ArWait1 < 1 then
            r_ArWait1 <= r_ArWait1 + 1;
          else
            v_idx          := to_integer(unsigned(w_M2s1.araddr(5 downto 2)));
            w_S2m1.arready <= '1';
            w_S2m1.rdata   <= r_Mem1(v_idx);
            w_S2m1.rresp   <= c_axil_resp_okay;
            w_S2m1.rvalid  <= '1';
            r_ArWait1      <= 0;
          end if;
        end if;
      end if;
    end if;
  end process p_Slave1;

  -- Slave 2: Simple registered AXI4-Lite slave on flat signals
  p_Slave2 : process (w_Clk)
    variable v_idx  : natural range 0 to 15;
    variable v_word : std_logic_vector(31 downto 0);
  begin
    if rising_edge(w_Clk) then
      w_AwReady2 <= '0';
      w_WReady2  <= '0';
      w_ArReady2 <= '0';
      if w_BValid2 = '1' and w_BReady2 = '1' then
        w_BValid2 <= '0';
      end if;
      if w_RValid2 = '1' and w_RReady2 = '1' then
        w_RValid2 <= '0';
      end if;

      if w_AwValid2 = '1' and w_WValid2 = '1' and w_AwReady2 = '0' and w_BValid2 = '0' then
        v_idx  := to_integer(unsigned(w_AwAddr2(5 downto 2)));
        v_word := r_Mem2(v_idx);
        for b in 0 to 3 loop
          if w_WStrb2(b) = '1' then
            v_word(8 * b + 7 downto 8 * b) := w_WData2(8 * b + 7 downto 8 * b);
          end if;
        end loop;
        r_Mem2(v_idx) <= v_word;
        w_AwReady2    <= '1';
        w_WReady2     <= '1';
        w_BResp2      <= c_axil_resp_okay;
        w_BValid2     <= '1';
      end if;

      if w_ArValid2 = '1' and w_ArReady2 = '0' and w_RValid2 = '0' then
        v_idx      := to_integer(unsigned(w_ArAddr2(5 downto 2)));
        w_ArReady2 <= '1';
        w_RData2   <= r_Mem2(v_idx);
        w_RResp2   <= c_axil_resp_okay;
        w_RValid2  <= '1';
      end if;
    end if;
  end process p_Slave2;

  -- Slave 3 + single AXI4-Lite bus owner for multi-task tests
  p_AxilOwner : process
  begin
    tbf_axil_serve(w_Clk, w_M2sQ, w_S2mQ);
  end process p_AxilOwner;

  p_SlaveQ : process (w_Clk)
    variable v_idx  : natural range 0 to 15;
    variable v_word : std_logic_vector(31 downto 0);
  begin
    if rising_edge(w_Clk) then
      w_S2mQ.awready <= '0';
      w_S2mQ.wready  <= '0';
      w_S2mQ.arready <= '0';
      if w_S2mQ.bvalid = '1' and w_M2sQ.bready = '1' then
        w_S2mQ.bvalid <= '0';
      end if;
      if w_S2mQ.rvalid = '1' and w_M2sQ.rready = '1' then
        w_S2mQ.rvalid <= '0';
      end if;

      if w_M2sQ.awvalid = '1' and w_M2sQ.wvalid = '1'
         and w_S2mQ.awready = '0' and w_S2mQ.bvalid = '0' then
        v_idx  := to_integer(unsigned(w_M2sQ.awaddr(5 downto 2)));
        v_word := r_MemQ(v_idx);
        for b in 0 to 3 loop
          if w_M2sQ.wstrb(b) = '1' then
            v_word(8 * b + 7 downto 8 * b) := w_M2sQ.wdata(8 * b + 7 downto 8 * b);
          end if;
        end loop;
        r_MemQ(v_idx)  <= v_word;
        w_S2mQ.awready <= '1';
        w_S2mQ.wready  <= '1';
        w_S2mQ.bresp   <= c_axil_resp_okay;
        w_S2mQ.bvalid  <= '1';
      end if;

      if w_M2sQ.arvalid = '1' and w_S2mQ.arready = '0' and w_S2mQ.rvalid = '0' then
        v_idx          := to_integer(unsigned(w_M2sQ.araddr(5 downto 2)));
        w_S2mQ.arready <= '1';
        w_S2mQ.rdata   <= r_MemQ(v_idx);
        w_S2mQ.rresp   <= c_axil_resp_okay;
        w_S2mQ.rvalid  <= '1';
      end if;
    end if;
  end process p_SlaveQ;

  -- Two worker processes for concurrent tbf_axilq tests
  g_Workers : for i in 1 to 2 generate
    p_Worker : process
      variable v_Job : t_tbf_job;
      variable v_Txn : natural;
    begin
      loop
        tbf_worker_wait(w_Clk, v_Job);
        case v_Job.kind is
          when 1 =>
            for k in 1 to 4 loop
              tbf_axilq_post_write(16#00#, k, v_Txn);
            end loop;
            tbf_axilq_wait(w_Clk, v_Txn);
            tbf_worker_done(v_Job, 4);
          when 2 =>
            for k in 5 to 8 loop
              tbf_axilq_post_write(16#00#, k, v_Txn);
            end loop;
            tbf_axilq_wait(w_Clk, v_Txn);
            tbf_worker_done(v_Job, 8);
          when others =>
            tbf_fail("unknown worker job");
            tbf_worker_done(v_Job, 0);
        end case;
      end loop;
    end process p_Worker;
  end generate g_Workers;

  p_Main : process
    variable v_Rd : std_logic_vector(31 downto 0);
    variable h_a  : t_tbf_task;
    variable h_b  : t_tbf_task;
  begin
    tbf_init("tb_tbf_axil");
    await_cycles(w_Clk, 2);

    if tbf_run("record_api") then
      -- Immediate AW + W
      tbf_axil_write(w_Clk, w_M2s1, w_S2m1, 16#00#, x"CAFEBABE", timeout => 16);
      if g_FAIL = 1 then
        tbf_axil_expect(w_Clk, w_M2s1, w_S2m1, 16#00#, x"DEAD0000", what => "reg0", timeout => 16);
      else
        tbf_axil_expect(w_Clk, w_M2s1, w_S2m1, 16#00#, x"CAFEBABE", what => "reg0", timeout => 16);
      end if;

      -- AW stalled 2 cycles while W accepts early (idx 4 => 0x10)
      tbf_axil_write(w_Clk, w_M2s1, w_S2m1, 16#10#, x"11223344", timeout => 16);
      -- Partial byte-lane write via wstrb
      tbf_axil_write(w_Clk, w_M2s1, w_S2m1, 16#10#, x"AABBCCDD", wstrb => "1010", timeout => 16);
      tbf_axil_expect(w_Clk, w_M2s1, w_S2m1, 16#10#, x"AA22CC44", what => "wstrb merge", timeout => 16);

      -- W stalled 2 cycles while AW accepts early (idx 8 => 0x20)
      tbf_axil_write(w_Clk, w_M2s1, w_S2m1, 16#20#, 16#55667788#, timeout => 16);
      tbf_axil_read(w_Clk, w_M2s1, w_S2m1, 16#20#, v_Rd, timeout => 16);
      check_eq(v_Rd, std_logic_vector'(x"55667788"), "w_stall readback");

      -- Expected SLVERR check on address 0x3C (idx 15)
      tbf_axil_write(
        w_Clk, w_M2s1, w_S2m1, 16#3C#, x"00000001",
        timeout => 16, exp_resp => c_axil_resp_slverr
      );
    end if;

    if tbf_run("flat_pins") then
      tbf_axil_write(
        w_Clk,
        w_AwAddr2, w_AwValid2, w_AwReady2,
        w_WData2, w_WStrb2, w_WValid2, w_WReady2,
        w_BResp2, w_BValid2, w_BReady2,
        16#08#, x"12345678"
      );
      tbf_axil_write(
        w_Clk,
        w_AwAddr2, w_AwValid2, w_AwReady2,
        w_WData2, w_WStrb2, w_WValid2, w_WReady2,
        w_BResp2, w_BValid2, w_BReady2,
        16#08#, x"0000FF00", strb => "0010"
      );
      tbf_axil_expect(
        w_Clk,
        w_ArAddr2, w_ArValid2, w_ArReady2,
        w_RData2, w_RResp2, w_RValid2, w_RReady2,
        16#08#, x"1234FF78", what => "flat_pins reg2"
      );
    end if;

    if tbf_run("task_queue") then
      -- Spawn post_a (lower task id) before post_b at the same cycle; R4 guarantees
      -- all post_a writes (1..4) execute before post_b writes (5..8), ending at 8.
      tbf_spawn(1, 0, h_a, "post_a");
      tbf_spawn(2, 0, h_b, "post_b");
      tbf_join(w_Clk, h_a);
      tbf_join(w_Clk, h_b);
      tbf_axilq_idle(w_Clk);
      tbf_axilq_expect(w_Clk, 16#00#, 8, what => "r4_ordered_reg0");
      check_true(tbf_axilq_served >= 9, "served count");
    end if;

    tbf_finish;
  end process p_Main;

end architecture RTL;
