--------------------------------------------------------------------------------
-- tbf_avmm_pkg.vhd
-- 32-bit Avalon-MM master BFM (library tbf): record API (t_tbf_avmm_m2s /
-- t_tbf_avmm_s2m) and flat-pin overloads (unconstrained address so a narrow
-- slave address port connects directly). Single beat: no burstcount and no
-- chipselect (the slave is selected by read or write). No readdatavalid and
-- no writeresponsevalid.
-- One transfer is accepted on the rising edge where read or write is 1 and
-- waitrequest is 0. The master holds address, byteenable, read, write and
-- writedata while waitrequest is 1. readdata and response are sampled on
-- that accepting edge (readLatency 0). response is the 2-bit Avalon code:
-- 00 OKAY, 01 RESERVED, 10 SLAVEERROR, 11 DECODEERROR.
-- Every wait saves and restores cur_task.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.tbf_pkg.all;

package tbf_avmm_pkg is

  constant c_avmm_resp_okay     : std_logic_vector(1 downto 0) := "00";
  constant c_avmm_resp_reserved : std_logic_vector(1 downto 0) := "01";
  constant c_avmm_resp_slverr   : std_logic_vector(1 downto 0) := "10";
  constant c_avmm_resp_decerr   : std_logic_vector(1 downto 0) := "11";

  type t_tbf_avmm_m2s is record
    address    : std_logic_vector(31 downto 0);
    byteenable : std_logic_vector(3 downto 0);
    read       : std_logic;
    write      : std_logic;
    writedata  : std_logic_vector(31 downto 0);
  end record;

  type t_tbf_avmm_s2m is record
    waitrequest : std_logic;
    readdata    : std_logic_vector(31 downto 0);
    response    : std_logic_vector(1 downto 0);
  end record;

  constant c_tbf_avmm_idle : t_tbf_avmm_m2s := (
    address    => (others => '0'),
    byteenable => (others => '0'),
    read       => '0',
    write      => '0',
    writedata  => (others => '0')
  );

  constant c_tbf_avmm_s2m_idle : t_tbf_avmm_s2m := (
    waitrequest => '0',
    readdata    => (others => '0'),
    response    => c_avmm_resp_okay
  );

  -- Low-level engine. Does not call tbf_fail. keep_task false leaves the
  -- current task name alone (a bus owner must not rewrite a worker's name).
  procedure tbf_avmm_txn_write (
    signal clk    : in  std_logic;
    signal m2s    : out t_tbf_avmm_m2s;
    signal s2m    : in  t_tbf_avmm_s2m;
    addr          : natural;
    data          : std_logic_vector(31 downto 0);
    byteenable    : std_logic_vector(3 downto 0);
    timeout       : natural;
    keep_task     : boolean;
    variable resp : out std_logic_vector(1 downto 0);
    variable ok   : out boolean
  );

  procedure tbf_avmm_txn_read (
    signal clk     : in  std_logic;
    signal m2s     : out t_tbf_avmm_m2s;
    signal s2m     : in  t_tbf_avmm_s2m;
    addr           : natural;
    byteenable     : std_logic_vector(3 downto 0);
    timeout        : natural;
    keep_task      : boolean;
    variable rdata : out std_logic_vector(31 downto 0);
    variable resp  : out std_logic_vector(1 downto 0);
    variable ok    : out boolean
  );

  -- Record-based master API
  procedure tbf_avmm_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_avmm_m2s;
    signal s2m  : in  t_tbf_avmm_s2m;
    addr        : natural;
    data        : std_logic_vector(31 downto 0);
    byteenable  : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    exp_resp    : std_logic_vector(1 downto 0) := c_avmm_resp_okay
  );

  procedure tbf_avmm_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_avmm_m2s;
    signal s2m  : in  t_tbf_avmm_s2m;
    addr        : natural;
    data        : natural;
    byteenable  : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    exp_resp    : std_logic_vector(1 downto 0) := c_avmm_resp_okay
  );

  procedure tbf_avmm_read (
    signal clk    : in  std_logic;
    signal m2s    : out t_tbf_avmm_m2s;
    signal s2m    : in  t_tbf_avmm_s2m;
    addr          : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout       : natural := 64;
    what          : string := "";
    exp_resp      : std_logic_vector(1 downto 0) := c_avmm_resp_okay
  );

  procedure tbf_avmm_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_avmm_m2s;
    signal s2m  : in  t_tbf_avmm_s2m;
    addr        : natural;
    expected    : std_logic_vector(31 downto 0);
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := "";
    timeout     : natural := 64
  );

  procedure tbf_avmm_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_avmm_m2s;
    signal s2m  : in  t_tbf_avmm_s2m;
    addr        : natural;
    expected    : natural;
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := "";
    timeout     : natural := 64
  );

  -- Flat-pin overloads (unconstrained address for direct DUT port wiring)
  procedure tbf_avmm_write (
    signal clk         : in  std_logic;
    signal address     : out std_logic_vector;
    signal byteenable  : out std_logic_vector(3 downto 0);
    signal read        : out std_logic;
    signal write       : out std_logic;
    signal writedata   : out std_logic_vector(31 downto 0);
    signal waitrequest : in  std_logic;
    signal response    : in  std_logic_vector(1 downto 0);
    reg_addr           : natural;
    data               : std_logic_vector(31 downto 0);
    be                 : std_logic_vector(3 downto 0) := "1111";
    timeout            : natural := 64;
    what               : string := "";
    exp_resp           : std_logic_vector(1 downto 0) := c_avmm_resp_okay
  );

  procedure tbf_avmm_write (
    signal clk         : in  std_logic;
    signal address     : out std_logic_vector;
    signal byteenable  : out std_logic_vector(3 downto 0);
    signal read        : out std_logic;
    signal write       : out std_logic;
    signal writedata   : out std_logic_vector(31 downto 0);
    signal waitrequest : in  std_logic;
    signal response    : in  std_logic_vector(1 downto 0);
    reg_addr           : natural;
    data               : natural;
    be                 : std_logic_vector(3 downto 0) := "1111";
    timeout            : natural := 64;
    what               : string := "";
    exp_resp           : std_logic_vector(1 downto 0) := c_avmm_resp_okay
  );

  procedure tbf_avmm_read (
    signal clk         : in  std_logic;
    signal address     : out std_logic_vector;
    signal byteenable  : out std_logic_vector(3 downto 0);
    signal read        : out std_logic;
    signal write       : out std_logic;
    signal writedata   : out std_logic_vector(31 downto 0);
    signal waitrequest : in  std_logic;
    signal readdata    : in  std_logic_vector(31 downto 0);
    signal response    : in  std_logic_vector(1 downto 0);
    reg_addr           : natural;
    variable data      : out std_logic_vector(31 downto 0);
    timeout            : natural := 64;
    what               : string := "";
    exp_resp           : std_logic_vector(1 downto 0) := c_avmm_resp_okay
  );

  procedure tbf_avmm_expect (
    signal clk         : in  std_logic;
    signal address     : out std_logic_vector;
    signal byteenable  : out std_logic_vector(3 downto 0);
    signal read        : out std_logic;
    signal write       : out std_logic;
    signal writedata   : out std_logic_vector(31 downto 0);
    signal waitrequest : in  std_logic;
    signal readdata    : in  std_logic_vector(31 downto 0);
    signal response    : in  std_logic_vector(1 downto 0);
    reg_addr           : natural;
    expected           : std_logic_vector(31 downto 0);
    mask               : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what               : string := "";
    timeout            : natural := 64
  );

  procedure tbf_avmm_expect (
    signal clk         : in  std_logic;
    signal address     : out std_logic_vector;
    signal byteenable  : out std_logic_vector(3 downto 0);
    signal read        : out std_logic;
    signal write       : out std_logic;
    signal writedata   : out std_logic_vector(31 downto 0);
    signal waitrequest : in  std_logic;
    signal readdata    : in  std_logic_vector(31 downto 0);
    signal response    : in  std_logic_vector(1 downto 0);
    reg_addr           : natural;
    expected           : natural;
    mask               : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what               : string := "";
    timeout            : natural := 64
  );

