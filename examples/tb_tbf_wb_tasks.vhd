--------------------------------------------------------------------------------
-- tb_tbf_wb_tasks.vhd
-- Four workers share one Wishbone owner (tbf_wb_serve) against timer_ctrl.
--   1 cfg      write PERIOD and IE, expect them back
--   2 poll     set CTRL.EN, poll IR until the overflow bit is set
--   3 monitor  count w_IRQ rising edges until killed, return the count
--   4 w1c      stop the counter, clear IR, expect 0. The mid-run reset
--              before this case checks that COUNT, IR and o_IRQ are clear
--   5 post_a   four posted PERIOD writes, values 1..4
--   6 post_b   four posted PERIOD writes, values 5..8
-- post_a is spawned first, so its task id is lower. Both post at the same
-- start edge; R4 therefore runs every post_a write before any post_b write
-- and PERIOD ends at 8.
--   7 burst_a  8-word burst write/read of the local RAM at 0x80
--   8 burst_b  8-word burst at 0xA0, then a sel lane write of the last word
--   9 burst_stall  read burst at 0xF0, which the RAM never acks
-- Addresses 0x80 and up are a 16-word classic RAM in this bench (sel and bursts).
-- Below that, stb goes to timer_ctrl. WBSIG lines are printed from the main
-- process only, after join or idle.
-- g_FAULT = 0 passes. g_FAULT = 1 makes cfg expect the wrong PERIOD, so the
-- run stops on TBF FAIL tb_tbf_wb_tasks.concurrent_cfg_and_poll with task=cfg.
-- g_FAULT = 2 runs the stall task; the ack timeout is task=burst_stall.
-- Clock period is 10 ns. Watchdog bound is 2 ms.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_wb_pkg.all;
use tbf.tbf_wbq_pkg.all;
use tbf.tbf_task_pkg.all;
use tbf.tbf_hal_pkg.all;

entity tb_tbf_wb_tasks is
  generic (
    g_FAULT : integer := 0
  );
end entity tb_tbf_wb_tasks;

architecture RTL of tb_tbf_wb_tasks is

  constant c_Workers : natural := 4;

  signal w_Clk  : std_logic := '0';
  signal w_Rst  : std_logic := '1';
  signal wb_m2s : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal wb_s2m : t_tbf_wb_s2m;
  signal w_IRQ  : std_logic;
  signal w_PWM0 : std_logic;
  signal w_PWM1 : std_logic;
  signal w_Tim_Stb  : std_logic;
  signal w_Tim_Ack  : std_logic;
  signal w_Tim_Rdat : std_logic_vector(31 downto 0);
  signal w_Ram_Ack  : std_logic := '0';
  signal w_Ram_Rdat : std_logic_vector(31 downto 0) := (others => '0');
  -- Set if timer_ctrl Acks while its STB is low (andor020).
  signal w_BadAck   : std_logic := '0';

  type t_ram is array (0 to 15) of std_logic_vector(31 downto 0);
  signal r_Ram : t_ram := (others => (others => '0'));

