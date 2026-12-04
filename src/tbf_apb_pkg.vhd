--------------------------------------------------------------------------------
-- tbf_apb_pkg.vhd
-- 32-bit APB master BFM (library tbf): record API (t_tbf_apb_m2s /
-- t_tbf_apb_s2m) and flat-pin overloads (unconstrained paddr so a narrow
-- slave address port connects directly). APB3 PSLVERR, APB4 PSTRB and PPROT.
-- One transfer is SETUP (psel=1, penable=0) for a single rising edge, then
-- ACCESS (penable=1) held until pready=1. PREADY during SETUP is not a
-- completion. prdata and pslverr are sampled on the completing edge.
-- Every wait saves and restores cur_task.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.tbf_pkg.all;

package tbf_apb_pkg is

  constant c_apb_resp_ok  : std_logic := '0';
  constant c_apb_resp_err : std_logic := '1';

  type t_tbf_apb_m2s is record
    paddr   : std_logic_vector(31 downto 0);
    pprot   : std_logic_vector(2 downto 0);
    psel    : std_logic;
    penable : std_logic;
    pwrite  : std_logic;
    pwdata  : std_logic_vector(31 downto 0);
    pstrb   : std_logic_vector(3 downto 0);
  end record;

  type t_tbf_apb_s2m is record
    pready  : std_logic;
    prdata  : std_logic_vector(31 downto 0);
    pslverr : std_logic;
  end record;

  constant c_tbf_apb_idle : t_tbf_apb_m2s := (
    paddr   => (others => '0'),
    pprot   => (others => '0'),
    psel    => '0',
    penable => '0',
    pwrite  => '0',
    pwdata  => (others => '0'),
    pstrb   => (others => '0')
  );

  constant c_tbf_apb_s2m_idle : t_tbf_apb_s2m := (
    pready  => '0',
    prdata  => (others => '0'),
    pslverr => '0'
  );

  -- Low-level engine. Does not call tbf_fail. keep_task false leaves the
  -- current task name alone (a bus owner must not rewrite a worker's name).
  procedure tbf_apb_txn_write (
    signal clk    : in  std_logic;
    signal m2s    : out t_tbf_apb_m2s;
    signal s2m    : in  t_tbf_apb_s2m;
    addr          : natural;
    data          : std_logic_vector(31 downto 0);
    strb          : std_logic_vector(3 downto 0);
    prot          : std_logic_vector(2 downto 0);
    timeout       : natural;
    keep_task     : boolean;
    variable resp : out std_logic;
    variable ok   : out boolean
  );

  procedure tbf_apb_txn_read (
    signal clk     : in  std_logic;
    signal m2s     : out t_tbf_apb_m2s;
    signal s2m     : in  t_tbf_apb_s2m;
    addr           : natural;
    prot           : std_logic_vector(2 downto 0);
    timeout        : natural;
    keep_task      : boolean;
    variable rdata : out std_logic_vector(31 downto 0);
    variable resp  : out std_logic;
    variable ok    : out boolean
  );

  -- Record-based master API
  procedure tbf_apb_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_apb_m2s;
    signal s2m  : in  t_tbf_apb_s2m;
    addr        : natural;
    data        : std_logic_vector(31 downto 0);
    strb        : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    exp_slverr  : std_logic := c_apb_resp_ok;
    prot        : std_logic_vector(2 downto 0) := "000"
  );

  procedure tbf_apb_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_apb_m2s;
    signal s2m  : in  t_tbf_apb_s2m;
    addr        : natural;
    data        : natural;
    strb        : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    exp_slverr  : std_logic := c_apb_resp_ok;
    prot        : std_logic_vector(2 downto 0) := "000"
  );

  procedure tbf_apb_read (
    signal clk    : in  std_logic;
    signal m2s    : out t_tbf_apb_m2s;
    signal s2m    : in  t_tbf_apb_s2m;
    addr          : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout       : natural := 64;
    what          : string := "";
    exp_slverr    : std_logic := c_apb_resp_ok;
    prot          : std_logic_vector(2 downto 0) := "000"
  );

  procedure tbf_apb_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_apb_m2s;
    signal s2m  : in  t_tbf_apb_s2m;
    addr        : natural;
    expected    : std_logic_vector(31 downto 0);
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := "";
    timeout     : natural := 64
  );

  procedure tbf_apb_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_apb_m2s;
    signal s2m  : in  t_tbf_apb_s2m;
    addr        : natural;
    expected    : natural;
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := "";
    timeout     : natural := 64
  );

  -- Flat-pin overloads (unconstrained paddr for direct DUT port wiring)
  procedure tbf_apb_write (
    signal clk     : in  std_logic;
    signal paddr   : out std_logic_vector;
    signal pprot   : out std_logic_vector(2 downto 0);
    signal psel    : out std_logic;
    signal penable : out std_logic;
    signal pwrite  : out std_logic;
    signal pwdata  : out std_logic_vector(31 downto 0);
    signal pstrb   : out std_logic_vector(3 downto 0);
    signal pready  : in  std_logic;
    signal pslverr : in  std_logic;
    reg_addr       : natural;
    data           : std_logic_vector(31 downto 0);
    strb           : std_logic_vector(3 downto 0) := "1111";
    timeout        : natural := 64;
    what           : string := "";
    exp_slverr     : std_logic := c_apb_resp_ok;
    prot           : std_logic_vector(2 downto 0) := "000"
  );

  procedure tbf_apb_write (
    signal clk     : in  std_logic;
    signal paddr   : out std_logic_vector;
    signal pprot   : out std_logic_vector(2 downto 0);
    signal psel    : out std_logic;
    signal penable : out std_logic;
    signal pwrite  : out std_logic;
    signal pwdata  : out std_logic_vector(31 downto 0);
    signal pstrb   : out std_logic_vector(3 downto 0);
    signal pready  : in  std_logic;
    signal pslverr : in  std_logic;
    reg_addr       : natural;
    data           : natural;
    strb           : std_logic_vector(3 downto 0) := "1111";
    timeout        : natural := 64;
    what           : string := "";
    exp_slverr     : std_logic := c_apb_resp_ok;
    prot           : std_logic_vector(2 downto 0) := "000"
  );

  procedure tbf_apb_read (
    signal clk     : in  std_logic;
    signal paddr   : out std_logic_vector;
    signal pprot   : out std_logic_vector(2 downto 0);
    signal psel    : out std_logic;
    signal penable : out std_logic;
    signal pwrite  : out std_logic;
    signal pwdata  : out std_logic_vector(31 downto 0);
    signal pstrb   : out std_logic_vector(3 downto 0);
    signal pready  : in  std_logic;
    signal prdata  : in  std_logic_vector(31 downto 0);
    signal pslverr : in  std_logic;
    reg_addr       : natural;
    variable data  : out std_logic_vector(31 downto 0);
    timeout        : natural := 64;
    what           : string := "";
    exp_slverr     : std_logic := c_apb_resp_ok;
    prot           : std_logic_vector(2 downto 0) := "000"
  );

  procedure tbf_apb_expect (
    signal clk     : in  std_logic;
    signal paddr   : out std_logic_vector;
    signal pprot   : out std_logic_vector(2 downto 0);
    signal psel    : out std_logic;
    signal penable : out std_logic;
    signal pwrite  : out std_logic;
    signal pwdata  : out std_logic_vector(31 downto 0);
    signal pstrb   : out std_logic_vector(3 downto 0);
    signal pready  : in  std_logic;
    signal prdata  : in  std_logic_vector(31 downto 0);
    signal pslverr : in  std_logic;
    reg_addr       : natural;
    expected       : std_logic_vector(31 downto 0);
    mask           : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what           : string := "";
    timeout        : natural := 64
  );

  procedure tbf_apb_expect (
    signal clk     : in  std_logic;
    signal paddr   : out std_logic_vector;
    signal pprot   : out std_logic_vector(2 downto 0);
    signal psel    : out std_logic;
    signal penable : out std_logic;
    signal pwrite  : out std_logic;
    signal pwdata  : out std_logic_vector(31 downto 0);
    signal pstrb   : out std_logic_vector(3 downto 0);
    signal pready  : in  std_logic;
    signal prdata  : in  std_logic_vector(31 downto 0);
    signal pslverr : in  std_logic;
    reg_addr       : natural;
    expected       : natural;
    mask           : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what           : string := "";
    timeout        : natural := 64
  );

