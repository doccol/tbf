#!/usr/bin/env bash
# Probe: call a C function from VHDL through VHPIDIRECT.
# Usage: run_ffi.sh   (reports one line per simulator; exit 0 always, it is a survey)
HERE=$(cd "$(dirname "$0")" && pwd)
W=$(mktemp -d /tmp/tbf-ffi.XXXXXX); cd "$W"
gcc -shared -fPIC -o libshim.so "$HERE/shim.c" || exit 1
export HOME="${HOME:-${TMPDIR:-/tmp}}"
# GHDL: needs a gcc/llvm backend for -Wl,...; a typical mcode build cannot use VHPIDIRECT.
ghdl -a --std=08 "$HERE/tb_ffi.vhd" && ghdl -e --std=08 tb_ffi
if ghdl -r --std=08 tb_ffi 2>&1 | grep -q "FFI PASS"; then echo "ghdl: PASS"; else
  if LD_PRELOAD=$PWD/libshim.so ghdl -r --std=08 tb_ffi 2>&1 | grep -q "FFI PASS"; then echo "ghdl: PASS (LD_PRELOAD)"; else echo "ghdl(mcode): FAIL, user VHPIDIRECT not resolvable"; fi; fi
nvc --std=2008 -a "$HERE/tb_ffi.vhd" -e tb_ffi && nvc --std=2008 -r --load=./libshim.so tb_ffi 2>&1 | grep -q "FFI PASS" && echo "nvc: PASS (--load)" || echo "nvc: FAIL"
F="${TBF_FORK_NVC:-${FORK_NVC:-}}"
if [ -z "$F" ] || [ ! -x "$F" ]; then
  echo "skip fork: set TBF_FORK_NVC to the fork NVC binary"
else
  export HOME="${TMPDIR:-/tmp}/tbfw-home"; mkdir -p "$HOME"
  $F --std=2008 -a "$HERE/tb_ffi.vhd" -e tb_ffi && $F --std=2008 -r --load=./libshim.so tb_ffi 2>&1 | grep -q "FFI PASS" && echo "fork: PASS (--load)" || echo "fork: FAIL"
fi