begin

  -- Purpose: Free-running 10 ns clock.
  p_Clk : process
  begin
    w_Clk <= '0';
    wait for 5 ns;
    w_Clk <= '1';
    wait for 5 ns;
  end process p_Clk;

  tbf_watchdog(2 ms);

  -- Purpose: The single Wishbone owner. Tasks only enqueue.
  p_WB : process
  begin
    tbf_wb_serve(w_Clk, wb_m2s, wb_s2m);
  end process p_WB;

  -- Purpose: timer_ctrl on the tbf Wishbone records. Address is the low byte.
  u_Timer : entity work.timer_ctrl
    port map (
      i_Clk    => w_Clk,
      i_Rst    => w_Rst,
      i_Cyc    => wb_m2s.cyc,
      i_Stb    => w_Tim_Stb,
      i_We     => wb_m2s.we,
      i_Addr   => wb_m2s.addr(7 downto 0),
      i_WData  => wb_m2s.wdata,
      o_RData  => w_Tim_Rdat,
      o_Ack    => w_Tim_Ack,
      o_IRQ    => w_IRQ,
      o_PWM0   => w_PWM0,
      o_PWM1   => w_PWM1,
      i_Cap    => '0',
      i_QDEC_A => '0',
      i_QDEC_B => '0'
    );

  -- Purpose: Timer owns addresses below 0x80. The local RAM owns the rest.
  w_Tim_Stb <= wb_m2s.stb when wb_m2s.addr(7 downto 0) < x"80" else '0';

  -- Purpose: timer_ctrl must not Ack a cycle steered to the RAM (CYC
  -- high, timer STB low). Found by verify fault --campaign (andor020).
  p_TimerAck : process (w_Clk)
  begin
    if rising_edge(w_Clk) then
      if w_Rst = '0' and w_Tim_Stb = '0' and w_Tim_Ack = '1' then
        w_BadAck <= '1';
      end if;
    end if;
  end process p_TimerAck;

  p_Mux : process (wb_m2s.addr, w_Tim_Ack, w_Tim_Rdat, w_Ram_Ack, w_Ram_Rdat)
  begin
    if wb_m2s.addr(7 downto 0) >= x"80" then
      wb_s2m.ack   <= w_Ram_Ack;
      wb_s2m.rdata <= w_Ram_Rdat;
    else
      wb_s2m.ack   <= w_Tim_Ack;
      wb_s2m.rdata <= w_Tim_Rdat;
    end if;
  end process p_Mux;

  -- Purpose: 16-word classic RAM (one ack per held request). sel(0) is the low byte. g_FAULT = 2
  -- never acks 0xF0, so a burst there times out inside the owner.
  p_Ram : process (w_Clk)
    variable v_idx : integer;
    variable v_mem : std_logic_vector(31 downto 0);
    variable v_off : std_logic_vector(7 downto 0);
  begin
    if rising_edge(w_Clk) then
      w_Ram_Ack <= '0';
      v_off := wb_m2s.addr(7 downto 0);
      if v_off >= x"80" and wb_m2s.cyc = '1' and wb_m2s.stb = '1' and w_Ram_Ack = '0'
         and not (g_FAULT = 2 and v_off = x"F0") then
        v_idx := to_integer(unsigned(wb_m2s.addr(5 downto 2)));
        if wb_m2s.we = '1' then
          v_mem := r_Ram(v_idx);
          for b in 0 to 3 loop
            if wb_m2s.sel(b) = '1' then
              v_mem(8 * b + 7 downto 8 * b) := wb_m2s.wdata(8 * b + 7 downto 8 * b);
            end if;
          end loop;
          r_Ram(v_idx) <= v_mem;
        end if;
        w_Ram_Rdat <= r_Ram(v_idx);
        w_Ram_Ack <= '1';
      end if;
    end if;
  end process p_Ram;

  g_Workers : for i in 0 to c_Workers - 1 generate
    -- Purpose: One pool worker. Pull a job, talk to the queue, report a count.
    p_Worker : process
      variable v_Job  : t_tbf_job;
      variable v_N    : integer;
      variable v_Data : std_logic_vector(31 downto 0);
      variable v_Txn  : natural;
      variable v_Prev : std_logic;
      variable v_Exp  : natural;
      variable v_Wr   : t_tbf_wb_data(0 to 7);
      variable v_Rd   : t_tbf_wb_data(0 to 7);
      variable v_Base : natural;
    begin
      loop
        tbf_worker_wait(w_Clk, v_Job);
        v_N := 0;
        case v_Job.kind is
          when 1 =>
            tbf_wbq_write(w_Clk, 16#08#, 8);
            tbf_wbq_write(w_Clk, 16#20#, 1);
            if g_FAULT = 1 then
              v_Exp := 9;
            else
              v_Exp := 8;
            end if;
            tbf_wbq_expect(w_Clk, 16#08#, v_Exp, what => "PERIOD");
            tbf_wbq_expect(w_Clk, 16#20#, 1, x"00000003", "IE");
            v_N := 8;
          when 2 =>
            tbf_wbq_write(w_Clk, 16#00#, 1);
            v_Data := (others => '0');
            for n in 1 to 80 loop
              tbf_wbq_read(w_Clk, 16#24#, v_Data);
              v_N := v_N + 1;
              exit when v_Data(0) = '1';
            end loop;
            if v_Data(0) /= '1' then
              tbf_fail("IR overflow not set");
            end if;
          when 3 =>
            v_Prev := '0';
            while tbf_alive(v_Job) loop
              tbf_tick(w_Clk);
              if v_Prev = '0' and w_IRQ = '1' then
                v_N := v_N + 1;
              end if;
              v_Prev := w_IRQ;
            end loop;
          when 4 =>
            tbf_wbq_write(w_Clk, 16#00#, 0);
            tbf_wbq_write(w_Clk, 16#24#, 1);
            tbf_wbq_expect(w_Clk, 16#24#, 0, what => "IR");
            v_N := 0;
          when 5 =>
            for n in 1 to 4 loop
              tbf_wbq_post_write(16#08#, n, v_Txn);
            end loop;
            v_N := 4;
          when 6 =>
            for n in 5 to 8 loop
              tbf_wbq_post_write(16#08#, n, v_Txn);
            end loop;
            v_N := 4;
          when 7 =>
            v_Base := 16#80#;
            for n in 0 to 7 loop
              v_Wr(n) := std_logic_vector(to_unsigned(16#100# + n, 32));
            end loop;
            tbf_wbq_write_burst(w_Clk, v_Base, v_Wr);
            tbf_wbq_read_burst(w_Clk, v_Base, v_Rd);
            for n in 0 to 7 loop
              check_eq(v_Rd(n), v_Wr(n), "burst_a");
            end loop;
            v_N := 8;
          when 8 =>
            v_Base := 16#A0#;
            for n in 0 to 7 loop
              v_Wr(n) := std_logic_vector(to_unsigned(16#200# + n, 32));
            end loop;
            tbf_wbq_write_burst(w_Clk, v_Base, v_Wr);
            tbf_wbq_write(w_Clk, 16#BC#, x"0000ABCD", sel => "0011");
            tbf_wbq_read(w_Clk, 16#BC#, v_Data);
            check_eq(v_Data, std_logic_vector'(x"0000ABCD"), "burst_b sel");
            tbf_wbq_read_burst(w_Clk, v_Base, v_Rd);
            check_eq(v_Rd(0), std_logic_vector'(x"00000200"), "burst_b0");
            v_N := 8;
          when 9 =>
            tbf_wbq_read_burst(w_Clk, 16#F0#, v_Rd(0 to 3), timeout => 4);
            v_N := 0;
          when others =>
            tbf_fail("unknown job kind");
        end case;
        tbf_worker_done(v_Job, v_N);
      end loop;
    end process p_Worker;
  end generate g_Workers;

  -- Purpose: Spawn the concurrent cases and print WBSIG after each join.
  p_Main : process
    -- Fault hook: no-op unless fork NVC has TBF_CAP_FAULT and TBF_FAULT_SPEC is set.
    variable v_FaultRc : integer;
    variable h_cfg, h_poll, h_mon, h_w1c, h_a, h_b, h_ba, h_bb, h_st : t_tbf_task;
    variable v_Data : std_logic_vector(31 downto 0);
    variable v_l    : line;

    function f_img(n : integer) return string is
      constant raw : string := integer'image(n);
    begin
      if raw'length > 0 and raw(raw'left) = ' ' then
        return raw(raw'left + 1 to raw'right);
      end if;
      return raw;
    end function f_img;

    procedure p_sig(name : string; n : integer) is
    begin
      write(v_l, string'("WBSIG "));
      write(v_l, name);
      write(v_l, string'(" "));
      write(v_l, f_img(n));
      writeline(output, v_l);
    end procedure p_sig;

  begin
    tbf_init("tb_tbf_wb_tasks");
    v_FaultRc := tbf_fault_load("*");
    w_Rst <= '1';
    await_cycles(w_Clk, 5);
    w_Rst <= '0';
    await_cycles(w_Clk, 2);

    tbf_test("concurrent_cfg_and_poll");
    tbf_wbq_write(w_Clk, 16#04#, 1);
    tbf_wbq_write(w_Clk, 16#00#, 0);
    tbf_spawn(1, 0, h_cfg, "cfg");
    tbf_spawn(2, 0, h_poll, "poll");
    tbf_join(w_Clk, h_cfg);
    tbf_join(w_Clk, h_poll);
    check_eq(tbf_task_result(h_cfg), 8, "cfg result");
    check_eq(tbf_task_result(h_poll), 3, "poll count");
    p_sig("poll_n", tbf_task_result(h_poll));
    p_sig("cfg_period", tbf_task_result(h_cfg));

    tbf_test("irq_monitor_kill");
    w_Rst <= '1';
    await_cycles(w_Clk, 2);
    w_Rst <= '0';
    await_cycles(w_Clk, 2);
    -- Found by verify fault --campaign (stuck008, stuck015): this reset
    -- must clear COUNT and IR, so o_IRQ stays low after IE is written
    -- and before EN, and COUNT reads as 0.
    check_eq(w_IRQ, '0', "o_IRQ low after reset");
    tbf_wbq_expect(w_Clk, 16#0C#, 0, what => "COUNT");
    tbf_wbq_expect(w_Clk, 16#24#, 0, what => "IR");
    tbf_wbq_write(w_Clk, 16#04#, 1);
    tbf_wbq_write(w_Clk, 16#08#, 8);
    tbf_wbq_write(w_Clk, 16#20#, 1);
    check_eq(w_IRQ, '0', "o_IRQ still low after IE, IR was cleared");
    tbf_wbq_write(w_Clk, 16#00#, 0);
    tbf_spawn(3, 0, h_mon, "monitor");
    await_cycles(w_Clk, 2);
    tbf_wbq_write(w_Clk, 16#00#, 1);
    wait_until_eq(w_Clk, w_IRQ, '1', 5 us, "o_IRQ");
    await_cycles(w_Clk, 3);
    tbf_kill(h_mon);
    tbf_join(w_Clk, h_mon);
    check_eq(tbf_task_result(h_mon), 1, "irq count");
    p_sig("irq_count", tbf_task_result(h_mon));
    tbf_spawn(4, 0, h_w1c, "w1c");
    tbf_join(w_Clk, h_w1c);
    check_eq(w_IRQ, '0', "o_IRQ cleared");

    tbf_test("posted_writes");
    tbf_spawn(5, 0, h_a, "post_a");
    tbf_spawn(6, 0, h_b, "post_b");
    tbf_join(w_Clk, h_a);
    tbf_join(w_Clk, h_b);
    tbf_wbq_idle(w_Clk);
    tbf_wbq_read(w_Clk, 16#08#, v_Data);
    check_eq(to_integer(unsigned(v_Data)), 8, "posted PERIOD");
    p_sig("posted_period", to_integer(unsigned(v_Data)));
    p_sig("served", tbf_wbq_served);

    tbf_test("multi_burst");
    tbf_spawn(7, 0, h_ba, "burst_a");
    tbf_spawn(8, 0, h_bb, "burst_b");
    tbf_join(w_Clk, h_ba);
    tbf_join(w_Clk, h_bb);
    check_eq(tbf_task_result(h_ba), 8, "burst_a result");
    check_eq(tbf_task_result(h_bb), 8, "burst_b result");
    p_sig("burst_a", tbf_task_result(h_ba));
    p_sig("burst_b", tbf_task_result(h_bb));
    check_eq(w_BadAck, '0', "timer o_Ack stayed low when STB was low");

    if g_FAULT = 2 then
      tbf_test("burst_timeout");
      tbf_spawn(9, 0, h_st, "burst_stall");
      tbf_join(w_Clk, h_st);
    end if;

    tbf_finish;
    wait;
  end process p_Main;

end architecture RTL;