end package tbf_apb_pkg;

package body tbf_apb_pkg is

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
      return "apb[0x" & f_hex8(addr) & "]";
    end if;
    return what;
  end function f_what;

  procedure p_edge (signal clk : in std_logic; keep_task : boolean) is
  begin
    if keep_task then
      await_rising(clk);
    else
      wait until rising_edge(clk);
    end if;
  end procedure p_edge;

  procedure p_note_slverr (resp : std_logic; exp_slverr : std_logic; addr : natural; what : string) is
  begin
    if resp /= exp_slverr then
      check_eq(resp, exp_slverr, f_what(addr, what) & ".pslverr");
    end if;
  end procedure p_note_slverr;

  procedure tbf_apb_txn_write (
    signal clk    : in  std_logic;
    signal m2s    : out t_tbf_apb_m2s;
    signal s2m    : in  t_tbf_apb_s2m;
    addr          : natural;
    data          : std_logic_vector(31 downto 0);
    strb          : std_logic_vector(3 downto 0);
    prot          : std_logic_vector(2 downto 0);
    timeout       : natural;
    keep_task     : boolean;
    variable resp : out std_logic;
    variable ok   : out boolean
  ) is
    variable v_stall : natural := 0;
  begin
    resp := '0';
    ok := false;
    m2s <= (
      paddr   => std_logic_vector(to_unsigned(addr, 32)),
      pprot   => prot,
      psel    => '1',
      penable => '0',
      pwrite  => '1',
      pwdata  => data,
      pstrb   => strb
    );
    p_edge(clk, keep_task);
    m2s.penable <= '1';
    loop
      p_edge(clk, keep_task);
      if s2m.pready = '1' then
        resp := s2m.pslverr;
        ok := true;
        exit;
      end if;
      v_stall := v_stall + 1;
      if v_stall >= timeout then
        m2s <= c_tbf_apb_idle;
        return;
      end if;
    end loop;
    m2s <= c_tbf_apb_idle;
  end procedure tbf_apb_txn_write;

  procedure tbf_apb_txn_read (
    signal clk     : in  std_logic;
    signal m2s     : out t_tbf_apb_m2s;
    signal s2m     : in  t_tbf_apb_s2m;
    addr           : natural;
    prot           : std_logic_vector(2 downto 0);
    timeout        : natural;
    keep_task      : boolean;
    variable rdata : out std_logic_vector(31 downto 0);
    variable resp  : out std_logic;
    variable ok    : out boolean
  ) is
    variable v_stall : natural := 0;
  begin
    rdata := (others => 'X');
    resp := '0';
    ok := false;
    m2s <= (
      paddr   => std_logic_vector(to_unsigned(addr, 32)),
      pprot   => prot,
      psel    => '1',
      penable => '0',
      pwrite  => '0',
      pwdata  => (others => '0'),
      pstrb   => (others => '0')
    );
    p_edge(clk, keep_task);
    m2s.penable <= '1';
    loop
      p_edge(clk, keep_task);
      if s2m.pready = '1' then
        rdata := s2m.prdata;
        resp := s2m.pslverr;
        ok := true;
        exit;
      end if;
      v_stall := v_stall + 1;
      if v_stall >= timeout then
        m2s <= c_tbf_apb_idle;
        return;
      end if;
    end loop;
    m2s <= c_tbf_apb_idle;
  end procedure tbf_apb_txn_read;

  procedure tbf_apb_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_apb_m2s;
    signal s2m  : in  t_tbf_apb_s2m;
    addr        : natural;
    data        : std_logic_vector(31 downto 0);
    strb        : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    exp_slverr  : std_logic := c_apb_resp_ok;
    prot        : std_logic_vector(2 downto 0) := "000"
  ) is
    variable v_resp : std_logic;
    variable v_ok   : boolean;
  begin
    tbf_apb_txn_write(clk, m2s, s2m, addr, data, strb, prot, timeout, true, v_resp, v_ok);
    if not v_ok then
      tbf_fail("apb write timeout at addr 0x" & f_hex8(addr));
      return;
    end if;
    p_note_slverr(v_resp, exp_slverr, addr, what);
  end procedure tbf_apb_write;

  procedure tbf_apb_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_apb_m2s;
    signal s2m  : in  t_tbf_apb_s2m;
    addr        : natural;
    data        : natural;
    strb        : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    exp_slverr  : std_logic := c_apb_resp_ok;
    prot        : std_logic_vector(2 downto 0) := "000"
  ) is
  begin
    tbf_apb_write(
      clk, m2s, s2m, addr, std_logic_vector(to_unsigned(data, 32)),
      strb, timeout, what, exp_slverr, prot
    );
  end procedure tbf_apb_write;

  procedure tbf_apb_read (
    signal clk    : in  std_logic;
    signal m2s    : out t_tbf_apb_m2s;
    signal s2m    : in  t_tbf_apb_s2m;
    addr          : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout       : natural := 64;
    what          : string := "";
    exp_slverr    : std_logic := c_apb_resp_ok;
    prot          : std_logic_vector(2 downto 0) := "000"
  ) is
    variable v_resp : std_logic;
    variable v_ok   : boolean;
  begin
    tbf_apb_txn_read(clk, m2s, s2m, addr, prot, timeout, true, data, v_resp, v_ok);
    if not v_ok then
      tbf_fail("apb read timeout at addr 0x" & f_hex8(addr));
      return;
    end if;
    p_note_slverr(v_resp, exp_slverr, addr, what);
  end procedure tbf_apb_read;

  procedure tbf_apb_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_apb_m2s;
    signal s2m  : in  t_tbf_apb_s2m;
    addr        : natural;
    expected    : std_logic_vector(31 downto 0);
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := "";
    timeout     : natural := 64
  ) is
    variable v_got : std_logic_vector(31 downto 0);
  begin
    tbf_apb_read(clk, m2s, s2m, addr, v_got, timeout, what);
    check_eq(v_got and mask, expected and mask, f_what(addr, what));
  end procedure tbf_apb_expect;

  procedure tbf_apb_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_apb_m2s;
    signal s2m  : in  t_tbf_apb_s2m;
    addr        : natural;
    expected    : natural;
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := "";
    timeout     : natural := 64
  ) is
  begin
    tbf_apb_expect(
      clk, m2s, s2m, addr, std_logic_vector(to_unsigned(expected, 32)),
      mask, what, timeout
    );
  end procedure tbf_apb_expect;

  procedure p_flat_idle (
    signal paddr   : out std_logic_vector;
    signal pprot   : out std_logic_vector(2 downto 0);
    signal psel    : out std_logic;
    signal penable : out std_logic;
    signal pwrite  : out std_logic;
    signal pwdata  : out std_logic_vector(31 downto 0);
    signal pstrb   : out std_logic_vector(3 downto 0)
  ) is
  begin
    paddr   <= (paddr'range => '0');
    pprot   <= (others => '0');
    psel    <= '0';
    penable <= '0';
    pwrite  <= '0';
    pwdata  <= (others => '0');
    pstrb   <= (others => '0');
  end procedure p_flat_idle;

  procedure tbf_apb_write (
    signal clk     : in  std_logic;
    signal paddr   : out std_logic_vector;
    signal pprot   : out std_logic_vector(2 downto 0);
    signal psel    : out std_logic;
    signal penable : out std_logic;
    signal pwrite  : out std_logic;
    signal pwdata  : out std_logic_vector(31 downto 0);
    signal pstrb   : out std_logic_vector(3 downto 0);
    signal pready  : in  std_logic;
    signal pslverr : in  std_logic;
    reg_addr       : natural;
    data           : std_logic_vector(31 downto 0);
    strb           : std_logic_vector(3 downto 0) := "1111";
    timeout        : natural := 64;
    what           : string := "";
    exp_slverr     : std_logic := c_apb_resp_ok;
    prot           : std_logic_vector(2 downto 0) := "000"
  ) is
    variable v_stall : natural := 0;
    variable v_resp  : std_logic := '0';
  begin
    paddr   <= std_logic_vector(to_unsigned(reg_addr, paddr'length));
    pprot   <= prot;
    psel    <= '1';
    penable <= '0';
    pwrite  <= '1';
    pwdata  <= data;
    pstrb   <= strb;
    await_rising(clk);
    penable <= '1';
    loop
      await_rising(clk);
      if pready = '1' then
        v_resp := pslverr;
        exit;
      end if;
      v_stall := v_stall + 1;
      if v_stall >= timeout then
        p_flat_idle(paddr, pprot, psel, penable, pwrite, pwdata, pstrb);
        tbf_fail("apb write timeout at addr 0x" & f_hex8(reg_addr));
        return;
      end if;
    end loop;
    p_flat_idle(paddr, pprot, psel, penable, pwrite, pwdata, pstrb);
    p_note_slverr(v_resp, exp_slverr, reg_addr, what);
  end procedure tbf_apb_write;

  procedure tbf_apb_write (
    signal clk     : in  std_logic;
    signal paddr   : out std_logic_vector;
    signal pprot   : out std_logic_vector(2 downto 0);
    signal psel    : out std_logic;
    signal penable : out std_logic;
    signal pwrite  : out std_logic;
    signal pwdata  : out std_logic_vector(31 downto 0);
    signal pstrb   : out std_logic_vector(3 downto 0);
    signal pready  : in  std_logic;
    signal pslverr : in  std_logic;
    reg_addr       : natural;
    data           : natural;
    strb           : std_logic_vector(3 downto 0) := "1111";
    timeout        : natural := 64;
    what           : string := "";
    exp_slverr     : std_logic := c_apb_resp_ok;
    prot           : std_logic_vector(2 downto 0) := "000"
  ) is
  begin
    tbf_apb_write(
      clk, paddr, pprot, psel, penable, pwrite, pwdata, pstrb, pready, pslverr,
      reg_addr, std_logic_vector(to_unsigned(data, 32)),
      strb, timeout, what, exp_slverr, prot
    );
  end procedure tbf_apb_write;

  procedure tbf_apb_read (
    signal clk     : in  std_logic;
    signal paddr   : out std_logic_vector;
    signal pprot   : out std_logic_vector(2 downto 0);
    signal psel    : out std_logic;
    signal penable : out std_logic;
    signal pwrite  : out std_logic;
    signal pwdata  : out std_logic_vector(31 downto 0);
    signal pstrb   : out std_logic_vector(3 downto 0);
    signal pready  : in  std_logic;
    signal prdata  : in  std_logic_vector(31 downto 0);
    signal pslverr : in  std_logic;
    reg_addr       : natural;
    variable data  : out std_logic_vector(31 downto 0);
    timeout        : natural := 64;
    what           : string := "";
    exp_slverr     : std_logic := c_apb_resp_ok;
    prot           : std_logic_vector(2 downto 0) := "000"
  ) is
    variable v_stall : natural := 0;
    variable v_resp  : std_logic := '0';
  begin
    data    := (others => 'X');
    paddr   <= std_logic_vector(to_unsigned(reg_addr, paddr'length));
    pprot   <= prot;
    psel    <= '1';
    penable <= '0';
    pwrite  <= '0';
    pwdata  <= (others => '0');
    pstrb   <= (others => '0');
    await_rising(clk);
    penable <= '1';
    loop
      await_rising(clk);
      if pready = '1' then
        data := prdata;
        v_resp := pslverr;
        exit;
      end if;
      v_stall := v_stall + 1;
      if v_stall >= timeout then
        p_flat_idle(paddr, pprot, psel, penable, pwrite, pwdata, pstrb);
        tbf_fail("apb read timeout at addr 0x" & f_hex8(reg_addr));
        return;
      end if;
    end loop;
    p_flat_idle(paddr, pprot, psel, penable, pwrite, pwdata, pstrb);
    p_note_slverr(v_resp, exp_slverr, reg_addr, what);
  end procedure tbf_apb_read;

  procedure tbf_apb_expect (
    signal clk     : in  std_logic;
    signal paddr   : out std_logic_vector;
    signal pprot   : out std_logic_vector(2 downto 0);
    signal psel    : out std_logic;
    signal penable : out std_logic;
    signal pwrite  : out std_logic;
    signal pwdata  : out std_logic_vector(31 downto 0);
    signal pstrb   : out std_logic_vector(3 downto 0);
    signal pready  : in  std_logic;
    signal prdata  : in  std_logic_vector(31 downto 0);
    signal pslverr : in  std_logic;
    reg_addr       : natural;
    expected       : std_logic_vector(31 downto 0);
    mask           : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what           : string := "";
    timeout        : natural := 64
  ) is
    variable v_got : std_logic_vector(31 downto 0);
  begin
    tbf_apb_read(
      clk, paddr, pprot, psel, penable, pwrite, pwdata, pstrb,
      pready, prdata, pslverr, reg_addr, v_got, timeout, what
    );
    check_eq(v_got and mask, expected and mask, f_what(reg_addr, what));
  end procedure tbf_apb_expect;

  procedure tbf_apb_expect (
    signal clk     : in  std_logic;
    signal paddr   : out std_logic_vector;
    signal pprot   : out std_logic_vector(2 downto 0);
    signal psel    : out std_logic;
    signal penable : out std_logic;
    signal pwrite  : out std_logic;
    signal pwdata  : out std_logic_vector(31 downto 0);
    signal pstrb   : out std_logic_vector(3 downto 0);
    signal pready  : in  std_logic;
    signal prdata  : in  std_logic_vector(31 downto 0);
    signal pslverr : in  std_logic;
    reg_addr       : natural;
    expected       : natural;
    mask           : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what           : string := "";
    timeout        : natural := 64
  ) is
  begin
    tbf_apb_expect(
      clk, paddr, pprot, psel, penable, pwrite, pwdata, pstrb,
      pready, prdata, pslverr, reg_addr,
      expected => std_logic_vector(to_unsigned(expected, 32)),
      mask => mask, what => what, timeout => timeout
    );
  end procedure tbf_apb_expect;

end package body tbf_apb_pkg;
