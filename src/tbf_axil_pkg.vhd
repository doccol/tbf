--------------------------------------------------------------------------------
-- tbf_axil_pkg.vhd
-- 32-bit AXI4-Lite master BFM (library tbf): record API (t_tbf_axil_m2s /
-- t_tbf_axil_s2m) and flat-pin overloads (unconstrained awaddr/araddr so narrow
-- slave address ports connect directly without slicing).
-- Independent channel handshakes: AW and W assert together and clear on their
-- own *ready rising edges, then B completes on bvalid. AR clears on arready,
-- then R completes on rvalid. Every wait saves and restores cur_task.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

use work.tbf_pkg.all;

package tbf_axil_pkg is

  constant c_axil_resp_okay   : std_logic_vector(1 downto 0) := "00";
  constant c_axil_resp_exokay : std_logic_vector(1 downto 0) := "01";
  constant c_axil_resp_slverr : std_logic_vector(1 downto 0) := "10";
  constant c_axil_resp_decerr : std_logic_vector(1 downto 0) := "11";

  type t_tbf_axil_m2s is record
    awaddr  : std_logic_vector(31 downto 0);
    awprot  : std_logic_vector(2 downto 0);
    awvalid : std_logic;
    wdata   : std_logic_vector(31 downto 0);
    wstrb   : std_logic_vector(3 downto 0);
    wvalid  : std_logic;
    bready  : std_logic;
    araddr  : std_logic_vector(31 downto 0);
    arprot  : std_logic_vector(2 downto 0);
    arvalid : std_logic;
    rready  : std_logic;
  end record;

  type t_tbf_axil_s2m is record
    awready : std_logic;
    wready  : std_logic;
    bresp   : std_logic_vector(1 downto 0);
    bvalid  : std_logic;
    arready : std_logic;
    rdata   : std_logic_vector(31 downto 0);
    rresp   : std_logic_vector(1 downto 0);
    rvalid  : std_logic;
  end record;

  constant c_tbf_axil_idle : t_tbf_axil_m2s := (
    awaddr  => (others => '0'),
    awprot  => (others => '0'),
    awvalid => '0',
    wdata   => (others => '0'),
    wstrb   => (others => '0'),
    wvalid  => '0',
    bready  => '0',
    araddr  => (others => '0'),
    arprot  => (others => '0'),
    arvalid => '0',
    rready  => '0'
  );

  constant c_tbf_axil_s2m_idle : t_tbf_axil_s2m := (
    awready => '0',
    wready  => '0',
    bresp   => "00",
    bvalid  => '0',
    arready => '0',
    rdata   => (others => '0'),
    rresp   => "00",
    rvalid  => '0'
  );

  -- Low-level engine shared with tbf_axilq_pkg. Does not call tbf_fail.
  procedure tbf_axil_txn_write (
    signal clk    : in  std_logic;
    signal m2s    : out t_tbf_axil_m2s;
    signal s2m    : in  t_tbf_axil_s2m;
    addr          : natural;
    data          : std_logic_vector(31 downto 0);
    wstrb         : std_logic_vector(3 downto 0);
    prot          : std_logic_vector(2 downto 0);
    timeout       : natural;
    keep_task     : boolean;
    variable resp : out std_logic_vector(1 downto 0);
    variable ok   : out boolean
  );

  procedure tbf_axil_txn_read (
    signal clk     : in  std_logic;
    signal m2s     : out t_tbf_axil_m2s;
    signal s2m     : in  t_tbf_axil_s2m;
    addr           : natural;
    prot           : std_logic_vector(2 downto 0);
    timeout        : natural;
    keep_task      : boolean;
    variable rdata : out std_logic_vector(31 downto 0);
    variable resp  : out std_logic_vector(1 downto 0);
    variable ok    : out boolean
  );

  -- Record-based master API
  procedure tbf_axil_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_axil_m2s;
    signal s2m  : in  t_tbf_axil_s2m;
    addr        : natural;
    data        : std_logic_vector(31 downto 0);
    wstrb       : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    exp_resp    : std_logic_vector(1 downto 0) := c_axil_resp_okay;
    prot        : std_logic_vector(2 downto 0) := "000"
  );

  procedure tbf_axil_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_axil_m2s;
    signal s2m  : in  t_tbf_axil_s2m;
    addr        : natural;
    data        : natural;
    wstrb       : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    exp_resp    : std_logic_vector(1 downto 0) := c_axil_resp_okay;
    prot        : std_logic_vector(2 downto 0) := "000"
  );

  procedure tbf_axil_read (
    signal clk    : in  std_logic;
    signal m2s    : out t_tbf_axil_m2s;
    signal s2m    : in  t_tbf_axil_s2m;
    addr          : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout       : natural := 64;
    what          : string := "";
    exp_resp      : std_logic_vector(1 downto 0) := c_axil_resp_okay;
    prot          : std_logic_vector(2 downto 0) := "000"
  );

  procedure tbf_axil_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_axil_m2s;
    signal s2m  : in  t_tbf_axil_s2m;
    addr        : natural;
    expected    : std_logic_vector(31 downto 0);
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := "";
    timeout     : natural := 64
  );

  procedure tbf_axil_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_axil_m2s;
    signal s2m  : in  t_tbf_axil_s2m;
    addr        : natural;
    expected    : natural;
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := "";
    timeout     : natural := 64
  );

  -- Flat-pin overloads (unconstrained awaddr/araddr for direct DUT port wiring)
  procedure tbf_axil_write (
    signal clk     : in  std_logic;
    signal awaddr  : out std_logic_vector;
    signal awvalid : out std_logic;
    signal awready : in  std_logic;
    signal wdata   : out std_logic_vector(31 downto 0);
    signal wstrb   : out std_logic_vector(3 downto 0);
    signal wvalid  : out std_logic;
    signal wready  : in  std_logic;
    signal bresp   : in  std_logic_vector(1 downto 0);
    signal bvalid  : in  std_logic;
    signal bready  : out std_logic;
    reg_addr       : natural;
    data           : std_logic_vector(31 downto 0);
    strb           : std_logic_vector(3 downto 0) := "1111";
    timeout        : natural := 64;
    what           : string := "";
    exp_resp       : std_logic_vector(1 downto 0) := c_axil_resp_okay
  );

  procedure tbf_axil_write (
    signal clk     : in  std_logic;
    signal awaddr  : out std_logic_vector;
    signal awvalid : out std_logic;
    signal awready : in  std_logic;
    signal wdata   : out std_logic_vector(31 downto 0);
    signal wstrb   : out std_logic_vector(3 downto 0);
    signal wvalid  : out std_logic;
    signal wready  : in  std_logic;
    signal bresp   : in  std_logic_vector(1 downto 0);
    signal bvalid  : in  std_logic;
    signal bready  : out std_logic;
    reg_addr       : natural;
    data           : natural;
    strb           : std_logic_vector(3 downto 0) := "1111";
    timeout        : natural := 64;
    what           : string := "";
    exp_resp       : std_logic_vector(1 downto 0) := c_axil_resp_okay
  );

  procedure tbf_axil_read (
    signal clk     : in  std_logic;
    signal araddr  : out std_logic_vector;
    signal arvalid : out std_logic;
    signal arready : in  std_logic;
    signal rdata   : in  std_logic_vector(31 downto 0);
    signal rresp   : in  std_logic_vector(1 downto 0);
    signal rvalid  : in  std_logic;
    signal rready  : out std_logic;
    reg_addr       : natural;
    variable data  : out std_logic_vector(31 downto 0);
    timeout        : natural := 64;
    what           : string := "";
    exp_resp       : std_logic_vector(1 downto 0) := c_axil_resp_okay
  );

  procedure tbf_axil_expect (
    signal clk     : in  std_logic;
    signal araddr  : out std_logic_vector;
    signal arvalid : out std_logic;
    signal arready : in  std_logic;
    signal rdata   : in  std_logic_vector(31 downto 0);
    signal rresp   : in  std_logic_vector(1 downto 0);
    signal rvalid  : in  std_logic;
    signal rready  : out std_logic;
    reg_addr       : natural;
    expected       : std_logic_vector(31 downto 0);
    mask           : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what           : string := "";
    timeout        : natural := 64
  );

  procedure tbf_axil_expect (
    signal clk     : in  std_logic;
    signal araddr  : out std_logic_vector;
    signal arvalid : out std_logic;
    signal arready : in  std_logic;
    signal rdata   : in  std_logic_vector(31 downto 0);
    signal rresp   : in  std_logic_vector(1 downto 0);
    signal rvalid  : in  std_logic;
    signal rready  : out std_logic;
    reg_addr       : natural;
    expected       : natural;
    mask           : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what           : string := "";
    timeout        : natural := 64
  );

