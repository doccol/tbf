"""GHDL legacy diagnostics with Windows drive-letter paths (found on Windows, 2026-12-04).

Before the fix the location regex could not get past ``C:``, so the benign
"End of simulation" banner was missed and the GHDL trailer counted as a
runtime failure: FAIL on GHDL while NVC and Questa said PASS.
"""
from __future__ import annotations

from tbf.legacy import parse_legacy_transcript

_EOS = (
    "C:\\Users\\example\\scratch\\rtl\\tb_rv_lg_eos.vhd:12:5:@10ns:(assertion failure): End of simulation\n"
    "ghdl:error: assertion failed\n"
    "  instance: /tb_rv_lg_eos/P0\n"
    "ghdl:error: simulation failed\n"
)

_ERR = (
    "C:\\Users\\example\\scratch\\rtl\\tb_rv_lg_err.vhd:11:5:@10ns:(assertion error): legacy mismatch\n"
    "D:/work/tb_rv_lg_err.vhd:13:5:@20ns:(assertion warning): heads up\n"
    "simulation finished @10ns with status 0\n"
)


def test_windows_eos_banner_is_a_clean_stop():
    rc, summary = parse_legacy_transcript(_EOS, 1, "tb_rv_lg_eos")
    assert rc == 0
    assert summary["totals"]["failures"] == 0
    assert any(e["msg"].startswith("STOP End of simulation") for e in summary["recent_events"])


def test_windows_error_keeps_file_line_time_and_warning():
    rc, summary = parse_legacy_transcript(_ERR, 0, "tb_rv_lg_err")
    assert rc == 1
    fail = summary["failures"][0]
    assert fail["what"] == "tb_rv_lg_err.vhd:11"
    assert fail["t_ns"] == 10
    assert fail["actual"] == "legacy mismatch"
    assert summary["warnings"] == 1


def test_posix_path_still_parses():
    out = "/tmp/q/tb.vhd:42:5:@120ns:(assertion error): bad\n"
    rc, summary = parse_legacy_transcript(out, 0, "tb")
    assert rc == 1 and summary["failures"][0]["what"] == "tb.vhd:42"
