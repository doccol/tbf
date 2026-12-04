--------------------------------------------------------------------------------
-- data_types_context.vhd
-- Thin vunit_lib data_types_context shim exposing queue_pkg and
-- integer_array_pkg for benches that `context vunit_lib.data_types_context;`.
--------------------------------------------------------------------------------
context data_types_context is
  library vunit_lib;
  use vunit_lib.queue_pkg.all;
  use vunit_lib.integer_array_pkg.all;
end context data_types_context;
