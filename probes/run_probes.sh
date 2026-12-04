#!/usr/bin/env bash
# Run every tbf weak-spot feasibility probe on GHDL, stock NVC and fork NVC.
# Usage: probes/run_probes.sh (from the tbf directory) [N_cosim]
# Each probe prints PASS/FAIL lines from its own runner; the exit code is the
# number of failed runs. Probes write only to mktemp directories.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
N=${1:-2000}
export HOME="${HOME:-${TMPDIR:-/tmp}}"
fails=0
run() { # name, command...
  local name=$1; shift
  if out=$("$@" 2>&1); then echo "PASS $name"; else echo "FAIL $name"; echo "$out" | tail -15; fails=$((fails + 1)); fi
}
for sim in ghdl nvc fork; do
  run "cosim-fifo $sim"  bash -c "$HERE/cosim/run_fifo.sh $sim $N 2>&1 | grep -q 'COSIM-FIFO PASS'"
  run "cosim-file $sim"  bash -c "$HERE/cosim/run_file.sh $sim $N 2>&1 | grep -q 'COSIM-FILE PASS'"
  run "tasks $sim"       bash -c "$HERE/tasks/run_tasks.sh $sim 0 | grep -q 'RESULT=PASS'"
  run "tasks-fail $sim"  bash -c "$HERE/tasks/run_tasks.sh $sim 1 | grep -q 'RESULT=FAIL'"
  run "rand $sim"        bash -c "$HERE/rand/run_rand.sh $sim 0 | grep -q 'RESULT=PASS'"
  run "rand-fail $sim"   bash -c "$HERE/rand/run_rand.sh $sim 1 | grep -q 'RESULT=FAIL'"
done
run "pytest wrapper" bash -c "cd '$HERE/..' && PYTHONPATH=probes/pytest python3 -m pytest -q probes/pytest"
echo "failed runs: $fails"
exit $fails
