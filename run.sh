#!/usr/bin/env bash
# Compile and run a tbf testbench with ghdl, stock nvc, or the fork nvc.
# Usage: <tbf>/run.sh <ghdl|nvc|fork> <tb_name> [g_NAME=VALUE ...]
# Library packages come from src/manifest.txt (same order as sims.py and
# Run-TbfQuesta.bat). The case below lists only DUT and bench files. Packages
# that are not in the tree yet are skipped. The testbench file itself must exist.
# JSON summary is written in $ROOT/build/tbf/<sim>/<tb_name>/ because that
# directory is the simulator cwd.
set -uo pipefail

# LIB is the tbf directory. ROOT is the project root that holds build/ and the
# DUT sources under lib/<mod>/rtl: the host repo when tbf is checked out at
# <host>/lib/tbf (git submodule), else the tbf directory itself (standalone,
# DUT fixtures under <tbf>/lib/). TBF_PROJECT_ROOT overrides.
LIB=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
if [[ -n "${TBF_PROJECT_ROOT:-}" ]]; then
  ROOT=$(cd "$TBF_PROJECT_ROOT" && pwd)
elif [[ "$(basename "$(dirname "$LIB")")" == lib && -d "$LIB/../common/rtl" ]]; then
  ROOT=$(cd "$LIB/../.." && pwd)
else
  ROOT="$LIB"
fi

# Under MSYS2/Git-Bash a native Windows simulator cannot open /c/... paths:
# hand it mixed-style paths (C:/...). A no-op everywhere else.
winpath() {
  if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi
}

if [[ -z "${GHDL:-}" ]]; then
  if command -v ghdl >/dev/null 2>&1; then
    GHDL=$(command -v ghdl)
  elif [[ -n "${HOME:-}" && -x "$HOME/.local/bin/ghdl" ]]; then
    GHDL="$HOME/.local/bin/ghdl"
  else
    GHDL=ghdl
  fi
fi
if [[ -z "${NVC:-}" ]]; then
  if command -v nvc >/dev/null 2>&1; then
    NVC=$(command -v nvc)
  elif [[ -n "${HOME:-}" && -x "$HOME/.local/bin/nvc" ]]; then
    NVC="$HOME/.local/bin/nvc"
  else
    NVC=nvc
  fi
fi
FORK_NVC="${FORK_NVC:-${TBF_FORK_NVC:-}}"
if [[ -z "${FORKLINE:-}" ]]; then
  if command -v forkline >/dev/null 2>&1; then
    FORKLINE=$(command -v forkline)
  else
    FORKLINE=forkline
  fi
fi
TBF_FORKLINE_STOP="${TBF_FORKLINE_STOP:-3600sec}"

if [[ $# -lt 2 ]]; then
  echo "usage: run.sh <ghdl|nvc|fork|forkline> <tb_name> [g_NAME=VALUE ...]" >&2
  exit 2
fi

SIM="$1"
TB="$2"
shift 2

# Packages come from src/manifest.txt. This case lists only DUT and bench
# files (everything outside src/). A path "../<mod>/..." is <ROOT>/lib/<mod>/...
# and "../tbf/..." is inside the tbf directory. Unknown names fall back to examples/<tb>.vhd.
case "$TB" in
  tb_tbf_uart)
    EXTRAS=(
      ../common/rtl/wb_pkg.vhd
      ../uart/rtl/uart_tx.vhd
      ../uart/rtl/uart_rx.vhd
      ../common/rtl/byte_fifo.vhd
      ../uart/rtl/uart_ctrl.vhd
      examples/tb_tbf_uart.vhd
    )
    ;;
  tb_tbf_spi)
    EXTRAS=(
      ../common/rtl/wb_pkg.vhd
      ../spi/rtl/spi_master.vhd
      ../spi/rtl/spi_slave.vhd
      examples/tb_tbf_spi.vhd
    )
    ;;
  tb_tbf_i2c)
    EXTRAS=(
      ../common/rtl/wb_pkg.vhd
      ../i2c/rtl/i2c_master.vhd
      examples/tb_tbf_i2c.vhd
    )
    ;;
  tb_tbf_timer)
    EXTRAS=(
      ../common/rtl/wb_pkg.vhd
      ../timer/rtl/timer_ctrl.vhd
      examples/tb_tbf_timer.vhd
    )
    ;;
  tb_tbf_sig)
    # analyze() sends src/* to library tbf. This path is outside src/ so the
    # same package is compiled into work for dbg_sig_misr and the bench.
    EXTRAS=(
      ../tbf/src/tbf_sig_pkg.vhd
      ../debug/rtl/dbg_sig_misr.vhd
      examples/tb_tbf_sig.vhd
    )
    ;;
  tb_tbf_fifo)
    EXTRAS=(
      ../common/rtl/byte_fifo.vhd
      examples/tb_tbf_fifo.vhd
    )
    ;;
  tb_tbf_fifo_rand)
    EXTRAS=(
      ../common/rtl/byte_fifo.vhd
      examples/tb_tbf_fifo_rand.vhd
    )
    ;;
  tb_tbf_wb_tasks)
    EXTRAS=(
      ../common/rtl/wb_pkg.vhd
      ../timer/rtl/timer_ctrl.vhd
      examples/tb_tbf_wb_tasks.vhd
    )
    ;;
  tb_tbf_py_fir)
    EXTRAS=(
      examples/dut/fir_sync.vhd
      examples/tb_tbf_py_fir.vhd
    )
    ;;
  tb_tbf_fault_toy)
    EXTRAS=(
      examples/dut/fault_toy.vhd
      examples/tb_tbf_fault_toy.vhd
    )
    ;;
  tb_tbf_init_mismatch)
    EXTRAS=(
      examples/dut/init_mismatch.vhd
      examples/tb_tbf_init_mismatch.vhd
    )
    ;;
  tb_tbf_rle_whatif)
    EXTRAS=(
      ../eth/rtl/udp_cap_rle.vhd
      examples/tb_tbf_rle_whatif.vhd
    )
    ;;
  *)
    EXTRAS=("examples/${TB}.vhd")
    ;;
