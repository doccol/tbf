@echo off
REM tbf on Questa (Windows): compile everything, run every testbench (pass,
REM deliberate-fail, rand/tasks golden signature capture), then the Python
REM co-sim channel with --sim questa in file mode. Writes only under
REM <repo>\build\questa. Installs nothing, edits no license/system settings.
REM
REM vsim exits 0 even when a check fails: judge by results\<case>\tbf_summary.json.
REM cmd.exe splits on an unquoted '=', so every vsim generic is quoted here:
REM "-gg_FAIL=1". (The Python side uses Popen with a list, so it passes them
REM unquoted.)
REM
REM Usage: questa\Run-TbfQuesta.bat   (from the tbf directory, standalone or as <host>\lib\tbf)
REM        set TBF_PY_ONLY=1 first to skip the VHDL-only testbenches and run the Python co-sim part only.
setlocal EnableExtensions EnableDelayedExpansion
set HERE=%~dp0
for %%I in ("%HERE%..") do set LIB=%%~fI
REM Host mode: tbf is a submodule at <host>\lib\tbf. Standalone: root is the tbf dir.
set ROOT=%LIB%
set TBFREL=.
if exist "%LIB%\..\common\rtl" for %%I in ("%LIB%\..\..") do (set ROOT=%%~fI& set TBFREL=lib\tbf)
REM Questa location, same order as the tbf CLI: QUESTA_DIR, then legacy QDIR,
REM then the directory of vsim.exe on PATH. QDIR is used internally below.
if defined QUESTA_DIR set "QDIR=%QUESTA_DIR%"
if defined QDIR if not exist "%QDIR%\vsim.exe" if exist "%QDIR%\win64\vsim.exe" set "QDIR=%QDIR%\win64"
if defined QDIR if not exist "%QDIR%\vsim.exe" if exist "%QDIR%\bin\vsim.exe" set "QDIR=%QDIR%\bin"
if not defined QDIR for %%P in (vsim.exe) do if not "%%~$PATH:P"=="" for %%D in ("%%~dp$PATH:P.") do set "QDIR=%%~fD"
if not defined QDIR (
  echo Questa not configured: set QUESTA_DIR to the folder holding vsim.exe, or put vsim on PATH
  exit /b 1
)
if not exist "%QDIR%\vsim.exe" (
  echo vsim not found at %QDIR% ^(set QUESTA_DIR to the folder holding vsim.exe^)
  exit /b 1
)
if not defined SALT_LICENSE_SERVER (
  if exist C:\licenses\intel\license.dat set SALT_LICENSE_SERVER=C:\licenses\intel\license.dat
)
set BASE=%ROOT%\build\questa
if exist "%BASE%" move "%BASE%" "%BASE%.aside%RANDOM%" >nul
set WORK=%BASE%\work
set RES=%BASE%\results
mkdir "%WORK%"
mkdir "%RES%"
cd /d "%WORK%"
set SUMMARY=%RES%\summary.txt
set MATRIX=%RES%\matrix.csv
set CLOG=%RES%\compile.log
echo tbf Questa run> "%SUMMARY%"
echo root=%ROOT%>> "%SUMMARY%"
echo qdir=%QDIR%>> "%SUMMARY%"
echo case,tb,kind,vsim_exit>> "%MATRIX%"
echo === versions ===> "%CLOG%"
"%QDIR%\vsim.exe" -version >> "%CLOG%" 2>&1
"%QDIR%\vcom.exe" -version >> "%CLOG%" 2>&1
REM vmap -c copies the vendor modelsim.ini into this clean work dir, so the
REM vmap lines below edit a local ini. Do not pass -modelsimini (vsim-7 on 2025.2).
"%QDIR%\vmap.exe" -c >> "%CLOG%" 2>&1
"%QDIR%\vlib.exe" tbf >> "%CLOG%" 2>&1
"%QDIR%\vlib.exe" work >> "%CLOG%" 2>&1
"%QDIR%\vmap.exe" tbf "%WORK%\tbf" >> "%CLOG%" 2>&1
"%QDIR%\vmap.exe" work "%WORK%\work" >> "%CLOG%" 2>&1
if defined TBF_PY_ONLY goto :PYPART
set NCOMPFAIL=0
REM tbf packages: one compile order from src\manifest.txt. Questa always
REM uses the portable HAL body; the NVC VHPIDIRECT body is selected only by
REM the CLI / run.sh for fork NVC.
if not exist "%LIB%\src\manifest.txt" (
  echo missing %LIB%\src\manifest.txt
  exit /b 1
)
set "HAL_BODY=src/tbf_hal_portable_body.vhd"
for /f "usebackq tokens=* eol=#" %%L in ("%LIB%\src\manifest.txt") do (
  set "LINE=%%L"
  if not "!LINE!"=="" (
    if /i "!LINE!"=="@HAL_BODY@" set "LINE=!HAL_BODY!"
    set "LINE=!LINE:/=\!"
    echo === vcom -2008 -work tbf !LINE! ===>> "%CLOG%"
    "%QDIR%\vcom.exe" -2008 -work tbf "%LIB%\!LINE!" >> "%CLOG%" 2>&1
    if errorlevel 1 (set /a NCOMPFAIL+=1 & echo COMPILE FAILED tbf !LINE!>> "%SUMMARY%")
  )
)
for %%F in (lib\common\rtl\wb_pkg.vhd lib\timer\rtl\timer_ctrl.vhd lib\common\rtl\byte_fifo.vhd lib\uart\rtl\uart_tx.vhd lib\uart\rtl\uart_rx.vhd lib\uart\rtl\uart_ctrl.vhd lib\spi\rtl\spi_master.vhd lib\spi\rtl\spi_slave.vhd lib\i2c\rtl\i2c_master.vhd %TBFREL%\examples\dut\fir_sync.vhd %TBFREL%\examples\tb_tbf_core.vhd %TBFREL%\examples\tb_tbf_time.vhd %TBFREL%\examples\tb_tbf_queue.vhd %TBFREL%\examples\tb_tbf_wb.vhd %TBFREL%\examples\tb_tbf_vec.vhd %TBFREL%\examples\tb_tbf_tbv2.vhd %TBFREL%\examples\tb_tbf_timer.vhd %TBFREL%\examples\tb_tbf_fifo.vhd %TBFREL%\examples\tb_tbf_rand.vhd %TBFREL%\examples\tb_tbf_fifo_rand.vhd %TBFREL%\examples\tb_tbf_tasks.vhd %TBFREL%\examples\tb_tbf_wb_tasks.vhd %TBFREL%\examples\tb_tbf_tasks_stress.vhd %TBFREL%\examples\tb_tbf_task_attr.vhd %TBFREL%\examples\tb_tbf_task_scan.vhd %TBFREL%\examples\tb_tbf_trace.vhd %TBFREL%\examples\tb_tbf_finish_rules.vhd %TBFREL%\examples\tb_tbf_axis.vhd %TBFREL%\examples\tb_tbf_axil.vhd %TBFREL%\examples\tb_tbf_apb.vhd %TBFREL%\examples\tb_tbf_avmm.vhd %TBFREL%\examples\tb_tbf_sb.vhd %TBFREL%\examples\tb_tbf_cov.vhd %TBFREL%\examples\tb_tbf_uart.vhd %TBFREL%\examples\tb_tbf_spi.vhd %TBFREL%\examples\tb_tbf_i2c.vhd %TBFREL%\examples\tb_tbf_evt.vhd %TBFREL%\examples\tb_tbf_mon.vhd %TBFREL%\examples\tb_tbf_ep.vhd %TBFREL%\examples\tb_tbf_ep_uart.vhd %TBFREL%\examples\tb_tbf_ep_wb.vhd %TBFREL%\examples\tb_tbf_ep_axis.vhd %TBFREL%\examples\tb_tbf_ep_pin.vhd %TBFREL%\examples\tb_tbf_ep_rmii.vhd %TBFREL%\examples\tb_tbf_hal.vhd %TBFREL%\examples\tb_tbf_hal_bulk.vhd %TBFREL%\examples\tb_tbf_blob.vhd %TBFREL%\examples\tb_tbf_mon_pipe.vhd %TBFREL%\examples\tb_tbf_l2.vhd %TBFREL%\src\tbf_sig_pkg.vhd lib\debug\rtl\dbg_sig_misr.vhd %TBFREL%\examples\tb_tbf_sig.vhd %TBFREL%\examples\tb_tbf_blob_many.vhd %TBFREL%\examples\tb_tbf_rig.vhd %TBFREL%\examples\tb_tbf_lrm_shift.vhd %TBFREL%\examples\tb_tbf_lrm_image.vhd %TBFREL%\examples\tb_tbf_lrm_textio.vhd %TBFREL%\examples\tb_tbf_lrm_trap.vhd %TBFREL%\examples\tb_tbf_seq.vhd %TBFREL%\examples\tb_tbf_axil_slave.vhd %TBFREL%\examples\tb_tbf_axi4_slave.vhd %TBFREL%\examples\tb_tbf_mon_glitch.vhd %TBFREL%\examples\tb_tbf_raw_assert.vhd) do (
  echo === vcom -2008 -work work %%F ===>> "%CLOG%"
  "%QDIR%\vcom.exe" -2008 -work work "%ROOT%\%%F" >> "%CLOG%" 2>&1
  if errorlevel 1 (set /a NCOMPFAIL+=1 & echo COMPILE FAILED work %%F>> "%SUMMARY%")
)
REM ---- optional adapters (OSVVM): TBF_OSVVM_DIR = folder with the OSVVM sources, else the precompiled osvvm of the install ----
set ADAPT=0
if defined TBF_OSVVM_DIR (
  "%QDIR%\vlib.exe" osvvm >> "%CLOG%" 2>&1
  "%QDIR%\vmap.exe" osvvm "%WORK%\osvvm" >> "%CLOG%" 2>&1
  for %%F in (NamePkg OsvvmGlobalPkg TranscriptPkg TextUtilPkg VendorCovApiPkg ResolutionPkg MessageListPkg AlertLogPkg NameStorePkg SortListPkg_int RandomBasePkg RandomProcedurePkg RandomPkg CoveragePkg) do (
    "%QDIR%\vcom.exe" -2008 -work osvvm "%TBF_OSVVM_DIR%\%%F.vhd" >> "%CLOG%" 2>&1
    if errorlevel 1 (set /a NCOMPFAIL+=1 & echo COMPILE FAILED osvvm %%F>> "%SUMMARY%")
  )
  set ADAPT=1
) else (
  if exist "%QDIR%\..\osvvm" set ADAPT=1
)
if "!ADAPT!"=="1" (
  "%QDIR%\vcom.exe" -2008 -work tbf "%LIB%\adapters\tbf_osvvm_pkg.vhd" >> "%CLOG%" 2>&1
  if errorlevel 1 (set /a NCOMPFAIL+=1 & echo COMPILE FAILED tbf tbf_osvvm_pkg>> "%SUMMARY%")
  "%QDIR%\vcom.exe" -2008 -work work "%LIB%\adapters\examples\tb_tbf_osvvm.vhd" >> "%CLOG%" 2>&1
  if errorlevel 1 (set /a NCOMPFAIL+=1 & echo COMPILE FAILED work tb_tbf_osvvm>> "%SUMMARY%")
  echo adapters=osvvm>> "%SUMMARY%"
) else (
  echo adapters=skipped, no OSVVM found, set TBF_OSVVM_DIR>> "%SUMMARY%"
)
echo compile_failures=!NCOMPFAIL!>> "%SUMMARY%"
set DATA=%LIB:\=/%/data/
set EXA=%LIB:\=/%/examples/
call :RUN tb_tbf_core_pass tb_tbf_core pass
call :RUN tb_tbf_time_pass tb_tbf_time pass
call :RUN tb_tbf_queue_pass tb_tbf_queue pass
call :RUN tb_tbf_wb_pass tb_tbf_wb pass
call :RUN tb_tbf_vec_pass tb_tbf_vec pass "-gg_DATA_DIR=%DATA%" "-gg_OUT_FILE=tbf_roundtrip.bin"
call :RUN tb_tbf_tbv2_pass tb_tbf_tbv2 pass "-gg_DATA_DIR=%DATA%"
call :RUN tb_tbf_timer_pass tb_tbf_timer pass
call :RUN tb_tbf_fifo_pass tb_tbf_fifo pass
call :RUN tb_tbf_rand_pass tb_tbf_rand pass
call :RUN tb_tbf_fifo_rand_pass tb_tbf_fifo_rand pass
call :RUN tb_tbf_tasks_pass tb_tbf_tasks pass
call :RUN tb_tbf_wb_tasks_pass tb_tbf_wb_tasks pass
call :RUN tb_tbf_tasks_stress_pass tb_tbf_tasks_stress pass
call :RUN tb_tbf_task_attr_pass tb_tbf_task_attr pass
call :RUN tb_tbf_task_scan_pass tb_tbf_task_scan pass
call :RUN tb_tbf_trace_pass tb_tbf_trace pass
call :RUN tb_tbf_finish_rules_pass tb_tbf_finish_rules pass
call :RUN tb_tbf_finish_rules_case2 tb_tbf_finish_rules pass "-gg_CASE=2"
call :RUN tb_tbf_finish_rules_case4 tb_tbf_finish_rules pass "-gg_CASE=4"
call :RUN tb_tbf_axis_pass tb_tbf_axis pass
call :RUN tb_tbf_axil_pass tb_tbf_axil pass
call :RUN tb_tbf_apb_pass tb_tbf_apb pass
call :RUN tb_tbf_avmm_pass tb_tbf_avmm pass
call :RUN tb_tbf_sb_pass tb_tbf_sb pass
call :RUN tb_tbf_cov_pass tb_tbf_cov pass
call :RUN tb_tbf_uart_pass tb_tbf_uart pass
call :RUN tb_tbf_spi_pass tb_tbf_spi pass
call :RUN tb_tbf_i2c_pass tb_tbf_i2c pass
call :RUN tb_tbf_evt_pass tb_tbf_evt pass
call :RUN tb_tbf_mon_pass tb_tbf_mon pass
call :RUN tb_tbf_ep_pass tb_tbf_ep pass
call :RUN tb_tbf_ep_uart_pass tb_tbf_ep_uart pass
call :RUN tb_tbf_ep_wb_pass tb_tbf_ep_wb pass
call :RUN tb_tbf_ep_axis_pass tb_tbf_ep_axis pass
call :RUN tb_tbf_ep_pin_pass tb_tbf_ep_pin pass
call :RUN tb_tbf_ep_rmii_pass tb_tbf_ep_rmii pass
call :RUN tb_tbf_hal_pass tb_tbf_hal pass
call :RUN tb_tbf_hal_bulk_pass tb_tbf_hal_bulk pass
call :RUN tb_tbf_blob_pass tb_tbf_blob pass
call :RUN tb_tbf_mon_pipe_pass tb_tbf_mon_pipe pass
call :RUN tb_tbf_l2_pass tb_tbf_l2 pass
call :RUN tb_tbf_sig_pass tb_tbf_sig pass
call :RUN tb_tbf_blob_many_pass tb_tbf_blob_many pass
call :RUN tb_tbf_rig_pass tb_tbf_rig pass "-gg_SCRIPT=%EXA%rig_demo.script"
call :RUN tb_tbf_lrm_shift_pass tb_tbf_lrm_shift pass
call :RUN tb_tbf_lrm_image_pass tb_tbf_lrm_image pass
call :RUN tb_tbf_lrm_textio_pass tb_tbf_lrm_textio pass
call :RUN tb_tbf_lrm_trap_pass tb_tbf_lrm_trap pass
REM LRM pack traps: expected verdict is fail AND an empty lrm_after.txt (the run stopped at the illegal op).
call :RUN tb_tbf_lrm_trap_idx_var tb_tbf_lrm_trap trap "-gg_CASE=1"
call :RUN tb_tbf_lrm_trap_idx_sig tb_tbf_lrm_trap trap "-gg_CASE=2"
call :RUN tb_tbf_lrm_trap_nat_neg tb_tbf_lrm_trap trap "-gg_CASE=3"
call :RUN tb_tbf_lrm_trap_len_mismatch tb_tbf_lrm_trap trap "-gg_CASE=4"
call :RUN tb_tbf_lrm_trap_div_zero tb_tbf_lrm_trap trap "-gg_CASE=5"
call :RUN tb_tbf_lrm_trap_succ_last tb_tbf_lrm_trap trap "-gg_CASE=6"
call :RUN tb_tbf_lrm_trap_pred_first tb_tbf_lrm_trap trap "-gg_CASE=7"
call :RUN tb_tbf_lrm_trap_val_range tb_tbf_lrm_trap trap "-gg_CASE=8"
call :RUN tb_tbf_lrm_trap_sub_range tb_tbf_lrm_trap trap "-gg_CASE=9"
call :RUN tb_tbf_lrm_trap_mod_zero tb_tbf_lrm_trap trap "-gg_CASE=10"
call :RUN tb_tbf_lrm_trap_idx_var_vm tb_tbf_lrm_trap trap "-gg_CASE=11"
call :RUN tb_tbf_lrm_trap_idx_sig_vm tb_tbf_lrm_trap trap "-gg_CASE=12"
call :RUN tb_tbf_lrm_trap_nat_neg_vm tb_tbf_lrm_trap trap "-gg_CASE=13"
call :RUN tb_tbf_lrm_trap_len_mismatch_vm tb_tbf_lrm_trap trap "-gg_CASE=14"
call :RUN tb_tbf_lrm_trap_div_zero_vm tb_tbf_lrm_trap trap "-gg_CASE=15"
call :RUN tb_tbf_lrm_trap_succ_last_vm tb_tbf_lrm_trap trap "-gg_CASE=16"
call :RUN tb_tbf_lrm_trap_pred_first_vm tb_tbf_lrm_trap trap "-gg_CASE=17"
call :RUN tb_tbf_lrm_trap_val_range_vm tb_tbf_lrm_trap trap "-gg_CASE=18"
call :RUN tb_tbf_lrm_trap_sub_range_vm tb_tbf_lrm_trap trap "-gg_CASE=19"
call :RUN tb_tbf_lrm_trap_mod_zero_vm tb_tbf_lrm_trap trap "-gg_CASE=20"
call :RUN tb_tbf_core_fail tb_tbf_core fail "-gg_FAIL=1"
call :RUN tb_tbf_core_fail_wide tb_tbf_core fail "-gg_FAIL=3"
call :RUN tb_tbf_raw_assert_fail tb_tbf_raw_assert fail "-gg_FAIL=0"
call :RUN tb_tbf_seq_pass tb_tbf_seq pass
call :RUN tb_tbf_axil_slave_pass tb_tbf_axil_slave pass
call :RUN tb_tbf_axi4_slave_pass tb_tbf_axi4_slave pass
call :RUN tb_tbf_mon_glitch_pass tb_tbf_mon_glitch pass
call :RUN tb_tbf_seq_fail1 tb_tbf_seq fail "-gg_FAIL=1"
call :RUN tb_tbf_seq_fail2 tb_tbf_seq fail "-gg_FAIL=2"
call :RUN tb_tbf_seq_fail3 tb_tbf_seq fail "-gg_FAIL=3"
call :RUN tb_tbf_seq_fail4 tb_tbf_seq fail "-gg_FAIL=4"
call :RUN tb_tbf_seq_fail5 tb_tbf_seq fail "-gg_FAIL=5"
call :RUN tb_tbf_mon_glitch_fail1 tb_tbf_mon_glitch fail "-gg_FAIL=1"
call :RUN tb_tbf_mon_glitch_fail2 tb_tbf_mon_glitch fail "-gg_FAIL=2"
call :RUN tb_tbf_axil_slave_fail tb_tbf_axil_slave fail "-gg_FAIL=1"
call :RUN tb_tbf_axi4_slave_fail tb_tbf_axi4_slave fail "-gg_FAIL=1"
call :RUN tb_tbf_time_fail tb_tbf_time fail "-gg_FAIL=1"
call :RUN tb_tbf_queue_fail tb_tbf_queue fail "-gg_FAIL=1"
call :RUN tb_tbf_wb_fail tb_tbf_wb fail "-gg_FAIL=2"
call :RUN tb_tbf_vec_fail tb_tbf_vec fail "-gg_FAIL=1" "-gg_DATA_DIR=%DATA%" "-gg_OUT_FILE=tbf_roundtrip.bin"
call :RUN tb_tbf_tbv2_fail tb_tbf_tbv2 fail "-gg_FAIL=1" "-gg_DATA_DIR=%DATA%"
call :RUN tb_tbf_timer_fail tb_tbf_timer fail "-gg_FAULT=1"
call :RUN tb_tbf_fifo_fail tb_tbf_fifo fail "-gg_FAULT=1"
call :RUN tb_tbf_rand_fail tb_tbf_rand fail "-gg_FAIL=1"
call :RUN tb_tbf_fifo_rand_fail tb_tbf_fifo_rand fail "-gg_FAULT=1"
call :RUN tb_tbf_tasks_fail tb_tbf_tasks fail "-gg_FAIL=1"
call :RUN tb_tbf_wb_tasks_fail tb_tbf_wb_tasks fail "-gg_FAULT=1"
call :RUN tb_tbf_tasks_stress_fail tb_tbf_tasks_stress fail "-gg_FAIL=1"
call :RUN tb_tbf_task_scan_fail tb_tbf_task_scan fail "-gg_FAIL=1"
call :RUN tb_tbf_task_attr_fail1 tb_tbf_task_attr fail "-gg_FAIL=1"
call :RUN tb_tbf_task_attr_fail2 tb_tbf_task_attr fail "-gg_FAIL=2"
call :RUN tb_tbf_trace_fail tb_tbf_trace fail "-gg_FAIL=1"
call :RUN tb_tbf_finish_rules_case1 tb_tbf_finish_rules fail "-gg_CASE=1"
call :RUN tb_tbf_finish_rules_case3 tb_tbf_finish_rules fail "-gg_CASE=3"
call :RUN tb_tbf_wb_fail3 tb_tbf_wb fail "-gg_FAIL=3"
call :RUN tb_tbf_wb_tasks_fail2x tb_tbf_wb_tasks fail "-gg_FAULT=2"
call :RUN tb_tbf_axis_fail1 tb_tbf_axis fail "-gg_FAIL=1"
call :RUN tb_tbf_axis_fail2 tb_tbf_axis fail "-gg_FAIL=2"
call :RUN tb_tbf_axis_fail3 tb_tbf_axis fail "-gg_FAIL=3"
call :RUN tb_tbf_axil_fail1 tb_tbf_axil fail "-gg_FAIL=1"
call :RUN tb_tbf_axil_fail2 tb_tbf_axil fail "-gg_FAIL=2"
call :RUN tb_tbf_axil_fail3 tb_tbf_axil fail "-gg_FAIL=3"
call :RUN tb_tbf_apb_fail1 tb_tbf_apb fail "-gg_FAIL=1"
call :RUN tb_tbf_avmm_fail1 tb_tbf_avmm fail "-gg_FAIL=1"
call :RUN tb_tbf_sb_fail1 tb_tbf_sb fail "-gg_FAIL=1"
call :RUN tb_tbf_sb_fail2 tb_tbf_sb fail "-gg_FAIL=2"
call :RUN tb_tbf_sb_fail3 tb_tbf_sb fail "-gg_FAIL=3"
call :RUN tb_tbf_cov_fail1 tb_tbf_cov fail "-gg_FAIL=1"
call :RUN tb_tbf_uart_fail1 tb_tbf_uart fail "-gg_FAIL=1"
call :RUN tb_tbf_uart_fail2 tb_tbf_uart fail "-gg_FAIL=2"
call :RUN tb_tbf_spi_fail1 tb_tbf_spi fail "-gg_FAIL=1"
call :RUN tb_tbf_spi_fail2 tb_tbf_spi fail "-gg_FAIL=2"
call :RUN tb_tbf_i2c_fail1 tb_tbf_i2c fail "-gg_FAIL=1"
call :RUN tb_tbf_i2c_fail2 tb_tbf_i2c fail "-gg_FAIL=2"
call :RUN tb_tbf_evt_fail1 tb_tbf_evt fail "-gg_FAIL=1"
call :RUN tb_tbf_evt_fail2 tb_tbf_evt fail "-gg_FAIL=2"
call :RUN tb_tbf_mon_fail1 tb_tbf_mon fail "-gg_FAIL=1"
call :RUN tb_tbf_mon_fail2 tb_tbf_mon fail "-gg_FAIL=2"
call :RUN tb_tbf_mon_fail3 tb_tbf_mon fail "-gg_FAIL=3"
call :RUN tb_tbf_mon_fail4 tb_tbf_mon fail "-gg_FAIL=4"
call :RUN tb_tbf_mon_fail5 tb_tbf_mon fail "-gg_FAIL=5"
call :RUN tb_tbf_mon_fail6 tb_tbf_mon fail "-gg_FAIL=6"
call :RUN tb_tbf_mon_fail7 tb_tbf_mon fail "-gg_FAIL=7"
call :RUN tb_tbf_mon_fail8 tb_tbf_mon fail "-gg_FAIL=8"
call :RUN tb_tbf_mon_fail9 tb_tbf_mon fail "-gg_FAIL=9"
call :RUN tb_tbf_mon_fail10 tb_tbf_mon fail "-gg_FAIL=10"
call :RUN tb_tbf_mon_fail11 tb_tbf_mon fail "-gg_FAIL=11"
call :RUN tb_tbf_mon_fail12 tb_tbf_mon fail "-gg_FAIL=12"
call :RUN tb_tbf_mon_fail13 tb_tbf_mon fail "-gg_FAIL=13"
call :RUN tb_tbf_mon_fail14 tb_tbf_mon fail "-gg_FAIL=14"
call :RUN tb_tbf_mon_fail15 tb_tbf_mon fail "-gg_FAIL=15"
call :RUN tb_tbf_mon_fail16 tb_tbf_mon fail "-gg_FAIL=16"
call :RUN tb_tbf_mon_fail17 tb_tbf_mon fail "-gg_FAIL=17"
call :RUN tb_tbf_mon_fail18 tb_tbf_mon fail "-gg_FAIL=18"
call :RUN tb_tbf_mon_fail19 tb_tbf_mon fail "-gg_FAIL=19"
call :RUN tb_tbf_mon_fail20 tb_tbf_mon fail "-gg_FAIL=20"
call :RUN tb_tbf_mon_fail21 tb_tbf_mon fail "-gg_FAIL=21"
call :RUN tb_tbf_mon_fail22 tb_tbf_mon fail "-gg_FAIL=22"
call :RUN tb_tbf_mon_fail23 tb_tbf_mon fail "-gg_FAIL=23"
call :RUN tb_tbf_mon_pipe_fail1 tb_tbf_mon_pipe fail "-gg_FAIL=1"
call :RUN tb_tbf_mon_pipe_fail2 tb_tbf_mon_pipe fail "-gg_FAIL=2"
call :RUN tb_tbf_l2_fail1 tb_tbf_l2 fail "-gg_FAIL=1"
call :RUN tb_tbf_sig_fail1 tb_tbf_sig fail "-gg_FAIL=1"
call :RUN tb_tbf_ep_fail1 tb_tbf_ep fail "-gg_FAIL=1"
call :RUN tb_tbf_ep_fail2 tb_tbf_ep fail "-gg_FAIL=2"
call :RUN tb_tbf_ep_uart_fail1 tb_tbf_ep_uart fail "-gg_FAIL=1"
call :RUN tb_tbf_ep_uart_fail2 tb_tbf_ep_uart fail "-gg_FAIL=2"
call :RUN tb_tbf_ep_uart_fail3 tb_tbf_ep_uart fail "-gg_FAIL=3"
call :RUN tb_tbf_ep_wb_fail1 tb_tbf_ep_wb fail "-gg_FAIL=1"
call :RUN tb_tbf_ep_wb_fail2 tb_tbf_ep_wb fail "-gg_FAIL=2"
call :RUN tb_tbf_ep_axis_fail1 tb_tbf_ep_axis fail "-gg_FAIL=1"
call :RUN tb_tbf_ep_axis_fail2 tb_tbf_ep_axis fail "-gg_FAIL=2"
call :RUN tb_tbf_ep_pin_fail1 tb_tbf_ep_pin fail "-gg_FAIL=1"
call :RUN tb_tbf_ep_pin_fail2 tb_tbf_ep_pin fail "-gg_FAIL=2"
call :RUN tb_tbf_ep_pin_fail3 tb_tbf_ep_pin fail "-gg_FAIL=3"
call :RUN tb_tbf_ep_rmii_fail1 tb_tbf_ep_rmii fail "-gg_FAIL=1"
call :RUN tb_tbf_ep_rmii_fail2 tb_tbf_ep_rmii fail "-gg_FAIL=2"
call :RUN tb_tbf_ep_rmii_fail3 tb_tbf_ep_rmii fail "-gg_FAIL=3"
call :RUN tb_tbf_hal_fail tb_tbf_hal fail "-gg_FAIL=1"
call :RUN tb_tbf_hal_bulk_fail tb_tbf_hal_bulk fail "-gg_FAIL=1"
call :RUN tb_tbf_blob_fail1 tb_tbf_blob fail "-gg_FAIL=1"
call :RUN tb_tbf_blob_fail2 tb_tbf_blob fail "-gg_FAIL=2"
call :RUN tb_tbf_rig_guard_fail tb_tbf_rig fail "-gg_SCRIPT=%EXA%rig_guard_fail.script"
call :RUN tb_tbf_rig_leak_fail tb_tbf_rig fail "-gg_SCRIPT=%EXA%rig_leak.script" "-gg_LEAK=1"
if "!ADAPT!"=="1" (
  call :RUN tb_tbf_osvvm_pass tb_tbf_osvvm pass
  call :RUN tb_tbf_osvvm_fail tb_tbf_osvvm fail "-gg_FAIL=1"
)

