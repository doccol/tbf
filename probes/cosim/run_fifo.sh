#!/usr/bin/env bash
# Usage: run_fifo.sh <ghdl|nvc|fork> [N]   (feasibility probe, named-pipe transport)
set -u
SIM=$1; N=${2:-200}
HERE=$(cd "$(dirname "$0")" && pwd)
W=$(mktemp -d "${TMPDIR:-/tmp}/tbf-cosim-fifo-$SIM.XXXXXX"); cd "$W"
mkfifo req.fifo rsp.fifo
FORK="${TBF_FORK_NVC:-${FORK_NVC:-}}"
if [ "$SIM" = fork ] && { [ -z "$FORK" ] || [ ! -x "$FORK" ]; }; then echo "skip: set TBF_FORK_NVC to the fork NVC binary" >&2; exit 0; fi
python3 "$HERE/cosim_server.py" fifo-reopen req.fifo rsp.fifo &
SP=$!
case $SIM in
 ghdl) ghdl -a --std=08 --work=work "$HERE/tbf_cosim_pkg.vhd" "$HERE/tb_cosim_fifo.vhd" && ghdl -e --std=08 tb_cosim_fifo && time ghdl -r --std=08 tb_cosim_fifo -gg_N=$N ;;
 nvc)  nvc --std=2008 -a "$HERE/tbf_cosim_pkg.vhd" "$HERE/tb_cosim_fifo.vhd" -e -gg_N=$N tb_cosim_fifo -r ;;
 fork) export HOME=/tmp/tbfw-home; mkdir -p $HOME; $FORK --std=2008 -a "$HERE/tbf_cosim_pkg.vhd" "$HERE/tb_cosim_fifo.vhd" -e -gg_N=$N tb_cosim_fifo -r ;;
esac
echo "sim exit=$?"
wait $SP
