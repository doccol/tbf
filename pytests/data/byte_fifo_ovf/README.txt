Frozen N4 done-gate export: planted byte_fifo overflow BMC-12 CEX
(drop r_Overflow <= '1' on write-while-full). Replay bench must FAIL
under tbf run --sim {nvc,ghdl,questa} against the planted DUT and PASS
against the good RTL in lib/common/rtl/byte_fifo.vhd.
The test plants the mutant from current RTL; this directory holds the
exported script and replay bench only.
