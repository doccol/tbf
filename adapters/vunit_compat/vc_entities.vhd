--------------------------------------------------------------------------------
-- vc_entities.vhd
-- Drop-in VUnit-signature verification component entities in library vunit_lib:
--   - axi_stream_master
--   - axi_stream_slave
--   - axi_lite_master
--   - wishbone_master
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_axil_pkg.all;
use tbf.tbf_wb_pkg.all;

use work.com_pkg.all;
use work.axi_stream_pkg.all;
use work.bus_master_pkg.all;

entity axi_stream_master is
  generic (
    master : axi_stream_master_t
  );
  port (
    aclk   : in  std_logic;
    tvalid : out std_logic;
    tready : in  std_logic := '1';
    tdata  : out std_logic_vector;
    tlast  : out std_logic
  );
end entity axi_stream_master;

architecture a of axi_stream_master is
begin
  p_drv : process
  begin
    run_axi_stream_master(net, master, aclk, tvalid, tready, tdata, tlast);
  end process p_drv;
end architecture a;

--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.com_pkg.all;
use work.axi_stream_pkg.all;

entity axi_stream_slave is
  generic (
    slave : axi_stream_slave_t
  );
  port (
    aclk   : in  std_logic;
    tvalid : in  std_logic;
    tready : out std_logic;
    tdata  : in  std_logic_vector;
    tlast  : in  std_logic := '1'
  );
end entity axi_stream_slave;

architecture a of axi_stream_slave is
begin
  p_drv : process
  begin
    run_axi_stream_slave(net, slave, aclk, tvalid, tready, tdata, tlast);
  end process p_drv;
end architecture a;

--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_axil_pkg.all;

use work.com_pkg.all;
use work.bus_master_pkg.all;

entity axi_lite_master is
  generic (
    bus_handle : bus_master_t
  );
  port (
    aclk    : in  std_logic;
    awaddr  : out std_logic_vector(31 downto 0);
    awvalid : out std_logic;
    awready : in  std_logic;
    wdata   : out std_logic_vector(31 downto 0);
    wstrb   : out std_logic_vector(3 downto 0);
    wvalid  : out std_logic;
    wready  : in  std_logic;
    bresp   : in  std_logic_vector(1 downto 0) := "00";
    bvalid  : in  std_logic;
    bready  : out std_logic;
    araddr  : out std_logic_vector(31 downto 0);
    arvalid : out std_logic;
    arready : in  std_logic;
    rdata   : in  std_logic_vector(31 downto 0);
    rresp   : in  std_logic_vector(1 downto 0) := "00";
    rvalid  : in  std_logic;
    rready  : out std_logic
  );
end entity axi_lite_master;

architecture a of axi_lite_master is
  signal w_m2s : t_tbf_axil_m2s := c_tbf_axil_idle;
  signal w_s2m : t_tbf_axil_s2m;
begin
  awaddr        <= w_m2s.awaddr;
  awvalid       <= w_m2s.awvalid;
  wdata         <= w_m2s.wdata;
  wstrb         <= w_m2s.wstrb;
  wvalid        <= w_m2s.wvalid;
  bready        <= w_m2s.bready;
  araddr        <= w_m2s.araddr;
  arvalid       <= w_m2s.arvalid;
  rready        <= w_m2s.rready;

  w_s2m.awready <= awready;
  w_s2m.wready  <= wready;
  w_s2m.bresp   <= bresp;
  w_s2m.bvalid  <= bvalid;
  w_s2m.arready <= arready;
  w_s2m.rdata   <= rdata;
  w_s2m.rresp   <= rresp;
  w_s2m.rvalid  <= rvalid;

  p_drv : process
  begin
    run_axi_lite_master(net, bus_handle, aclk, w_m2s, w_s2m);
  end process p_drv;
end architecture a;

--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_wb_pkg.all;

use work.com_pkg.all;
use work.bus_master_pkg.all;

entity wishbone_master is
  generic (
    bus_handle : bus_master_t
  );
  port (
    clk   : in  std_logic;
    adr   : out std_logic_vector(31 downto 0);
    dat_i : in  std_logic_vector(31 downto 0);
    dat_o : out std_logic_vector(31 downto 0);
    sel   : out std_logic_vector(3 downto 0);
    cyc   : out std_logic;
    stb   : out std_logic;
    we    : out std_logic;
    stall : in  std_logic := '0';
    ack   : in  std_logic
  );
end entity wishbone_master;

architecture a of wishbone_master is
  signal w_m2s : t_tbf_wb_m2s := c_tbf_wb_idle;
  signal w_s2m : t_tbf_wb_s2m;
begin
  adr   <= w_m2s.addr;
  dat_o <= w_m2s.wdata;
  sel   <= w_m2s.sel;
  cyc   <= w_m2s.cyc;
  stb   <= w_m2s.stb;
  we    <= w_m2s.we;

  w_s2m.rdata <= dat_i;
  w_s2m.ack   <= ack;

  p_drv : process
  begin
    run_wishbone_master(net, bus_handle, clk, w_m2s, w_s2m);
  end process p_drv;
end architecture a;