end package tbf_avmm_pkg;

package body tbf_avmm_pkg is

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
      return "avmm[0x" & f_hex8(addr) & "]";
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

  procedure p_note_resp (
    resp     : std_logic_vector(1 downto 0);
    exp_resp : std_logic_vector(1 downto 0);
    addr     : natural;
    what     : string
  ) is
  begin
    if resp /= exp_resp then
      check_eq(resp, exp_resp, f_what(addr, what) & ".response");
    end if;
  end procedure p_note_resp;

  procedure tbf_avmm_txn_write (
    signal clk    : in  std_logic;
    signal m2s    : out t_tbf_avmm_m2s;
    signal s2m    : in  t_tbf_avmm_s2m;
    addr          : natural;
    data          : std_logic_vector(31 downto 0);
    byteenable    : std_logic_vector(3 downto 0);
    timeout       : natural;
    keep_task     : boolean;
    variable resp : out std_logic_vector(1 downto 0);
    variable ok   : out boolean
  ) is
    variable v_stall : natural := 0;
  begin
    resp := c_avmm_resp_okay;
    ok := false;
    m2s <= (
      address    => std_logic_vector(to_unsigned(addr, 32)),
      byteenable => byteenable,
      read       => '0',
      write      => '1',
      writedata  => data
    );
    loop
      p_edge(clk, keep_task);
      if s2m.waitrequest = '0' then
        resp := s2m.response;
        ok := true;
        exit;
      end if;
      v_stall := v_stall + 1;
      if v_stall >= timeout then
        m2s <= c_tbf_avmm_idle;
        return;
      end if;
    end loop;
    m2s <= c_tbf_avmm_idle;
  end procedure tbf_avmm_txn_write;

  procedure tbf_avmm_txn_read (
    signal clk     : in  std_logic;
    signal m2s     : out t_tbf_avmm_m2s;
    signal s2m     : in  t_tbf_avmm_s2m;
    addr           : natural;
    byteenable     : std_logic_vector(3 downto 0);
    timeout        : natural;
    keep_task      : boolean;
    variable rdata : out std_logic_vector(31 downto 0);
    variable resp  : out std_logic_vector(1 downto 0);
    variable ok    : out boolean
  ) is
    variable v_stall : natural := 0;
  begin
    rdata := (others => 'X');
    resp := c_avmm_resp_okay;
    ok := false;
    m2s <= (
      address    => std_logic_vector(to_unsigned(addr, 32)),
      byteenable => byteenable,
      read       => '1',
      write      => '0',
      writedata  => (others => '0')
    );
    loop
      p_edge(clk, keep_task);
      if s2m.waitrequest = '0' then
        rdata := s2m.readdata;
        resp := s2m.response;
        ok := true;
        exit;
      end if;
      v_stall := v_stall + 1;
      if v_stall >= timeout then
        m2s <= c_tbf_avmm_idle;
        return;
      end if;
    end loop;
    m2s <= c_tbf_avmm_idle;
  end procedure tbf_avmm_txn_read;

  procedure tbf_avmm_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_avmm_m2s;
    signal s2m  : in  t_tbf_avmm_s2m;
    addr        : natural;
    data        : std_logic_vector(31 downto 0);
    byteenable  : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    exp_resp    : std_logic_vector(1 downto 0) := c_avmm_resp_okay
  ) is
    variable v_resp : std_logic_vector(1 downto 0);
    variable v_ok   : boolean;
  begin
    tbf_avmm_txn_write(clk, m2s, s2m, addr, data, byteenable, timeout, true, v_resp, v_ok);
    if not v_ok then
      tbf_fail("avmm write timeout at addr 0x" & f_hex8(addr));
      return;
    end if;
    p_note_resp(v_resp, exp_resp, addr, what);
  end procedure tbf_avmm_write;

  procedure tbf_avmm_write (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_avmm_m2s;
    signal s2m  : in  t_tbf_avmm_s2m;
    addr        : natural;
    data        : natural;
    byteenable  : std_logic_vector(3 downto 0) := "1111";
    timeout     : natural := 64;
    what        : string := "";
    exp_resp    : std_logic_vector(1 downto 0) := c_avmm_resp_okay
  ) is
  begin
    tbf_avmm_write(
      clk, m2s, s2m, addr, std_logic_vector(to_unsigned(data, 32)),
      byteenable, timeout, what, exp_resp
    );
  end procedure tbf_avmm_write;

  procedure tbf_avmm_read (
    signal clk    : in  std_logic;
    signal m2s    : out t_tbf_avmm_m2s;
    signal s2m    : in  t_tbf_avmm_s2m;
    addr          : natural;
    variable data : out std_logic_vector(31 downto 0);
    timeout       : natural := 64;
    what          : string := "";
    exp_resp      : std_logic_vector(1 downto 0) := c_avmm_resp_okay
  ) is
    variable v_resp : std_logic_vector(1 downto 0);
    variable v_ok   : boolean;
  begin
    tbf_avmm_txn_read(clk, m2s, s2m, addr, "1111", timeout, true, data, v_resp, v_ok);
    if not v_ok then
      tbf_fail("avmm read timeout at addr 0x" & f_hex8(addr));
      return;
    end if;
    p_note_resp(v_resp, exp_resp, addr, what);
  end procedure tbf_avmm_read;

  procedure tbf_avmm_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_avmm_m2s;
    signal s2m  : in  t_tbf_avmm_s2m;
    addr        : natural;
    expected    : std_logic_vector(31 downto 0);
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := "";
    timeout     : natural := 64
  ) is
    variable v_got : std_logic_vector(31 downto 0);
  begin
    tbf_avmm_read(clk, m2s, s2m, addr, v_got, timeout, what);
    check_eq(v_got and mask, expected and mask, f_what(addr, what));
  end procedure tbf_avmm_expect;

  procedure tbf_avmm_expect (
    signal clk  : in  std_logic;
    signal m2s  : out t_tbf_avmm_m2s;
    signal s2m  : in  t_tbf_avmm_s2m;
    addr        : natural;
    expected    : natural;
    mask        : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what        : string := "";
    timeout     : natural := 64
  ) is
  begin
    tbf_avmm_expect(
      clk, m2s, s2m, addr, std_logic_vector(to_unsigned(expected, 32)),
      mask, what, timeout
    );
  end procedure tbf_avmm_expect;

  procedure p_flat_idle (
    signal address    : out std_logic_vector;
    signal byteenable : out std_logic_vector(3 downto 0);
    signal read       : out std_logic;
    signal write      : out std_logic;
    signal writedata  : out std_logic_vector(31 downto 0)
  ) is
  begin
    address    <= (address'range => '0');
    byteenable <= (others => '0');
    read       <= '0';
    write      <= '0';
    writedata  <= (others => '0');
  end procedure p_flat_idle;

  procedure tbf_avmm_write (
    signal clk         : in  std_logic;
    signal address     : out std_logic_vector;
    signal byteenable  : out std_logic_vector(3 downto 0);
    signal read        : out std_logic;
    signal write       : out std_logic;
    signal writedata   : out std_logic_vector(31 downto 0);
    signal waitrequest : in  std_logic;
    signal response    : in  std_logic_vector(1 downto 0);
    reg_addr           : natural;
    data               : std_logic_vector(31 downto 0);
    be                 : std_logic_vector(3 downto 0) := "1111";
    timeout            : natural := 64;
    what               : string := "";
    exp_resp           : std_logic_vector(1 downto 0) := c_avmm_resp_okay
  ) is
    variable v_stall : natural := 0;
    variable v_resp  : std_logic_vector(1 downto 0) := c_avmm_resp_okay;
  begin
    address    <= std_logic_vector(to_unsigned(reg_addr, address'length));
    byteenable <= be;
    read       <= '0';
    write      <= '1';
    writedata  <= data;
    loop
      await_rising(clk);
      if waitrequest = '0' then
        v_resp := response;
        exit;
      end if;
      v_stall := v_stall + 1;
      if v_stall >= timeout then
        p_flat_idle(address, byteenable, read, write, writedata);
        tbf_fail("avmm write timeout at addr 0x" & f_hex8(reg_addr));
        return;
      end if;
    end loop;
    p_flat_idle(address, byteenable, read, write, writedata);
    p_note_resp(v_resp, exp_resp, reg_addr, what);
  end procedure tbf_avmm_write;

  procedure tbf_avmm_write (
    signal clk         : in  std_logic;
    signal address     : out std_logic_vector;
    signal byteenable  : out std_logic_vector(3 downto 0);
    signal read        : out std_logic;
    signal write       : out std_logic;
    signal writedata   : out std_logic_vector(31 downto 0);
    signal waitrequest : in  std_logic;
    signal response    : in  std_logic_vector(1 downto 0);
    reg_addr           : natural;
    data               : natural;
    be                 : std_logic_vector(3 downto 0) := "1111";
    timeout            : natural := 64;
    what               : string := "";
    exp_resp           : std_logic_vector(1 downto 0) := c_avmm_resp_okay
  ) is
  begin
    tbf_avmm_write(
      clk, address, byteenable, read, write, writedata, waitrequest, response,
      reg_addr, std_logic_vector(to_unsigned(data, 32)),
      be, timeout, what, exp_resp
    );
  end procedure tbf_avmm_write;

  procedure tbf_avmm_read (
    signal clk         : in  std_logic;
    signal address     : out std_logic_vector;
    signal byteenable  : out std_logic_vector(3 downto 0);
    signal read        : out std_logic;
    signal write       : out std_logic;
    signal writedata   : out std_logic_vector(31 downto 0);
    signal waitrequest : in  std_logic;
    signal readdata    : in  std_logic_vector(31 downto 0);
    signal response    : in  std_logic_vector(1 downto 0);
    reg_addr           : natural;
    variable data      : out std_logic_vector(31 downto 0);
    timeout            : natural := 64;
    what               : string := "";
    exp_resp           : std_logic_vector(1 downto 0) := c_avmm_resp_okay
  ) is
    variable v_stall : natural := 0;
    variable v_resp  : std_logic_vector(1 downto 0) := c_avmm_resp_okay;
  begin
    data       := (others => 'X');
    address    <= std_logic_vector(to_unsigned(reg_addr, address'length));
    byteenable <= "1111";
    read       <= '1';
    write      <= '0';
    writedata  <= (others => '0');
    loop
      await_rising(clk);
      if waitrequest = '0' then
        data := readdata;
        v_resp := response;
        exit;
      end if;
      v_stall := v_stall + 1;
      if v_stall >= timeout then
        p_flat_idle(address, byteenable, read, write, writedata);
        tbf_fail("avmm read timeout at addr 0x" & f_hex8(reg_addr));
        return;
      end if;
    end loop;
    p_flat_idle(address, byteenable, read, write, writedata);
    p_note_resp(v_resp, exp_resp, reg_addr, what);
  end procedure tbf_avmm_read;

  procedure tbf_avmm_expect (
    signal clk         : in  std_logic;
    signal address     : out std_logic_vector;
    signal byteenable  : out std_logic_vector(3 downto 0);
    signal read        : out std_logic;
    signal write       : out std_logic;
    signal writedata   : out std_logic_vector(31 downto 0);
    signal waitrequest : in  std_logic;
    signal readdata    : in  std_logic_vector(31 downto 0);
    signal response    : in  std_logic_vector(1 downto 0);
    reg_addr           : natural;
    expected           : std_logic_vector(31 downto 0);
    mask               : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what               : string := "";
    timeout            : natural := 64
  ) is
    variable v_got : std_logic_vector(31 downto 0);
  begin
    tbf_avmm_read(
      clk, address, byteenable, read, write, writedata,
      waitrequest, readdata, response, reg_addr, v_got, timeout, what
    );
    check_eq(v_got and mask, expected and mask, f_what(reg_addr, what));
  end procedure tbf_avmm_expect;

  procedure tbf_avmm_expect (
    signal clk         : in  std_logic;
    signal address     : out std_logic_vector;
    signal byteenable  : out std_logic_vector(3 downto 0);
    signal read        : out std_logic;
    signal write       : out std_logic;
    signal writedata   : out std_logic_vector(31 downto 0);
    signal waitrequest : in  std_logic;
    signal readdata    : in  std_logic_vector(31 downto 0);
    signal response    : in  std_logic_vector(1 downto 0);
    reg_addr           : natural;
    expected           : natural;
    mask               : std_logic_vector(31 downto 0) := x"FFFFFFFF";
    what               : string := "";
    timeout            : natural := 64
  ) is
  begin
    tbf_avmm_expect(
      clk, address, byteenable, read, write, writedata,
      waitrequest, readdata, response, reg_addr,
      expected => std_logic_vector(to_unsigned(expected, 32)),
      mask => mask, what => what, timeout => timeout
    );
  end procedure tbf_avmm_expect;

end package body tbf_avmm_pkg;
