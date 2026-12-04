--------------------------------------------------------------------------------
-- tb_tbf_l2.vhd
-- L2 seams that are not the pipelined window monitor: doorbells (ep_kick /
-- ep_done / evt_kick), multi-instance t_tbf_wbq and t_tbf_pool handles,
-- t_ps helpers, and tbf_reset_flow (disarm monitors first).
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_mon_pkg.all;
use tbf.tbf_ep_pkg.all;
use tbf.tbf_wb_pkg.all;
use tbf.tbf_wbq_pkg.all;
use tbf.tbf_task_pkg.all;
use tbf.tbf_reset_pkg.all;

entity tb_tbf_l2 is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_l2;

architecture sim of tb_tbf_l2 is
  signal clk    : std_logic := '0';
  signal rst    : std_logic := '0';
  signal sticky : std_logic := '0';
  signal m2s_a  : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal s2m_a  : t_tbf_wb_s2m := c_tbf_wb_s2m_idle;
  signal m2s_b  : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal s2m_b  : t_tbf_wb_s2m := c_tbf_wb_s2m_idle;
  signal ack_a  : std_logic := '0';
  signal ack_b  : std_logic := '0';
  signal mem_a  : std_logic_vector(31 downto 0) := (others => '0');
  signal mem_b  : std_logic_vector(31 downto 0) := (others => '0');
  signal rdat_a : std_logic_vector(31 downto 0) := (others => '0');
  signal rdat_b : std_logic_vector(31 downto 0) := (others => '0');
  signal qa     : t_tbf_wbq_h := 0;
  signal qb     : t_tbf_wbq_h := 0;
  signal pa     : t_tbf_pool_h := 0;
  signal pb     : t_tbf_pool_h := 0;