REM ---- Python co-sim, Questa, file mode ----
:PYPART
set PYDIR=%RES%\python
mkdir "%PYDIR%"
set PY=
python -c "import sys" >nul 2>&1 && set PY=python
if not defined PY (py -3 -c "import sys" >nul 2>&1 && set PY=py -3)
if not defined PY (
  echo python=none>> "%SUMMARY%"
  goto :DONE
)
%PY% -c "import sys;print(sys.version)" > "%PYDIR%\python_version.txt" 2>&1
set HAVENP=0
%PY% -c "import numpy;print(numpy.__version__)" > "%PYDIR%\numpy_version.txt" 2>&1 && set HAVENP=1
set HAVEPT=0
%PY% -c "import pytest;print(pytest.__version__)" > "%PYDIR%\pytest_version.txt" 2>&1 && set HAVEPT=1
echo python=%PY% numpy=!HAVENP! pytest=!HAVEPT!>> "%SUMMARY%"
set PYTHONPATH=%LIB%\py
set QUESTA_DIR=%QDIR%
set PYTHONDONTWRITEBYTECODE=1
cd /d "%ROOT%"
REM CLI runs (no pytest needed). exit codes: 0 pass, 1 fail, 2 watchdog.
mkdir "%PYDIR%\cli_basic" 2>nul
mkdir "%PYDIR%\cli_bench" 2>nul
mkdir "%PYDIR%\cli_err" 2>nul
mkdir "%PYDIR%\cli_fir" 2>nul
mkdir "%PYDIR%\cli_firfail" 2>nul
%PY% -m tbf_cosim run --sim questa --mode file --stdlib --timeout 180 --workdir "%PYDIR%\cli_basic" --top tb_tbf_py_basic --src "%LIB%\examples\tb_tbf_py_basic.vhd" > "%PYDIR%\cli_basic\out.txt" 2>&1
echo cli_basic,!ERRORLEVEL!>> "%PYDIR%\cli_exit.csv"
%PY% -m tbf_cosim run --sim questa --mode file --stdlib --timeout 180 --workdir "%PYDIR%\cli_bench" --top tb_tbf_py_bench -g g_N=200 --src "%LIB%\examples\tb_tbf_py_bench.vhd" > "%PYDIR%\cli_bench\out.txt" 2>&1
echo cli_bench,!ERRORLEVEL!>> "%PYDIR%\cli_exit.csv"
%PY% -m tbf_cosim run --sim questa --mode file --stdlib --timeout 180 --workdir "%PYDIR%\cli_err" --top tb_tbf_py_err -g g_CASE=1 --src "%LIB%\examples\tb_tbf_py_err.vhd" > "%PYDIR%\cli_err\out.txt" 2>&1
echo cli_err_expect1,!ERRORLEVEL!>> "%PYDIR%\cli_exit.csv"
if "!HAVENP!"=="1" (
  %PY% -m tbf_cosim run --sim questa --mode file --stdlib --timeout 180 --workdir "%PYDIR%\cli_fir" --top tb_tbf_py_fir --src "%LIB%\examples\dut\fir_sync.vhd" --src "%LIB%\examples\tb_tbf_py_fir.vhd" > "%PYDIR%\cli_fir\out.txt" 2>&1
  echo cli_fir,!ERRORLEVEL!>> "%PYDIR%\cli_exit.csv"
  %PY% -m tbf_cosim run --sim questa --mode file --stdlib --timeout 180 --workdir "%PYDIR%\cli_firfail" --top tb_tbf_py_fir -g g_FAIL=1 --src "%LIB%\examples\dut\fir_sync.vhd" --src "%LIB%\examples\tb_tbf_py_fir.vhd" > "%PYDIR%\cli_firfail\out.txt" 2>&1
  echo cli_firfail_expect1,!ERRORLEVEL!>> "%PYDIR%\cli_exit.csv"
) else (
  echo numpy missing: NumPy FIR example skipped>> "%SUMMARY%"
)
if "!HAVEPT!"=="1" (
  set KSEL=
  if "!HAVENP!"=="0" set KSEL=-k "not fir"
  %PY% -m pytest -q -p no:cacheprovider %TBFREL%/pytests --tbf-sims=questa --tbf-cosim-mode=file -rs !KSEL! > "%PYDIR%\pytest.txt" 2>&1
  echo pytest,!ERRORLEVEL!>> "%PYDIR%\cli_exit.csv"
)

