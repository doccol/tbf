--------------------------------------------------------------------------------
-- axi_stream_pkg.vhd
-- Minimal VUnit-compatible AXI-Stream VC package for library vunit_lib.
-- Uses com_pkg actors/mailboxes for push_axi_stream, pop_axi_stream, and
-- check_axi_stream, with concurrent master/slave pin drivers.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.com_pkg.all;
use work.check_pkg.all;

package axi_stream_pkg is

  type axi_stream_master_t is record
    p_actor     : actor_t;
    data_length : natural;
  end record axi_stream_master_t;

  type axi_stream_slave_t is record
    p_actor     : actor_t;
    data_length : natural;
  end record axi_stream_slave_t;

  impure function new_axi_stream_master(
    data_length : natural;
    name        : string := ""
  ) return axi_stream_master_t;

  impure function new_axi_stream_slave(
    data_length : natural;
    name        : string := ""
  ) return axi_stream_slave_t;

  procedure push_axi_stream(
    signal net : inout net_t;
    stream     : axi_stream_master_t;
    tdata      : std_logic_vector;
    tlast      : std_logic := '1'
  );

  procedure pop_axi_stream(
    signal net : inout net_t;
    stream     : axi_stream_slave_t;
    tdata      : out std_logic_vector;
    tlast      : out std_logic
  );

  procedure check_axi_stream(
    signal net : inout net_t;
    stream     : axi_stream_slave_t;
    expected   : std_logic_vector;
    msg        : string := ""
  );

  -- Concurrent pin-level AXI-Stream master BFM driven by com_pkg mailbox
  procedure run_axi_stream_master(
    signal net    : inout net_t;
    stream        : axi_stream_master_t;
    signal aclk   : in  std_logic;
    signal tvalid : out std_logic;
    signal tready : in  std_logic;
    signal tdata  : out std_logic_vector;
    signal tlast  : out std_logic
  );

  -- Concurrent pin-level AXI-Stream slave BFM posting into com_pkg mailbox
  procedure run_axi_stream_slave(
    signal net    : inout net_t;
    stream        : axi_stream_slave_t;
    signal aclk   : in  std_logic;
    signal tvalid : in  std_logic;
    signal tready : out std_logic;
    signal tdata  : in  std_logic_vector;
    signal tlast  : in  std_logic
  );

end package axi_stream_pkg;

package body axi_stream_pkg is

  impure function new_axi_stream_master(
    data_length : natural;
    name        : string := ""
  ) return axi_stream_master_t is
  begin
    return (p_actor => new_actor(name), data_length => data_length);
  end function new_axi_stream_master;

  impure function new_axi_stream_slave(
    data_length : natural;
    name        : string := ""
  ) return axi_stream_slave_t is
  begin
    return (p_actor => new_actor(name), data_length => data_length);
  end function new_axi_stream_slave;

  procedure push_axi_stream(
    signal net : inout net_t;
    stream     : axi_stream_master_t;
    tdata      : std_logic_vector;
    tlast      : std_logic := '1'
  ) is
    variable v_msg : msg_t := new_msg;
  begin
    push(v_msg, tdata);
    push(v_msg, tlast);
    send(net, stream.p_actor, v_msg);
  end procedure push_axi_stream;

  procedure pop_axi_stream(
    signal net : inout net_t;
    stream     : axi_stream_slave_t;
    tdata      : out std_logic_vector;
    tlast      : out std_logic
  ) is
    variable v_msg : msg_t;
  begin
    receive(net, stream.p_actor, v_msg);
    tdata := pop_std_ulogic_vector(v_msg);
    tlast := pop_std_ulogic(v_msg);
    delete(v_msg);
  end procedure pop_axi_stream;

  procedure check_axi_stream(
    signal net : inout net_t;
    stream     : axi_stream_slave_t;
    expected   : std_logic_vector;
    msg        : string := ""
  ) is
    variable v_got  : std_logic_vector(expected'length - 1 downto 0);
    variable v_last : std_logic;
  begin
    pop_axi_stream(net, stream, v_got, v_last);
    check_equal(v_got, expected, msg);
  end procedure check_axi_stream;

  procedure run_axi_stream_master(
    signal net    : inout net_t;
    stream        : axi_stream_master_t;
    signal aclk   : in  std_logic;
    signal tvalid : out std_logic;
    signal tready : in  std_logic;
    signal tdata  : out std_logic_vector;
    signal tlast  : out std_logic
  ) is
    variable v_msg  : msg_t;
    variable v_data : std_logic_vector(tdata'length - 1 downto 0);
    variable v_last : std_logic;
  begin
    tvalid <= '0';
    tdata  <= (tdata'range => '0');
    tlast  <= '0';
    loop
      receive(net, stream.p_actor, v_msg);
      v_data := pop_std_ulogic_vector(v_msg);
      v_last := pop_std_ulogic(v_msg);
      delete(v_msg);

      tvalid <= '1';
      tdata  <= v_data;
      tlast  <= v_last;
      loop
        wait until rising_edge(aclk);
        exit when tready = '1';
      end loop;
      tvalid <= '0';
      tlast  <= '0';
    end loop;
  end procedure run_axi_stream_master;

  procedure run_axi_stream_slave(
    signal net    : inout net_t;
    stream        : axi_stream_slave_t;
    signal aclk   : in  std_logic;
    signal tvalid : in  std_logic;
    signal tready : out std_logic;
    signal tdata  : in  std_logic_vector;
    signal tlast  : in  std_logic
  ) is
    variable v_msg : msg_t;
  begin
    tready <= '1';
    loop
      wait until rising_edge(aclk);
      if tvalid = '1' then
        v_msg := new_msg;
        push(v_msg, tdata);
        push(v_msg, tlast);
        send(net, stream.p_actor, v_msg);
      end if;
    end loop;
  end procedure run_axi_stream_slave;

end package body axi_stream_pkg;
