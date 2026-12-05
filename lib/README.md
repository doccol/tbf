# DUT fixtures

Snapshots of a few small fpga-library RTL files, kept at the same relative paths
(`lib/<mod>/rtl/*.vhd`) so the tbf example benches and tests run standalone.
Source: an FPGA-library tree at fd1735d. When tbf is checked out as the
`lib/tbf` submodule of fpga-library, this directory is ignored and the real
`<host>/lib/<mod>/rtl` files are used.
