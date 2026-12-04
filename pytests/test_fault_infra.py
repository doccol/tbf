"""Simulator infrastructure errors must never become KILL or SURVIVE."""

from __future__ import annotations

import json
from pathlib import Path

from tbf import campaign
from tbf.fault import _verdict, infra_reason

LICENSE = (
    "# ** Error: License checkout has been disallowed because\n"
    "# license and an instance of QuestaSim is already running with a\n"
    "# nodelocked license on this machine.\n"
    "# Error loading design\n"
)
RANGE = (
    "# ** Warning: timer_ctrl.vhd(139): (vopt-1152) Index value 2 is out of index "
    "range 1 downto 0 of ieee.std_logic_1164.STD_LOGIC_VECTOR.\n"
)


def _workdir(tmp_path: Path, transcript: str, status: str = "FAIL") -> Path:
    wd = tmp_path / "questa"
    (wd / "run").mkdir(parents=True)
    (wd / "run" / "transcript.log").write_text(transcript, encoding="utf-8")
    (wd / "tbf_summary.json").write_text(json.dumps({"status": status}), encoding="utf-8")
    return wd


def test_license_refusal_in_transcript_is_invalid_not_kill(tmp_path):
    wd = _workdir(tmp_path, LICENSE)
    assert infra_reason("tbf: FAIL\n", wd) == "license"
    assert _verdict(1, "tbf: FAIL\n", wd) == "INVALID"


def test_license_refusal_in_output_is_invalid(tmp_path):
    wd = _workdir(tmp_path, "")
    assert _verdict(1, "tbf: FAIL\n" + LICENSE, wd) == "INVALID"


def test_static_index_out_of_range_warning_is_invalid(tmp_path):
    # GHDL and NVC reject a static out-of-range index at analysis; Questa only
    # warns (vopt-1152) and runs, so the verdict must be INVALID everywhere.
    wd = _workdir(tmp_path, RANGE, status="PASS")
    assert infra_reason("tbf: PASS\n", wd) == "static-range"
    assert _verdict(0, "tbf: PASS\n", wd) == "INVALID"


def test_clean_fail_is_still_kill(tmp_path):
    wd = _workdir(tmp_path, "# ** Error: check failed\n# Errors: 1, Warnings: 0\n")
    assert infra_reason("tbf: FAIL\n", wd) is None
    assert _verdict(1, "tbf: FAIL\n", wd) == "KILL"


def test_run_one_retries_a_license_refusal(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign, "_LICENSE_BACKOFF_S", (0.0, 0.0, 0.0))
    calls = []

    def runner(cmd, env, timeout):
        wd = Path(cmd[cmd.index("--workdir") + 1])
        calls.append(wd)
        (wd / "tbf_summary.json").write_text("{}", encoding="utf-8")
        if len(calls) < 3:
            return 1, "tbf: FAIL\n" + LICENSE
        return 0, "tbf: PASS\n"

    verdict, _ = campaign.run_one("tb_x", "questa", tmp_path / "w", [], runner=runner)
    assert verdict == "SURVIVE"
    assert len(calls) == 3


def test_run_one_gives_up_as_invalid_after_retries(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign, "_LICENSE_BACKOFF_S", (0.0, 0.0))

    def runner(cmd, env, timeout):
        wd = Path(cmd[cmd.index("--workdir") + 1])
        (wd / "tbf_summary.json").write_text("{}", encoding="utf-8")
        return 1, "tbf: FAIL\n" + LICENSE

    verdict, _ = campaign.run_one("tb_x", "questa", tmp_path / "w", [], runner=runner)
    assert verdict == "INVALID"


def test_retry_sets_the_refused_transcript_aside(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign, "_LICENSE_BACKOFF_S", (0.0,))
    calls = []

    def runner(cmd, env, timeout):
        wd = Path(cmd[cmd.index("--workdir") + 1])
        (wd / "run").mkdir(exist_ok=True)
        (wd / "tbf_summary.json").write_text("{}", encoding="utf-8")
        calls.append(1)
        if len(calls) == 1:
            (wd / "run" / "transcript.log").write_text(LICENSE, encoding="utf-8")
            return 1, "tbf: FAIL\n"
        # the retry writes no transcript of its own; the stale one must not count
        return 0, "tbf: PASS\n"

    verdict, _ = campaign.run_one("tb_x", "questa", tmp_path / "w", [], runner=runner)
    assert verdict == "SURVIVE"
    assert list((tmp_path / "w" / "run").glob("transcript.log.aside-*"))
