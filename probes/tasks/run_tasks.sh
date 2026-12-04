#!/usr/bin/env bash
# Usage: run_tasks.sh <ghdl|nvc|fork> [g_FAIL]   (feasibility probe, worker pool)
set -u
SIM=$1; FAIL=${2:-0}
HERE=$(cd "$(dirname "$0")" && pwd); L=$HERE/../..
W=$(mktemp -d "${TMPDIR:-/tmp}/tbf-tasks-$SIM.XXXXXX"); cd "$W"
FORK="${TBF_FORK_NVC:-${FORK_NVC:-}}"
CORE="$L/src/tbf_ctrl_pkg.vhd $L/src/tbf_pkg.vhd"
case $SIM in
 ghdl) for f in $CORE; do ghdl -a --std=08 -frelaxed --work=tbf $f || exit 1; done
       ghdl -a --std=08 -frelaxed --work=work -P. "$HERE/tbf_task_pkg.vhd" "$HERE/tb_tasks.vhd" && ghdl -e --std=08 -frelaxed -P. tb_tasks && ghdl -r --std=08 -P. tb_tasks --assert-level=failure -gg_FAIL=$FAIL ;;
 nvc|fork) N=nvc; if [ $SIM = fork ]; then if [ -z "$FORK" ] || [ ! -x "$FORK" ]; then echo "skip: set TBF_FORK_NVC to the fork NVC binary" >&2; exit 0; fi; N=$FORK; export HOME="${TMPDIR:-/tmp}/tbfw-home"; mkdir -p $HOME; fi
       for f in $CORE; do $N --std=2008 --work=tbf:tbf -a $f || exit 1; done
       $N --std=2008 --work=work:work -L . -L tbf -a "$HERE/tbf_task_pkg.vhd" "$HERE/tb_tasks.vhd" && $N --std=2008 --work=work:work -L . -L tbf -e -gg_FAIL=$FAIL tb_tasks -r ;;
esac
echo "RUN $SIM tasks g_FAIL=$FAIL exit=$?"