esac

# HAL body: portable unless this is fork NVC or forkline with --tbf-abi and TBF_ACCEL=auto|on.
TBF_ACCEL="${TBF_ACCEL:-auto}"
HAL_BODY="src/tbf_hal_portable_body.vhd"
if [[ "$SIM" == fork || "$SIM" == forkline ]]; then
  _ABI_BIN="$FORK_NVC"
  _ABI_LABEL="fork NVC"
  if [[ "$SIM" == forkline ]]; then
    _ABI_BIN="$FORKLINE"
    _ABI_LABEL="forkline"
  fi
  if [[ "$TBF_ACCEL" == "on" || "$TBF_ACCEL" == "auto" ]]; then
    if "$_ABI_BIN" --tbf-abi >/dev/null 2>&1; then
      HAL_BODY="src/tbf_hal_nvc_body.vhd"
    else
      if [[ "$TBF_ACCEL" == "on" ]]; then
        echo "tbf: --accel on: ${_ABI_LABEL} has no --tbf-abi, using portable HAL body" >&2
      else
        echo "tbf: --accel auto: ${_ABI_LABEL} has no --tbf-abi, using portable HAL body" >&2
      fi
    fi
  fi
elif [[ "$TBF_ACCEL" == "on" ]]; then
  echo "tbf: --accel on ignored for $SIM; compiling the portable HAL body" >&2
fi

# shellcheck source=src/read_manifest.sh
. "$LIB/src/read_manifest.sh"
tbf_read_manifest "$LIB" "$HAL_BODY" || exit 2
SOURCES=("${TBF_MANIFEST_SRCS[@]}" "${EXTRAS[@]}")

OUT="$ROOT/build/tbf/${SIM}/${TB}"
mkdir -p "$OUT"
cd "$OUT"

gargs=()
for spec in "$@"; do
  gargs+=("-g${spec}")
done

# tb_tbf_vec and tb_tbf_tbv2 read golden files from lib/tbf/data. Pass the
# absolute directory unless the caller already set g_DATA_DIR.
if [[ ( "$TB" == tb_tbf_vec || "$TB" == tb_tbf_tbv2 ) && -f "$LIB/examples/${TB}.vhd" ]]; then
  has_data_dir=0
  for spec in "$@"; do
    if [[ "$spec" == g_DATA_DIR=* ]]; then
      has_data_dir=1
    fi
  done
  if [[ $has_data_dir -eq 0 ]]; then
    if [[ "$SIM" == ghdl || "$SIM" == forkline ]]; then
      gargs+=("-gg_DATA_DIR=$(winpath "${LIB}/data")/")
    else
      gargs+=("-g" "g_DATA_DIR=$(winpath "${LIB}/data")/")
    fi
  fi
fi

rc=0
note() { echo "$*" >&2; }