:DONE
echo ===== done =====>> "%SUMMARY%"
if exist "%BASE%\results.zip" move /y "%BASE%\results.zip" "%BASE%\results.zip.aside" >nul
if exist "%SystemRoot%\System32\tar.exe" ("%SystemRoot%\System32\tar.exe" -a -c -f "%BASE%\results.zip" -C "%BASE%" results) else (tar -a -c -f "%BASE%\results.zip" -C "%BASE%" results)
REM Judge every case against its tbf_summary.json (vsim exits 0 on a failed check).
set JUDGE_RC=3
if defined PY (
  %PY% "%LIB%\scripts\judge_questa.py" "%RES%" > "%RES%\judge.txt" 2>&1
  set JUDGE_RC=!ERRORLEVEL!
  type "%RES%\judge.txt"
) else (
  echo JUDGE_SKIPPED no python, cannot judge>> "%SUMMARY%"
)
echo judge_rc=!JUDGE_RC!>> "%SUMMARY%"
echo DONE judge_rc=!JUDGE_RC! (0 = every verdict as intended)
exit /b !JUDGE_RC!

:RUN
set CASE=%~1
set TB=%~2
set KIND=%~3
set GENS=
if not "%~4"=="" set GENS=!GENS! "%~4"
if not "%~5"=="" set GENS=!GENS! "%~5"
if not "%~6"=="" set GENS=!GENS! "%~6"
set CASEDIR=%RES%\%CASE%
mkdir "%CASEDIR%"
cd /d "%WORK%"
set LICTRY=0
:RUN_TRY
if exist tbf_summary.json del /q tbf_summary.json
"%QDIR%\vsim.exe" -c -t 1ps -onfinish exit -l "%CASEDIR%\transcript.log" !GENS! work.%TB% -do "run -all; quit -f" > "%CASEDIR%\stdout.txt" 2>&1
set EC=!ERRORLEVEL!
REM A node-locked license allows one Questa session per machine: wait and retry
REM (up to 180 x 10 s) instead of recording a busy license as a verdict.
findstr /C:"License checkout has been disallowed" "%CASEDIR%\transcript.log" "%CASEDIR%\stdout.txt" >nul 2>&1
if not errorlevel 1 if !LICTRY! LSS 180 (
  set /a LICTRY+=1
  ping -n 11 127.0.0.1 >nul
  goto :RUN_TRY
)
if exist tbf_summary.json copy /y tbf_summary.json "%CASEDIR%\tbf_summary.json" >nul
findstr /C:"RANDSIG " "%CASEDIR%\transcript.log" > "%CASEDIR%\randsig.txt" 2>nul
findstr /C:"TASKSIG " "%CASEDIR%\transcript.log" > "%CASEDIR%\tasksig.txt" 2>nul
findstr /C:"LRM AFTER " "%CASEDIR%\transcript.log" > "%CASEDIR%\lrm_after.txt" 2>nul
echo %CASE%,%TB%,%KIND%,!EC!>> "%MATRIX%"
goto :eof
