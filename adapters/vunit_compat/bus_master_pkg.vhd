--------------------------------------------------------------------------------
-- bus_master_pkg.vhd
-- Minimal VUnit-compatible bus_master_pkg shim for library vunit_lib.
-- Provides bus_master_t, new_bus_master, write_bus, read_bus, check_bus, and
-- concurrent AXI4-Lite / Wishbone master drivers backed by tbf_axil_pkg and
-- tbf_wb_pkg.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_axil_pkg.all;
use tbf.tbf_wb_pkg.all;

use work.com_pkg.all;
use work.check_pkg.all;

package bus_master_pkg is

  type bus_master_t is record
    p_actor      : actor_t;
    p_reply      : actor_t;
    data_length  : natural;
    address_len  : natural;
  end record bus_master_t;

  impure function new_bus_master(
    data_length    : natural := 32;
    address_length : natural := 32;
    name           : string  := ""
  ) return bus_master_t;

  procedure write_bus(
    signal net  : inout net_t;
    bus_handle  : bus_master_t;
    address     : natural;
    data        : std_logic_vector(31 downto 0);
    byte_enable : std_logic_vector(3 downto 0) := "1111"
  );

  procedure read_bus(
    signal net : inout net_t;
    bus_handle : bus_master_t;
    address    : natural;
    data       : out std_logic_vector(31 downto 0)
  );

  procedure check_bus(
    signal net : inout net_t;
    bus_handle : bus_master_t;
    address    : natural;
    expected   : std_logic_vector(31 downto 0);
    msg        : string := ""
  );

  procedure run_axi_lite_master(
    signal net : inout net_t;
    bus_handle : bus_master_t;
    signal clk : in  std_logic;
    signal m2s : out t_tbf_axil_m2s;
    signal s2m : in  t_tbf_axil_s2m
  );

  procedure run_wishbone_master(
    signal net : inout net_t;
    bus_handle : bus_master_t;
    signal clk : in  std_logic;
    signal m2s : out t_tbf_wb_m2s;
    signal s2m : in  t_tbf_wb_s2m
  );

end package bus_master_pkg;

package body bus_master_pkg is

  constant c_op_write : integer := 1;
  constant c_op_read  : integer := 2;

  impure function new_bus_master(
    data_length    : natural := 32;
    address_length : natural := 32;
    name           : string  := ""
  ) return bus_master_t is
  begin
    return (
      p_actor     => new_actor(name),
      p_reply     => new_actor,
      data_length => data_length,
      address_len => address_length
    );
  end function new_bus_master;

  procedure write_bus(
    signal net  : inout net_t;
    bus_handle  : bus_master_t;
    address     : natural;
    data        : std_logic_vector(31 downto 0);
    byte_enable : std_logic_vector(3 downto 0) := "1111"
  ) is
    variable v_req : msg_t := new_msg;
    variable v_rep : msg_t;
    variable v_ack : integer;
  begin
    push(v_req, c_op_write);
    push(v_req, integer(address));
    push(v_req, data);
    push(v_req, byte_enable);
    send(net, bus_handle.p_actor, v_req);
    receive(net, bus_handle.p_reply, v_rep);
    v_ack := pop_integer(v_rep);
    delete(v_rep);
  end procedure write_bus;

  procedure read_bus(
    signal net : inout net_t;
    bus_handle : bus_master_t;
    address    : natural;
    data       : out std_logic_vector(31 downto 0)
  ) is
    variable v_req : msg_t := new_msg;
    variable v_rep : msg_t;
  begin
    push(v_req, c_op_read);
    push(v_req, integer(address));
    send(net, bus_handle.p_actor, v_req);
    receive(net, bus_handle.p_reply, v_rep);
    data := pop_std_ulogic_vector(v_rep);
    delete(v_rep);
  end procedure read_bus;

  procedure check_bus(
    signal net : inout net_t;
    bus_handle : bus_master_t;
    address    : natural;
    expected   : std_logic_vector(31 downto 0);
    msg        : string := ""
  ) is
    variable v_got : std_logic_vector(31 downto 0);
  begin
    read_bus(net, bus_handle, address, v_got);
    check_equal(v_got, expected, msg);
  end procedure check_bus;

  procedure run_axi_lite_master(
    signal net : inout net_t;
    bus_handle : bus_master_t;
    signal clk : in  std_logic;
    signal m2s : out t_tbf_axil_m2s;
    signal s2m : in  t_tbf_axil_s2m
  ) is
    variable v_req  : msg_t;
    variable v_rep  : msg_t;
    variable v_op   : integer;
    variable v_addr : natural;
    variable v_data : std_logic_vector(31 downto 0);
    variable v_strb : std_logic_vector(3 downto 0);
  begin
    m2s <= c_tbf_axil_idle;
    loop
      receive(net, bus_handle.p_actor, v_req);
      v_op   := pop_integer(v_req);
      v_addr := pop_integer(v_req);
      if v_op = c_op_write then
        v_data := pop_std_ulogic_vector(v_req);
        v_strb := pop_std_ulogic_vector(v_req);
        delete(v_req);
        tbf_axil_write(clk, m2s, s2m, v_addr, v_data, wstrb => v_strb);
        v_rep := new_msg;
        push(v_rep, 1);
        send(net, bus_handle.p_reply, v_rep);
      else
        delete(v_req);
        tbf_axil_read(clk, m2s, s2m, v_addr, v_data);
        v_rep := new_msg;
        push(v_rep, v_data);
        send(net, bus_handle.p_reply, v_rep);
      end if;
    end loop;
  end procedure run_axi_lite_master;

  procedure run_wishbone_master(
    signal net : inout net_t;
    bus_handle : bus_master_t;
    signal clk : in  std_logic;
    signal m2s : out t_tbf_wb_m2s;
    signal s2m : in  t_tbf_wb_s2m
  ) is
    variable v_req  : msg_t;
    variable v_rep  : msg_t;
    variable v_op   : integer;
    variable v_addr : natural;
    variable v_data : std_logic_vector(31 downto 0);
    variable v_strb : std_logic_vector(3 downto 0);
  begin
    m2s <= c_tbf_wb_idle;
    loop
      receive(net, bus_handle.p_actor, v_req);
      v_op   := pop_integer(v_req);
      v_addr := pop_integer(v_req);
      if v_op = c_op_write then
        v_data := pop_std_ulogic_vector(v_req);
        v_strb := pop_std_ulogic_vector(v_req);
        delete(v_req);
        tbf_wb_write(clk, m2s, s2m, v_addr, v_data, sel => v_strb);
        v_rep := new_msg;
        push(v_rep, 1);
        send(net, bus_handle.p_reply, v_rep);
      else
        delete(v_req);
        tbf_wb_read(clk, m2s, s2m, v_addr, v_data);
        v_rep := new_msg;
        push(v_rep, v_data);
        send(net, bus_handle.p_reply, v_rep);
      end if;
    end loop;
  end procedure run_wishbone_master;

end package body bus_master_pkg;
