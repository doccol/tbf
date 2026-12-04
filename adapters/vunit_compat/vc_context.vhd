--------------------------------------------------------------------------------
-- vc_context.vhd
-- VUnit-compatible verification component context for library vunit_lib.
-- Exposes com_pkg, axi_stream_pkg, and bus_master_pkg.
--------------------------------------------------------------------------------
context vunit_vc_context is
  library vunit_lib;
  use vunit_lib.com_pkg.all;
  use vunit_lib.axi_stream_pkg.all;
  use vunit_lib.bus_master_pkg.all;
  use vunit_lib.memory_pkg.all;
end context vunit_vc_context;