analyze() {
  local rel="$1"
  local abs
  case "$rel" in
    ../tbf/*) abs="$LIB/${rel#../tbf/}" ;;
    ../*) abs="$ROOT/lib/${rel#../}" ;;
    *) abs="$LIB/$rel" ;;
  esac
  local base lib
  base=$(basename "$rel" .vhd)
  if [[ ! -f "$abs" ]]; then
    if [[ "$base" == "$TB" ]]; then
      note "error: testbench file not found: $abs"
      return 2
    fi
    note "skip missing source: $rel"
    return 0
  fi
  lib=work
  if [[ "$rel" == src/* ]]; then
    lib=tbf
  fi
  case "$SIM" in
    ghdl)
      if [[ "$lib" == tbf ]]; then
        "$GHDL" -a --std=08 -frelaxed --work=tbf "$(winpath "$abs")"
      else
        "$GHDL" -a --std=08 -frelaxed --work=work -P. "$(winpath "$abs")"
      fi
      ;;
    nvc|fork)
      if [[ "$lib" == tbf ]]; then
        env HOME="$SIM_HOME" "$NVC_BIN" --std=2008 --work=tbf:tbf -a "$(winpath "$abs")"
      else
        env HOME="$SIM_HOME" "$NVC_BIN" --std=2008 --work=work:work -L . -L tbf -a "$(winpath "$abs")"
      fi
      ;;
    forkline)
      if [[ "$lib" == tbf ]]; then
        cp -f "$abs" "$OUT/forkline-tbf/$(basename "$abs")"
      else
        FORKLINE_WORK_SRCS+=("$(winpath "$abs")")
      fi
      ;;
    *)
      note "unknown simulator: $SIM"
      return 2
      ;;
  esac
}

SIM_HOME="${HOME:-/tmp}"
NVC_BIN="$NVC"
if [[ "$SIM" == fork ]]; then
  if [[ -z "$FORK_NVC" || ! -x "$FORK_NVC" ]]; then
    echo "tbf: fork NVC not configured (set FORK_NVC or TBF_FORK_NVC)" >&2
    exit 2
  fi
  SIM_HOME="${TMPDIR:-/tmp}/tbfw-home"
  mkdir -p "$SIM_HOME"
  NVC_BIN="$FORK_NVC"
fi

if [[ "$SIM" == forkline ]]; then
  rm -rf "$OUT/forkline-tbf"
  mkdir -p "$OUT/forkline-tbf"
  FORKLINE_WORK_SRCS=()
fi

for src in "${SOURCES[@]}"; do
  analyze "$src" || rc=$?
  if [[ $rc -ne 0 ]]; then
    echo "RUN ${SIM} ${TB} exit=${rc}"
    exit "$rc"
  fi
done

case "$SIM" in
  ghdl)
    "$GHDL" -e --std=08 -frelaxed --work=work -P. "$TB" || rc=$?
    if [[ $rc -ne 0 ]]; then
      echo "RUN ${SIM} ${TB} exit=${rc}"
      exit "$rc"
    fi
    if [[ ${#gargs[@]} -gt 0 ]]; then
      "$GHDL" -r --std=08 --work=work -P. "$TB" --max-stack-alloc=0 --assert-level=failure "${gargs[@]}" || rc=$?
    else
      "$GHDL" -r --std=08 --work=work -P. "$TB" --max-stack-alloc=0 --assert-level=failure || rc=$?
    fi
    ;;
  nvc|fork)
    wave=()
    if [[ "$SIM" == fork ]]; then
      wave=(--wave=fail.fst --wave-on-error=20us)
    fi
    if [[ ${#gargs[@]} -gt 0 ]]; then
      env HOME="$SIM_HOME" "$NVC_BIN" --std=2008 --work=work:work -L . -L tbf -e "${gargs[@]}" "$TB" || rc=$?
    else
      env HOME="$SIM_HOME" "$NVC_BIN" --std=2008 --work=work:work -L . -L tbf -e "$TB" || rc=$?
    fi
    if [[ $rc -ne 0 ]]; then
      echo "RUN ${SIM} ${TB} exit=${rc}"
      exit "$rc"
    fi
    if [[ ${#wave[@]} -gt 0 ]]; then
      env HOME="$SIM_HOME" "$NVC_BIN" --std=2008 --work=work:work -L . -L tbf -r "${wave[@]}" "$TB" || rc=$?
    else
      env HOME="$SIM_HOME" "$NVC_BIN" --std=2008 --work=work:work -L . -L tbf -r "$TB" || rc=$?
    fi
    ;;
  forkline)
    if [[ ${#gargs[@]} -gt 0 ]]; then
      "$FORKLINE" sim --top "$TB" --stop "$TBF_FORKLINE_STOP" "${gargs[@]}" --lib "tbf=$(winpath "$OUT/forkline-tbf")" "${FORKLINE_WORK_SRCS[@]}" || rc=$?
    else
      "$FORKLINE" sim --top "$TB" --stop "$TBF_FORKLINE_STOP" --lib "tbf=$(winpath "$OUT/forkline-tbf")" "${FORKLINE_WORK_SRCS[@]}" || rc=$?
    fi
    ;;
  *)
    note "unknown simulator: $SIM"
    rc=2
    ;;
esac

echo "RUN ${SIM} ${TB} exit=${rc}"
exit "$rc"
