--------------------------------------------------------------------------------
-- tb_tbf_ep_axis.vhd
-- axis_src -> 2-deep FIFO -> axis_sink, 32-bit tdata.
-- Pass: 4-byte frame at throttle 0, 5-byte frame (zero-padded last beat) at
-- throttle 50, then expect_none. g_FAIL=1 expects a wrong byte. g_FAIL=2
-- expects a frame that is never sent.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_ep_pkg.all;
use tbf.tbf_ep_axis_pkg.all;

entity tb_tbf_ep_axis is
  generic (
    g_FAIL : natural := 0
  );
end entity tb_tbf_ep_axis;

architecture sim of tb_tbf_ep_axis is

  constant c_Depth : natural := 2;
  constant c_W     : natural := 32;

  type t_beat is record
    d    : std_logic_vector(c_W - 1 downto 0);
    last : std_logic;
  end record;
  type t_mem is array (0 to c_Depth - 1) of t_beat;

  signal clk : std_logic := '0';

  signal s_tvalid : std_logic := '0';
  signal s_tready : std_logic := '0';
  signal s_tlast  : std_logic := '0';
  signal s_tdata  : std_logic_vector(c_W - 1 downto 0) := (others => '0');

  signal m_tvalid : std_logic := '0';
  signal m_tready : std_logic := '0';
  signal m_tlast  : std_logic := '0';
  signal m_tdata  : std_logic_vector(c_W - 1 downto 0) := (others => '0');

begin

  tbf_clk_gen(clk, 10 ns);
  tbf_watchdog(50 ms);

  tbf_ep_axis_src("axis_src", clk, s_tvalid, s_tready, s_tdata, s_tlast, tbf_ep_done_sig, 0);
  tbf_ep_axis_sink("axis_sink", clk, m_tvalid, m_tready, m_tdata, m_tlast, tbf_ep_done_sig, 0);

  p_Fifo : process
    variable mem   : t_mem := (others => (d => (others => '0'), last => '0'));
    variable v_wr  : natural range 0 to c_Depth - 1 := 0;
    variable v_rd  : natural range 0 to c_Depth - 1 := 0;
    variable v_cnt : natural range 0 to c_Depth := 0;
    variable v_in  : boolean;
    variable v_out : boolean;
  begin
    s_tready <= '0';
    m_tvalid <= '0';
    m_tlast  <= '0';
    m_tdata  <= (others => '0');
    wait until rising_edge(clk);
    loop
      v_in := s_tvalid = '1' and s_tready = '1';
      v_out := m_tvalid = '1' and m_tready = '1';
      if v_out then
        v_cnt := v_cnt - 1;
        if v_rd = c_Depth - 1 then
          v_rd := 0;
        else
          v_rd := v_rd + 1;
        end if;
      end if;
      if v_in then
        mem(v_wr).d := s_tdata;
        mem(v_wr).last := s_tlast;
        if v_wr = c_Depth - 1 then
          v_wr := 0;
        else
          v_wr := v_wr + 1;
        end if;
        v_cnt := v_cnt + 1;
      end if;
      if v_cnt < c_Depth then
        s_tready <= '1';
      else
        s_tready <= '0';
      end if;
      if v_cnt > 0 then
        m_tvalid <= '1';
        m_tdata  <= mem(v_rd).d;
        m_tlast  <= mem(v_rd).last;
      else
        m_tvalid <= '0';
        m_tlast  <= '0';
      end if;
      wait until rising_edge(clk);
    end loop;
  end process p_Fifo;

  p_Main : process
  begin
    tbf_init("tb_tbf_ep_axis");
    tbf_test("axis");
    tbf_ep_clear_all;

    tbf_ep_cmd("axis_src", "send 01020304 0");
    tbf_ep_cmd("axis_sink", "expect 01020304 100000");
    tbf_ep_cmd("axis_src", "send a1b2c3d4e5 50");
    if g_FAIL = 1 then
      tbf_ep_cmd("axis_sink", "expect a1b2c3d4e6 100000");
    else
      tbf_ep_cmd("axis_sink", "expect a1b2c3d4e5 100000");
    end if;
    tbf_ep_cmd("axis_sink", "expect_none 200");
    if g_FAIL = 2 then
      tbf_ep_cmd("axis_sink", "expect ffeeddcc 2000");
    end if;

    tbf_ep_wait_all_idle(2 ms);
    -- two frames, each posted by the source and the sink
    check_eq(tbf_evt_count, 4, "frame events");
    tbf_finish;
    wait;
  end process p_Main;

end architecture sim;