begin

  tbf_clk_gen(clk, 10 ns);
  tbf_watchdog(100 us);

  tbf_mon_forbid("no_sticky", clk, sticky);

  -- Two independent registered slaves, one per wbq handle.
  p_SlaveA : process (clk)
  begin
    if rising_edge(clk) then
      ack_a <= '0';
      if m2s_a.cyc = '1' and m2s_a.stb = '1' and ack_a = '0' then
        if m2s_a.we = '1' then
          mem_a <= m2s_a.wdata;
        else
          rdat_a <= mem_a;
        end if;
        ack_a <= '1';
      end if;
    end if;
  end process p_SlaveA;

  s2m_a.ack   <= ack_a;
  s2m_a.rdata <= rdat_a;

  p_SlaveB : process (clk)
  begin
    if rising_edge(clk) then
      ack_b <= '0';
      if m2s_b.cyc = '1' and m2s_b.stb = '1' and ack_b = '0' then
        if m2s_b.we = '1' then
          mem_b <= m2s_b.wdata;
        else
          rdat_b <= mem_b;
        end if;
        ack_b <= '1';
      end if;
    end if;
  end process p_SlaveB;

  s2m_b.ack   <= ack_b;
  s2m_b.rdata <= rdat_b;

  p_ServeA : process
    variable h : t_tbf_wbq_h;
  begin
    h := tbf_wbq_open;
    qa <= h;
    tbf_wb_serve(h, clk, m2s_a, s2m_a);
    wait;
  end process p_ServeA;

  p_ServeB : process
    variable h : t_tbf_wbq_h;
  begin
    h := tbf_wbq_open;
    qb <= h;
    tbf_wb_serve(h, clk, m2s_b, s2m_b);
    wait;
  end process p_ServeB;

  p_WorkerA : process
    variable job : t_tbf_job;
    variable h   : t_tbf_pool_h;
  begin
    h := tbf_pool_open;
    pa <= h;
    loop
      tbf_worker_wait(h, clk, job);
      tbf_worker_done(h, job, job.arg + 1);
    end loop;
  end process p_WorkerA;

  p_WorkerB : process
    variable job : t_tbf_job;
    variable h   : t_tbf_pool_h;
  begin
    h := tbf_pool_open;
    pb <= h;
    loop
      tbf_worker_wait(h, clk, job);
      tbf_worker_done(h, job, job.arg + 100);
    end loop;
  end process p_WorkerB;

  -- Simple endpoint worker used to prove wait_idle wakes on ep_done.
  p_Ep : process
  begin
    loop
      tbf_ep_wait_pending("ep", clk);
      if tbf_ep_pending("ep") > 0 then
        tbf_ep_busy("ep", true);
        if tbf_ep_token(tbf_ep_take("ep"), 0) = "hold" then
          wait for 200 ns;
        end if;
        tbf_ep_busy("ep", false);
        tbf_ep_done(tbf_ep_done_sig);
      end if;
    end loop;
  end process p_Ep;

  p_Main : process
    variable ha, hb : t_tbf_task;
    variable t_idle : time;
  begin
    tbf_init("tb_tbf_l2", true, "tbf_summary.json");
    tbf_test("l2_seams");

    -- t_ps helpers: 1.5 ns is 1 ns plus 500 ps. External t_ns stays an integer.
    check_eq(tbf_to_ns(1500 ps), 1, "tbf_to_ns_1500ps");
    check_eq(tbf_ps_frac(1500 ps), 500, "tbf_ps_frac_1500ps");
    check_eq(tbf_to_ns(20 ns), 20, "tbf_to_ns_20ns");
    check_eq(tbf_ps_frac(20 ns), 0, "tbf_ps_frac_20ns");

    -- Serve and worker processes open their own handles and publish them.
    wait until qa /= 0 and qb /= 0 and pa /= 0 and pb /= 0;
    check_true(qa /= qb, "wbq_handles_distinct");
    check_true(pa /= pb, "pool_handles_distinct");

    -- Doorbells: wait_idle with a 1 ms poll fallback must return at ~200 ns
    -- because ep_done wakes it, not the poll.
    tbf_ep_cmd("ep", "hold");
    tbf_ep_kick(tbf_ep_kick_sig);
    t_idle := now;
    tbf_ep_wait_idle("ep", 10 us, 1 ms);
    t_idle := now - t_idle;
    check_true(t_idle >= 200 ns and t_idle < 400 ns, "wait_idle_doorbell");

    tbf_evt_post("src", "k", 1);
    check_true(tbf_evt_count >= 1, "evt_posted");

    -- reset_flow: sticky is '1' going into the pulse. Default sequence
    -- disarms monitors first (no clock edge), then pulses rst. A still-
    -- armed forbid would trip on the first reset clock. Clear the sticky
    -- bit before re-arming, as eth_flows does after the KEY pulse.
    sticky <= '1';
    tbf_reset_flow(rst, clk, 4, '1');
    sticky <= '0';
    wait until rising_edge(clk);
    tbf_mon_arm("no_sticky");
    check_eq(tbf_mon_trips("no_sticky"), 0, "reset_flow_disarm_first");

    tbf_reset_flow_clear_hooks;
    tbf_reset_flow_register(TBF_HOOK_MON_DISARM);
    tbf_reset_flow_register(TBF_HOOK_RST_PULSE);
    tbf_reset_flow_register(TBF_HOOK_EP_CLEAR);
    check_eq(tbf_reset_flow_hook_count, 3, "hook_count");
    tbf_reset_flow(rst, clk, 2, '1');
    tbf_reset_flow_clear_hooks;

    -- Two wbq handles, two buses, no crosstalk. Expect after a write needs a
    -- later read (registered slave returns previous mem on the write cycle).
    tbf_wbq_write(qa, clk, 0, x"00000011");
    tbf_wbq_write(qb, clk, 0, x"00000022");
    tbf_wbq_expect(qa, clk, 0, x"00000011", x"FFFFFFFF", "bus_a");
    tbf_wbq_expect(qb, clk, 0, x"00000022", x"FFFFFFFF", "bus_b");
    check_eq(tbf_wbq_pending(qa), 0, "qa_idle");
    check_eq(tbf_wbq_pending(qb), 0, "qb_idle");

    -- Two pools, no crosstalk.
    tbf_spawn(pa, 1, 10, ha, "wa");
    tbf_spawn(pb, 1, 10, hb, "wb");
    tbf_join(pa, clk, ha);
    tbf_join(pb, clk, hb);
    check_eq(tbf_task_result(pa, ha), 11, "pool_a_result");
    check_eq(tbf_task_result(pb, hb), 110, "pool_b_result");

    if g_FAIL = 1 then
      check_eq(0, 1, "g_FAIL");
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
