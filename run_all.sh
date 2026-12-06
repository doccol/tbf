#!/usr/bin/env bash
# Run every tbf testbench on ghdl, stock nvc and the fork nvc, plus the
# deliberate-failure variants (these must exit non-zero with a TBF FAIL line).
# Usage: run_all.sh [sim ...]   (default: ghdl nvc fork)
set -u
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# Compile order lives in src/manifest.txt; run.sh reads it for every bench.
# shellcheck source=src/read_manifest.sh
. "$HERE/src/read_manifest.sh"
tbf_read_manifest "$HERE" "src/tbf_hal_portable_body.vhd" || exit 2
SIMS=("$@"); [[ ${#SIMS[@]} -eq 0 ]] && SIMS=(ghdl nvc fork)
PASS=(tb_tbf_trace tb_tbf_finish_rules tb_tbf_core tb_tbf_time tb_tbf_seq tb_tbf_queue tb_tbf_wb tb_tbf_vec tb_tbf_tbv2 tb_tbf_timer tb_tbf_fifo tb_tbf_rand tb_tbf_fifo_rand tb_tbf_tasks tb_tbf_wb_tasks tb_tbf_tasks_stress tb_tbf_task_attr tb_tbf_task_scan tb_tbf_axis tb_tbf_axil tb_tbf_axil_slave tb_tbf_axi4_slave tb_tbf_apb tb_tbf_avmm tb_tbf_sb tb_tbf_cov tb_tbf_uart tb_tbf_spi tb_tbf_i2c tb_tbf_evt tb_tbf_mon tb_tbf_mon_glitch tb_tbf_ep tb_tbf_ep_uart tb_tbf_ep_wb tb_tbf_ep_axis tb_tbf_ep_pin tb_tbf_ep_rmii tb_tbf_hal tb_tbf_hal_bulk tb_tbf_blob tb_tbf_mon_pipe tb_tbf_l2 tb_tbf_sig tb_tbf_blob_many tb_tbf_lrm_shift tb_tbf_lrm_image tb_tbf_lrm_textio tb_tbf_lrm_trap)
PASSG=("tb_tbf_finish_rules:g_CASE=2" "tb_tbf_finish_rules:g_CASE=4")
# tb:generic:expected text in the output
FAILS=("tb_tbf_trace:g_FAIL=1:TBF FAIL tb_tbf_trace"
       "tb_tbf_finish_rules:g_CASE=1:no_checks"
       "tb_tbf_finish_rules:g_CASE=3:scoreboard_drain"
       "tb_tbf_core:g_FAIL=1:TBF FAIL tb_tbf_core.deliberate_fail"
       "tb_tbf_core:g_FAIL=3:TBF FAIL tb_tbf_core.wide_fail"
       "tb_tbf_time:g_FAIL=1:2148000000"
       "tb_tbf_seq:g_FAIL=1:delta-cycle glitch"
       "tb_tbf_seq:g_FAIL=2:glitch/drop"
       "tb_tbf_seq:g_FAIL=3:early transition"
       "tb_tbf_seq:g_FAIL=4:not seen within"
       "tb_tbf_seq:g_FAIL=5:illegal intermediate state"
       "tb_tbf_queue:g_FAIL=1:TBF FAIL tb_tbf_queue"
       "tb_tbf_wb:g_FAIL=2:ack timeout"
       "tb_tbf_vec:g_FAIL=1:TBF FAIL tb_tbf_vec"
       "tb_tbf_tbv2:g_FAIL=1:TBF FAIL tb_tbf_tbv2"
       "tb_tbf_timer:g_FAULT=1:TBF FAIL tb_tbf_timer.pwm_duty"
       "tb_tbf_fifo:g_FAULT=1:TBF FAIL tb_tbf_fifo.stream"
       "tb_tbf_rand:g_FAIL=1:TBF FAIL tb_tbf_rand"
       "tb_tbf_fifo_rand:g_FAULT=1:TBF FAIL tb_tbf_fifo_rand.stream"
       "tb_tbf_tasks:g_FAIL=1:TBF FAIL tb_tbf_tasks.worker_failure"
       "tb_tbf_wb_tasks:g_FAULT=1:TBF FAIL tb_tbf_wb_tasks."
       "tb_tbf_tasks_stress:g_FAIL=1:TBF FAIL tb_tbf_tasks_stress.verify"
       "tb_tbf_task_scan:g_FAIL=1:TBF FAIL tb_tbf_task_scan"
       "tb_tbf_task_attr:g_FAIL=1:boom_after_await"
       "tb_tbf_task_attr:g_FAIL=2:ack timeout"
       "tb_tbf_wb:g_FAIL=3:sel merge"
       "tb_tbf_wb_tasks:g_FAULT=2:task=burst_stall"
       "tb_tbf_axis:g_FAIL=1:TBF FAIL tb_tbf_axis"
       "tb_tbf_axis:g_FAIL=2:TBF FAIL tb_tbf_axis"
       "tb_tbf_axis:g_FAIL=3:is above 99"
       "tb_tbf_sb:g_FAIL=1:TBF FAIL tb_tbf_sb"
       "tb_tbf_sb:g_FAIL=2:TBF FAIL tb_tbf_sb"
       "tb_tbf_sb:g_FAIL=3:unexpected key"
       "tb_tbf_cov:g_FAIL=1:TBF FAIL tb_tbf_cov"
       "tb_tbf_uart:g_FAIL=1:TBF FAIL tb_tbf_uart"
       "tb_tbf_uart:g_FAIL=2:TBF FAIL tb_tbf_uart"
       "tb_tbf_spi:g_FAIL=1:TBF FAIL tb_tbf_spi"
       "tb_tbf_spi:g_FAIL=2:TBF FAIL tb_tbf_spi"
       "tb_tbf_i2c:g_FAIL=1:TBF FAIL tb_tbf_i2c"
       "tb_tbf_i2c:g_FAIL=2:TBF FAIL tb_tbf_i2c"
       "tb_tbf_evt:g_FAIL=1:TBF FAIL tb_tbf_evt"
       "tb_tbf_evt:g_FAIL=2:TBF FAIL tb_tbf_evt"
       "tb_tbf_mon:g_FAIL=1:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=2:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=3:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=4:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=5:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=6:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=7:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=8:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=9:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=10:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=11:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=12:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=13:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=14:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=15:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=16:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=17:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=18:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=19:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=20:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=21:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=22:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon:g_FAIL=23:TBF FAIL tb_tbf_mon"
       "tb_tbf_mon_glitch:g_FAIL=1:mon gl_mon glitch"
       "tb_tbf_mon_glitch:g_FAIL=2:mon gl_vec glitch"
       "tb_tbf_mon_pipe:g_FAIL=1:TBF FAIL tb_tbf_mon_pipe"
       "tb_tbf_mon_pipe:g_FAIL=2:TBF FAIL tb_tbf_mon_pipe"
       "tb_tbf_l2:g_FAIL=1:TBF FAIL tb_tbf_l2"
       "tb_tbf_sig:g_FAIL=1:sig window 4"
       "tb_tbf_ep:g_FAIL=1:TBF FAIL tb_tbf_ep"
       "tb_tbf_ep:g_FAIL=2:TBF FAIL tb_tbf_ep"
       "tb_tbf_ep_uart:g_FAIL=1:TBF FAIL tb_tbf_ep_uart"
       "tb_tbf_ep_uart:g_FAIL=2:TBF FAIL tb_tbf_ep_uart"
       "tb_tbf_ep_uart:g_FAIL=3:TBF FAIL tb_tbf_ep_uart"
       "tb_tbf_ep_wb:g_FAIL=1:TBF FAIL tb_tbf_ep_wb"
       "tb_tbf_ep_wb:g_FAIL=2:TBF FAIL tb_tbf_ep_wb"
       "tb_tbf_ep_axis:g_FAIL=1:TBF FAIL tb_tbf_ep_axis"
       "tb_tbf_ep_axis:g_FAIL=2:TBF FAIL tb_tbf_ep_axis"
       "tb_tbf_ep_pin:g_FAIL=1:TBF FAIL tb_tbf_ep_pin"
       "tb_tbf_ep_pin:g_FAIL=2:TBF FAIL tb_tbf_ep_pin"
       "tb_tbf_ep_pin:g_FAIL=3:TBF FAIL tb_tbf_ep_pin"
       "tb_tbf_ep_rmii:g_FAIL=1:TBF FAIL tb_tbf_ep_rmii"
       "tb_tbf_ep_rmii:g_FAIL=2:TBF FAIL tb_tbf_ep_rmii"
       "tb_tbf_ep_rmii:g_FAIL=3:TBF FAIL tb_tbf_ep_rmii"
       "tb_tbf_hal:g_FAIL=1:TBF FAIL tb_tbf_hal"
       "tb_tbf_hal_bulk:g_FAIL=1:TBF FAIL tb_tbf_hal_bulk"
       "tb_tbf_blob:g_FAIL=1:cannot read blob:99"
       "tb_tbf_blob:g_FAIL=2:cannot read blob_missing.bin"
       "tb_tbf_axil:g_FAIL=1:reg0"
       "tb_tbf_axil:g_FAIL=2:bresp"
       "tb_tbf_axil:g_FAIL=3:timeout"
       "tb_tbf_axil_slave:g_FAIL=1:deliberate_mismatch"
       "tb_tbf_axi4_slave:g_FAIL=1:deliberate_beat_mismatch"
       "tb_tbf_apb:g_FAIL=1:reg0"
       "tb_tbf_avmm:g_FAIL=1:reg0")
# LRM conformance pack runtime traps: tb_tbf_lrm_trap g_CASE=1..20 (10 textio-path
# traps, then the same 10 as report-only VM-path twins). The simulator must stop at
# the illegal operation: exit non-zero, "LRM BEFORE <name>" printed, "LRM AFTER" not.
LRM_TRAPS=(idx_var idx_sig nat_neg len_mismatch div_zero succ_last pred_first val_range sub_range mod_zero)
LRM_TRAPS+=("${LRM_TRAPS[@]/%/_vm}")
bad=0
for s in "${SIMS[@]}"; do
  for t in "${PASS[@]}"; do
    out=$("$HERE/run.sh" "$s" "$t" 2>&1)
    if grep -q "RUN $s $t exit=0" <<<"$out"; then
      echo "ok    $s $t"
      if [[ "$t" == tb_tbf_rand ]]; then
        if grep '^RANDSIG ' <<<"$out" | diff -u "$HERE/data/golden_randsig.txt" - >/dev/null; then
          echo "ok    $s $t golden"
        else
          echo "FAIL  $s $t golden"
          bad=1
        fi
      fi
      if [[ "$t" == tb_tbf_tasks ]]; then
        if grep '^TASKSIG ' <<<"$out" | diff -u "$HERE/data/golden_tasksig.txt" - >/dev/null; then
          echo "ok    $s $t golden"
        else
          echo "FAIL  $s $t golden"
          bad=1
        fi
      fi
    else
      echo "FAIL  $s $t"
      bad=1
    fi
  done
  for g in "${PASSG[@]}"; do
    IFS=: read -r t gen <<<"$g"
    out=$("$HERE/run.sh" "$s" "$t" "$gen" 2>&1)
    if grep -q "RUN $s $t exit=0" <<<"$out"; then
      echo "ok    $s $t $gen"
    else
      echo "FAIL  $s $t $gen"
      bad=1
    fi
  done
  for f in "${FAILS[@]}"; do
    IFS=: read -r t g want <<<"$f"
    out=$("$HERE/run.sh" "$s" "$t" "$g" 2>&1)
    ok_fail=0
    if grep -q "RUN $s $t exit=[1-9]" <<<"$out" && grep -q "$want" <<<"$out"; then
      ok_fail=1
    fi
    if [[ "$t" == tb_tbf_tasks || "$t" == tb_tbf_wb_tasks || "$t" == tb_tbf_task_attr ]] && ! grep -q "task=" <<<"$out"; then
      ok_fail=0
    fi
    if [[ $ok_fail -eq 1 ]]; then echo "ok    $s $t $g (fails as intended)"; else echo "FAIL  $s $t $g (expected a TBF failure)"; bad=1; fi
  done
  for i in "${!LRM_TRAPS[@]}"; do
    name=${LRM_TRAPS[$i]}
    out=$("$HERE/run.sh" "$s" tb_tbf_lrm_trap "g_CASE=$((i + 1))" 2>&1)
    if grep -q "RUN $s tb_tbf_lrm_trap exit=[1-9]" <<<"$out" && grep -Eq "LRM BEFORE $name( |$)" <<<"$out" && ! grep -Eq "LRM AFTER $name( |$)" <<<"$out"; then
      echo "ok    $s tb_tbf_lrm_trap g_CASE=$((i + 1)) $name (traps as intended)"
    else
      echo "FAIL  $s tb_tbf_lrm_trap g_CASE=$((i + 1)) $name (expected a runtime trap)"; bad=1
    fi
  done
  # Warm rig (tbf_rig_pkg): 30 flows in one process, a guard-window trip, and a state leak.
  if command -v cygpath >/dev/null 2>&1; then EXW=$(cygpath -m "$HERE/examples"); else EXW="$HERE/examples"; fi
  out=$("$HERE/run.sh" "$s" tb_tbf_rig "g_SCRIPT=$EXW/rig_demo.script" 2>&1)
  npass=$(grep -c "^TBF FLOW .* RESULT=PASS" <<<"$out")
  if grep -q "RUN $s tb_tbf_rig exit=0" <<<"$out" && [[ "$npass" -eq 30 ]]; then echo "ok    $s tb_tbf_rig rig_demo (30 flows warm)"; else echo "FAIL  $s tb_tbf_rig rig_demo ($npass flows passed)"; bad=1; fi
  out=$("$HERE/run.sh" "$s" tb_tbf_rig "g_SCRIPT=$EXW/rig_guard_fail.script" 2>&1)
  if grep -q "RUN $s tb_tbf_rig exit=[1-9]" <<<"$out" && grep -q "mon guard window" <<<"$out"; then echo "ok    $s tb_tbf_rig rig_guard_fail (fails as intended)"; else echo "FAIL  $s tb_tbf_rig rig_guard_fail (expected a guard trip)"; bad=1; fi
  out=$("$HERE/run.sh" "$s" tb_tbf_rig "g_SCRIPT=$EXW/rig_leak.script" g_LEAK=1 2>&1)
  if grep -q "RUN $s tb_tbf_rig exit=[1-9]" <<<"$out" && grep -q "TBF FAIL tb_tbf_rig" <<<"$out"; then echo "ok    $s tb_tbf_rig rig_leak (fails warm as intended)"; else echo "FAIL  $s tb_tbf_rig rig_leak (expected a warm failure)"; bad=1; fi
done
# CLI extras. run.sh has no :: filter, no legacy path, and no foreign_assert
# rewrite, so these stay out of PASS/FAILS. flat_pins must exit 0. The legacy
# assert bench has no tbf lifecycle; the run must exit 0 and write a summary
# marked legacy. tb_tbf_raw_assert must FAIL via tbf run (foreign_assert) and
# PASS with --allow-assert.
for s in "${SIMS[@]}"; do
  flat_dir="$HERE/build/tbf-cli/$s/tb_tbf_axil_flat_pins"
  mkdir -p "$flat_dir"
  if (
    cd "$HERE" && PYTHONPATH=py python3 -m tbf run "tb_tbf_axil::flat_pins" --sim "$s" --workdir "$flat_dir"
  ) >"$flat_dir/cli.log" 2>&1; then
    echo "ok    $s tb_tbf_axil::flat_pins"
  else
    echo "FAIL  $s tb_tbf_axil::flat_pins"
    bad=1
  fi
  leg_dir="$HERE/build/tbf-cli/$s/tb_legacy_assert"
  mkdir -p "$leg_dir"
  if (
    cd "$HERE" && PYTHONPATH=py python3 -m tbf run tb_legacy_assert --sim "$s" --workdir "$leg_dir"
  ) >"$leg_dir/cli.log" 2>&1 && grep -q '"legacy": true' "$leg_dir/tbf_summary.json"; then
    echo "ok    $s tb_legacy_assert"
  else
    echo "FAIL  $s tb_legacy_assert"
    bad=1
  fi
  # foreign_assert lives in the Python runner, not run.sh (VHDL still prints PASS).
  raw_fail_dir="$HERE/build/tbf-cli/$s/tb_tbf_raw_assert"
  mkdir -p "$raw_fail_dir"
  if (
    cd "$HERE" && PYTHONPATH=py python3 -m tbf run tb_tbf_raw_assert --sim "$s" --workdir "$raw_fail_dir"
  ) >"$raw_fail_dir/cli.log" 2>&1; then
    echo "FAIL  $s tb_tbf_raw_assert (expected foreign_assert)"
    bad=1
  elif grep -q foreign_assert "$raw_fail_dir/tbf_summary.json"; then
    echo "ok    $s tb_tbf_raw_assert (foreign_assert)"
  else
    echo "FAIL  $s tb_tbf_raw_assert (expected foreign_assert)"
    bad=1
  fi
  raw_dir="$HERE/build/tbf-cli/$s/tb_tbf_raw_assert_allow"
  mkdir -p "$raw_dir"
  if (
    cd "$HERE" && PYTHONPATH=py python3 -m tbf run tb_tbf_raw_assert --sim "$s" --allow-assert --workdir "$raw_dir"
  ) >"$raw_dir/cli.log" 2>&1 && grep -q "RESULT=PASS" "$raw_dir/cli.log"; then
    echo "ok    $s tb_tbf_raw_assert --allow-assert"
  else
    echo "FAIL  $s tb_tbf_raw_assert --allow-assert"
    bad=1
  fi
done
# Optional adapters (OSVVM/VUnit): self-checking pytest, skipped when the foreign libraries are absent.
PYBIN=$(command -v python3 || command -v python || true)
PYTEST_CMD=()
if [[ -n "$PYBIN" ]] && "$PYBIN" -c "import pytest" >/dev/null 2>&1; then
  PYTEST_CMD=("$PYBIN" -m pytest)
elif command -v pytest >/dev/null 2>&1; then
  PYTEST_CMD=(pytest)
fi
if [[ ${#PYTEST_CMD[@]} -gt 0 ]]; then
  aout=$(cd "$HERE" && PYTHONPATH="$HERE/py${PYTHONPATH:+:$PYTHONPATH}" "${PYTEST_CMD[@]}" -q -rs pytests/test_adapters.py 2>&1); arc=$?
  if [[ $arc -ne 0 ]]; then echo "FAIL  adapters (test_adapters.py)"; bad=1
  elif grep -q "passed" <<<"$aout" && ! grep -q "SKIPPED" <<<"$aout"; then echo "ok    adapters (osvvm + vunit)"
  else echo "skip  adapters (OSVVM/VUnit not installed)"; fi
  vout=$(cd "$HERE" && PYTHONPATH="$HERE/py${PYTHONPATH:+:$PYTHONPATH}" "${PYTEST_CMD[@]}" -q -rs pytests/test_vunit_compat.py 2>&1); vrc=$?
  if [[ $vrc -ne 0 ]]; then echo "FAIL  vunit_compat (test_vunit_compat.py)"; bad=1
  elif grep -q "passed" <<<"$vout"; then echo "ok    vunit_compat (setup/cleanup + run filter + check_equal)"
  else echo "skip  vunit_compat (shim sources or simulators absent)"; fi
else
  echo "skip  adapters (no python/pytest)"
fi
exit $bad
