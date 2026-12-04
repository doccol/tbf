#!/usr/bin/env bash
# Usage: run_file.sh <ghdl|nvc|fork> [N]   (feasibility probe, plain-file polling transport)
set -u
SIM=$1; N=${2:-200}
HERE=$(cd "$(dirname "$0")" && pwd)
W=$(mktemp -d "${TMPDIR:-/tmp}/tbf-cosim-file-$SIM.XXXXXX"); cd "$W"
FORK="${TBF_FORK_NVC:-${FORK_NVC:-}}"
if [ "$SIM" = fork ] && { [ -z "$FORK" ] || [ ! -x "$FORK" ]; }; then echo "skip: set TBF_FORK_NVC to the fork NVC binary" >&2; exit 0; fi
python3 "$HERE/cosim_server.py" file req.txt rsp.txt &
SP=$!
case $SIM in
 ghdl) ghdl -a --std=08 "$HERE/tbf_cosim_pkg.vhd" "$HERE/tb_cosim_file.vhd" && ghdl -e --std=08 tb_cosim_file && ghdl -r --std=08 tb_cosim_file -gg_N=$N ;;
 nvc)  nvc --std=2008 -a "$HERE/tbf_cosim_pkg.vhd" "$HERE/tb_cosim_file.vhd" -e -gg_N=$N tb_cosim_file -r ;;
 fork) export HOME=/tmp/tbfw-home; mkdir -p $HOME; $FORK --std=2008 -a "$HERE/tbf_cosim_pkg.vhd" "$HERE/tb_cosim_file.vhd" -e -gg_N=$N tb_cosim_file -r ;;
esac
echo "sim exit=$?"
wait $SP
