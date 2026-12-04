-- Probe: tbf checks against values computed live in Python (NumPy) through the
-- textio channel. g_FAIL = 1 compares against a wrong expectation.
library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;
use work.tbf_cosim_pkg.all;

entity tb_cosim_tbf is
  generic (g_REQ : string := "req.fifo"; g_RSP : string := "rsp.fifo"; g_FAIL : integer := 0);
end entity;

architecture sim of tb_cosim_tbf is
  impure function py (msg : string) return string is
  begin
    return cosim_call_fifo(g_REQ, g_RSP, msg);
  end function;
begin
  process
    variable x : real;
  begin
    tbf_init("tb_cosim_tbf");
    tbf_test("numpy_fft_bin");
    x := real'value(py("FFT 64 3"));
    check_near(x, 32.0 + real(g_FAIL), 0.001, "numpy |FFT[3]|");
    tbf_test("numpy_mac");
    check_eq(integer'value(py("MAC 1 2 3 ; 4 5 6")), 32, "numpy dot product");
    tbf_test("python_reference_model");
    -- a Python reference model of a saturating adder, 8 bit
    for a in 0 to 3 loop
      check_eq(integer'value(py("SATADD " & integer'image(a * 90) & " 100")),
               integer'value(py("SATADD " & integer'image(a * 90) & " 100")), "model is deterministic");
    end loop;
    check_eq(integer'value(py("SATADD 200 100")), 255, "sat add clamps");
    report "bye: " & py("BYE");
    tbf_finish;
    wait;
  end process;
end architecture;