end package tbf_axil_pkg;

package body tbf_axil_pkg is

  function f_hex8 (n : natural) return string is
    constant c_Hex : string := "0123456789ABCDEF";
    variable v : natural := n;
    variable s : string(1 to 8);
  begin
    for i in 8 downto 1 loop
      s(i) := c_Hex((v mod 16) + 1);
      v := v / 16;
    end loop;
    return s;
  end function f_hex8;

  function f_what (addr : natural; what : string) return string is
  begin
    if what'length = 0 then
      return "axil[0x" & f_hex8(addr) & "]";
    end if;
    return what;
  end function f_what;

  procedure p_edge_keep_task (signal clk : in std_logic) is
    variable id    : natural;
    variable saved : line;
  begin
    id := tbf_ctrl.cur_task_id;
    saved := new string'(tbf_ctrl.cur_task);
    wait until rising_edge(clk);
    if saved = null then
      tbf_ctrl.set_task(id, "");
    else
      tbf_ctrl.set_task(id, saved.all);
      deallocate(saved);
    end if;
  end procedure p_edge_keep_task;

  procedure tbf_axil_txn_write (
    signal clk    : in  std_logic;
    signal m2s    : out t_tbf_axil_m2s;
    signal s2m    : in  t_tbf_axil_s2m;
    addr          : natural;
    data          : std_logic_vector(31 downto 0);
    wstrb         : std_logic_vector(3 downto 0);
    prot          : std_logic_vector(2 downto 0);
    timeout       : natural;
    keep_task     : boolean;
    variable resp : out std_logic_vector(1 downto 0);
    variable ok   : out boolean
  ) is
    variable v_aw_done : boolean := false;
    variable v_w_done  : boolean := false;
    variable v_b_done  : boolean := false;
    variable v_stall   : natural := 0;
    variable v_prog    : boolean;
    variable v_addr32  : std_logic_vector(31 downto 0);
  begin
    resp := "00";
    ok := false;
    v_addr32 := std_logic_vector(to_unsigned(addr, 32));
    m2s <= (
      awaddr  => v_addr32,
      awprot  => prot,
      awvalid => '1',
      wdata   => data,
      wstrb   => wstrb,
      wvalid  => '1',
      bready  => '1',
      araddr  => (others => '0'),
      arprot  => (others => '0'),
      arvalid => '0',
      rready  => '0'
    );
    while not (v_aw_done and v_w_done and v_b_done) loop
      if keep_task then
        p_edge_keep_task(clk);
      else
        wait until rising_edge(clk);
      end if;
      v_prog := false;
      if not v_aw_done and s2m.awready = '1' then
        v_aw_done := true;
        v_prog := true;
        m2s.awvalid <= '0';
        m2s.awaddr  <= (others => '0');
        m2s.awprot  <= (others => '0');
      end if;
      if not v_w_done and s2m.wready = '1' then
        v_w_done := true;
        v_prog := true;
        m2s.wvalid <= '0';
        m2s.wdata  <= (others => '0');
        m2s.wstrb  <= (others => '0');
      end if;
      if not v_b_done and s2m.bvalid = '1' then
        v_b_done := true;
        v_prog := true;
        resp := s2m.bresp;
        m2s.bready <= '0';
      end if;
      if not (v_aw_done and v_w_done and v_b_done) and not v_prog then
        v_stall := v_stall + 1;
        if v_stall >= timeout then
          m2s <= c_tbf_axil_idle;
          return;
        end if;
      end if;
    end loop;
    m2s <= c_tbf_axil_idle;
    ok := true;
  end procedure tbf_axil_txn_write;

  procedure tbf_axil_txn_read (
    signal clk     : in  std_logic;
    signal m2s     : out t_tbf_axil_m2s;
    signal s2m     : in  t_tbf_axil_s2m;
    addr           : natural;
    prot           : std_logic_vector(2 downto 0);
    timeout        : natural;
    keep_task      : boolean;
    variable rdata : out std_logic_vector(31 downto 0);
    variable resp  : out std_logic_vector(1 downto 0);
    variable ok    : out boolean
  ) is
    variable v_ar_done : boolean := false;
    variable v_r_done  : boolean := false;
    variable v_stall   : natural := 0;
    variable v_prog    : boolean;
    variable v_addr32  : std_logic_vector(31 downto 0);
  begin
    rdata := (others => 'X');
    resp := "00";
    ok := false;
    v_addr32 := std_logic_vector(to_unsigned(addr, 32));
    m2s <= (
      awaddr  => (others => '0'),
      awprot  => (others => '0'),
      awvalid => '0',
      wdata   => (others => '0'),
      wstrb   => (others => '0'),
      wvalid  => '0',
      bready  => '0',
      araddr  => v_addr32,
      arprot  => prot,
      arvalid => '1',
      rready  => '1'
    );
    while not (v_ar_done and v_r_done) loop
      if keep_task then
        p_edge_keep_task(clk);
      else
        wait until rising_edge(clk);
      end if;
      v_prog := false;
      if not v_ar_done and s2m.arready = '1' then
        v_ar_done := true;
        v_prog := true;
        m2s.arvalid <= '0';
        m2s.araddr  <= (others => '0');
        m2s.arprot  <= (others => '0');
      end if;
      if not v_r_done and s2m.rvalid = '1' then
        v_r_done := true;
        v_prog := true;
        rdata := s2m.rdata;
        resp := s2m.rresp;
        m2s.rready <= '0';
      end if;
      if not (v_ar_done and v_r_done) and not v_prog then
        v_stall := v_stall + 1;
        if v_stall >= timeout then
          m2s <= c_tbf_axil_idle;
          return;
        end if;
      end if;
    end loop;
    m2s <= c_tbf_axil_idle;
    ok := true;
  end procedure tbf_axil_txn_read;

  procedure tbf_axil_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_axil_m2s;
    signal s2m  : in  t_tbf_axil_s2m;
    addr        : natural;
    data        : std_logic_vector(31 downto 0);
    wstrb       : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    exp_resp    : std_logic_vector(1 downto 0) := c_axil_resp_okay;
    prot        : std_logic_vector(2 downto 0) := "000"
  ) is
    variable v_resp : std_logic_vector(1 downto 0);
    variable v_ok   : boolean;
  begin
    tbf_axil_txn_write(clk, m2s, s2m, addr, data, wstrb, prot, timeout, true, v_resp, v_ok);
    if not v_ok then
      tbf_fail("axil write timeout at addr 0x" & f_hex8(addr));
      return;
    end if;
    if v_resp /= exp_resp then
      check_eq(v_resp, exp_resp, f_what(addr, what) & ".bresp");
    end if;
  end procedure tbf_axil_write;

  procedure tbf_axil_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_axil_m2s;
    signal s2m  : in  t_tbf_axil_s2m;
    addr        : natural;
    data        : natural;
    wstrb       : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    exp_resp    : std_logic_vector(1 downto 0) := c_axil_resp_okay;
    prot        : std_logic_vector(2 downto 0) := "000"
  ) is
  begin
    tbf_axil_write(
      clk, m2s, s2m, addr, std_logic_vector(to_unsigned(data, 32)),
      wstrb, timeout, what, exp_resp, prot
    );
  end procedure tbf_axil_write;

  procedure tbf_axil_read (
    signal clk    : in  std_logic;
    signal m2s    : out t_tbf_axil_m2s;
    signal s2m    : in  t_tbf_axil_s2m;
    addr          : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout       : natural := 64;
    what          : string := "";
    exp_resp      : std_logic_vector(1 downto 0) := c_axil_resp_okay;
    prot          : std_logic_vector(2 downto 0) := "000"
  ) is
    variable v_resp : std_logic_vector(1 downto 0);
    variable v_ok   : boolean;
  begin
    tbf_axil_txn_read(clk, m2s, s2m, addr, prot, timeout, true, data, v_resp, v_ok);
    if not v_ok then
      tbf_fail("axil read timeout at addr 0x" & f_hex8(addr));
      return;
    end if;
    if v_resp /= exp_resp then
      check_eq(v_resp, exp_resp, f_what(addr, what) & ".rresp");
    end if;
  end procedure tbf_axil_read;

  procedure tbf_axil_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_axil_m2s;
    signal s2m  : in  t_tbf_axil_s2m;
    addr        : natural;
    expected    : std_logic_vector(31 downto 0);
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := "";
    timeout     : natural := 64
  ) is
    variable v_got : std_logic_vector(31 downto 0);
  begin
    tbf_axil_read(clk, m2s, s2m, addr, v_got, timeout, what);
    check_eq(v_got and mask, expected and mask, f_what(addr, what));
  end procedure tbf_axil_expect;

  procedure tbf_axil_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_axil_m2s;
    signal s2m  : in  t_tbf_axil_s2m;
    addr        : natural;
    expected    : natural;
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := "";
    timeout     : natural := 64
  ) is
  begin
    tbf_axil_expect(
      clk, m2s, s2m, addr, std_logic_vector(to_unsigned(expected, 32)),
      mask, what, timeout
    );
  end procedure tbf_axil_expect;

  -- Flat-pin overloads
  procedure tbf_axil_write (
    signal clk     : in  std_logic;
    signal awaddr  : out std_logic_vector;
    signal awvalid : out std_logic;
    signal awready : in  std_logic;
    signal wdata   : out std_logic_vector(31 downto 0);
    signal wstrb   : out std_logic_vector(3 downto 0);
    signal wvalid  : out std_logic;
    signal wready  : in  std_logic;
    signal bresp   : in  std_logic_vector(1 downto 0);
    signal bvalid  : in  std_logic;
    signal bready  : out std_logic;
    reg_addr       : natural;
    data           : std_logic_vector(31 downto 0);
    strb           : std_logic_vector(3 downto 0) := "1111";
    timeout        : natural := 64;
    what           : string := "";
    exp_resp       : std_logic_vector(1 downto 0) := c_axil_resp_okay
  ) is
    variable v_aw_done : boolean := false;
    variable v_w_done  : boolean := false;
    variable v_b_done  : boolean := false;
    variable v_stall   : natural := 0;
    variable v_prog    : boolean;
    variable v_resp    : std_logic_vector(1 downto 0) := "00";
  begin
    awaddr  <= std_logic_vector(to_unsigned(reg_addr, awaddr'length));
    awvalid <= '1';
    wdata   <= data;
    wstrb   <= strb;
    wvalid  <= '1';
    bready  <= '1';
    while not (v_aw_done and v_w_done and v_b_done) loop
      p_edge_keep_task(clk);
      v_prog := false;
      if not v_aw_done and awready = '1' then
        v_aw_done := true;
        v_prog := true;
        awvalid <= '0';
        awaddr  <= (awaddr'range => '0');
      end if;
      if not v_w_done and wready = '1' then
        v_w_done := true;
        v_prog := true;
        wvalid <= '0';
        wdata  <= (others => '0');
        wstrb  <= (others => '0');
      end if;
      if not v_b_done and bvalid = '1' then
        v_b_done := true;
        v_prog := true;
        v_resp := bresp;
        bready <= '0';
      end if;
      if not (v_aw_done and v_w_done and v_b_done) and not v_prog then
        v_stall := v_stall + 1;
        if v_stall >= timeout then
          awvalid <= '0';
          awaddr  <= (awaddr'range => '0');
          wvalid  <= '0';
          wdata   <= (others => '0');
          wstrb   <= (others => '0');
          bready  <= '0';
          tbf_fail("axil write timeout at addr 0x" & f_hex8(reg_addr));
          return;
        end if;
      end if;
    end loop;
    if v_resp /= exp_resp then
      check_eq(v_resp, exp_resp, f_what(reg_addr, what) & ".bresp");
    end if;
  end procedure tbf_axil_write;

  procedure tbf_axil_write (
    signal clk     : in  std_logic;
    signal awaddr  : out std_logic_vector;
    signal awvalid : out std_logic;
    signal awready : in  std_logic;
    signal wdata   : out std_logic_vector(31 downto 0);
    signal wstrb   : out std_logic_vector(3 downto 0);
    signal wvalid  : out std_logic;
    signal wready  : in  std_logic;
    signal bresp   : in  std_logic_vector(1 downto 0);
    signal bvalid  : in  std_logic;
    signal bready  : out std_logic;
    reg_addr       : natural;
    data           : natural;
    strb           : std_logic_vector(3 downto 0) := "1111";
    timeout        : natural := 64;
    what           : string := "";
    exp_resp       : std_logic_vector(1 downto 0) := c_axil_resp_okay
  ) is
  begin
    tbf_axil_write(
      clk, awaddr, awvalid, awready, wdata, wstrb, wvalid, wready,
      bresp, bvalid, bready, reg_addr, std_logic_vector(to_unsigned(data, 32)),
      strb, timeout, what, exp_resp
    );
  end procedure tbf_axil_write;

  procedure tbf_axil_read (
    signal clk     : in  std_logic;
    signal araddr  : out std_logic_vector;
    signal arvalid : out std_logic;
    signal arready : in  std_logic;
    signal rdata   : in  std_logic_vector(31 downto 0);
    signal rresp   : in  std_logic_vector(1 downto 0);
    signal rvalid  : in  std_logic;
    signal rready  : out std_logic;
    reg_addr       : natural;
    variable data  : out std_logic_vector(31 downto 0);
    timeout        : natural := 64;
    what           : string := "";
    exp_resp       : std_logic_vector(1 downto 0) := c_axil_resp_okay
  ) is
    variable v_ar_done : boolean := false;
    variable v_r_done  : boolean := false;
    variable v_stall   : natural := 0;
    variable v_prog    : boolean;
    variable v_resp    : std_logic_vector(1 downto 0) := "00";
  begin
    data    := (others => 'X');
    araddr  <= std_logic_vector(to_unsigned(reg_addr, araddr'length));
    arvalid <= '1';
    rready  <= '1';
    while not (v_ar_done and v_r_done) loop
      p_edge_keep_task(clk);
      v_prog := false;
      if not v_ar_done and arready = '1' then
        v_ar_done := true;
        v_prog := true;
        arvalid <= '0';
        araddr  <= (araddr'range => '0');
      end if;
      if not v_r_done and rvalid = '1' then
        v_r_done := true;
        v_prog := true;
        data := rdata;
        v_resp := rresp;
        rready <= '0';
      end if;
      if not (v_ar_done and v_r_done) and not v_prog then
        v_stall := v_stall + 1;
        if v_stall >= timeout then
          arvalid <= '0';
          araddr  <= (araddr'range => '0');
          rready  <= '0';
          tbf_fail("axil read timeout at addr 0x" & f_hex8(reg_addr));
          return;
        end if;
      end if;
    end loop;
    if v_resp /= exp_resp then
      check_eq(v_resp, exp_resp, f_what(reg_addr, what) & ".rresp");
    end if;
  end procedure tbf_axil_read;

  procedure tbf_axil_expect (
    signal clk     : in  std_logic;
    signal araddr  : out std_logic_vector;
    signal arvalid : out std_logic;
    signal arready : in  std_logic;
    signal rdata   : in  std_logic_vector(31 downto 0);
    signal rresp   : in  std_logic_vector(1 downto 0);
    signal rvalid  : in  std_logic;
    signal rready  : out std_logic;
    reg_addr       : natural;
    expected       : std_logic_vector(31 downto 0);
    mask           : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what           : string := "";
    timeout        : natural := 64
  ) is
    variable v_got : std_logic_vector(31 downto 0);
  begin
    tbf_axil_read(clk, araddr, arvalid, arready, rdata, rresp, rvalid, rready, reg_addr, v_got, timeout, what);
    check_eq(v_got and mask, expected and mask, f_what(reg_addr, what));
  end procedure tbf_axil_expect;

  procedure tbf_axil_expect (
    signal clk     : in  std_logic;
    signal araddr  : out std_logic_vector;
    signal arvalid : out std_logic;
    signal arready : in  std_logic;
    signal rdata   : in  std_logic_vector(31 downto 0);
    signal rresp   : in  std_logic_vector(1 downto 0);
    signal rvalid  : in  std_logic;
    signal rready  : out std_logic;
    reg_addr       : natural;
    expected       : natural;
    mask           : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what           : string := "";
    timeout        : natural := 64
  ) is
  begin
    tbf_axil_expect(
      clk, araddr, arvalid => arvalid, arready => arready,
      rdata => rdata, rresp => rresp, rvalid => rvalid, rready => rready,
      reg_addr => reg_addr, expected => std_logic_vector(to_unsigned(expected, 32)),
      mask => mask, what => what, timeout => timeout
    );
  end procedure tbf_axil_expect;

end package body tbf_axil_pkg;
