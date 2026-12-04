"""Foreign VHDL assert/report at severity error must fail a tbf bench."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tbf.foreign_assert import apply_foreign_asserts, find_foreign_asserts
from tbf_cosim.sims import available_sims

from _tbf_cli_util import REPO, run_summary, run_tbf

_GHDL_RAW = (
    "--- TEST tb_tbf_raw_assert.checks_pass (test_seed=1)\n"
    "[PASS] checks_pass (1 checks)\n"
    "C:\\Users\\example\\tbf\\examples\\tb_tbf_raw_assert.vhd:32:5:@0ms:"
    "(assertion error): raw assert from DUT side\n"
    "TBF SUMMARY suite=tb_tbf_raw_assert seed=1 tests=1 checks=1 failures=0 RESULT=PASS\n"
)

_NVC_RAW = (
    "--- TEST tb_tbf_raw_assert.checks_pass (test_seed=1)\n"
    "[PASS] checks_pass (1 checks)\n"
    "** Error: 0ms+0: raw assert from DUT side\n"
    "   Process :tb_tbf_raw_assert:p_main at /tmp/tb_tbf_raw_assert.vhd:32\n"
    "TBF SUMMARY suite=tb_tbf_raw_assert seed=1 tests=1 checks=1 failures=0 RESULT=PASS\n"
)

_QUESTA_RAW = (
    "# --- TEST tb_tbf_raw_assert.checks_pass (test_seed=1)\n"
    "# [PASS] checks_pass (1 checks)\n"
    "# ** Error: raw assert from DUT side\n"
    "#    Time: 0 ns  Iteration: 0  Instance: /tb_tbf_raw_assert "
    "File: C:/Users/example/tbf/examples/tb_tbf_raw_assert.vhd Line: 32\n"
    "# TBF SUMMARY suite=tb_tbf_raw_assert seed=1 tests=1 checks=1 failures=0 RESULT=PASS\n"
    "# Errors: 1, Warnings: 0\n"
)

_TBF_FAIL_NVC = (
    "** Error: 10ns+0: TBF FAIL tb_demo.t @ 10 ns  seed=1 test_seed=1  sum: expected 43, got 42\n"
    "TBF SUMMARY suite=tb_demo seed=1 tests=1 checks=1 failures=1 RESULT=FAIL\n"
)

_GHDL_TBF_FAIL = (
    "/tmp/tbf/src/tbf_ctrl_pkg.vhd:629:7:@10ns:(report error): "
    "TBF FAIL tb_demo.t @ 10 ns  seed=1 test_seed=1  sum: expected 43, got 42\n"
)

_GHDL_EOS = (
    "C:\\Users\\example\\scratch\\rtl\\tb_rv_lg_eos.vhd:12:5:@10ns:"
    "(assertion failure): End of simulation\n"
    "ghdl:error: assertion failed\n"
)


def test_parser_accepts_ghdl_nvc_and_questa_raw_asserts():
    ghdl = find_foreign_asserts(_GHDL_RAW)
    assert ghdl and ghdl[0]["actual"] == "raw assert from DUT side"
    assert ghdl[0]["what"] == "tb_tbf_raw_assert.vhd:32"
    nvc = find_foreign_asserts(_NVC_RAW)
    assert nvc and nvc[0]["actual"] == "raw assert from DUT side"
    assert nvc[0]["what"] == "tb_tbf_raw_assert.vhd:32"
    questa = find_foreign_asserts(_QUESTA_RAW)
    assert questa and questa[0]["actual"] == "raw assert from DUT side"


def test_parser_ignores_tbf_fail_and_benign_eos_is_still_an_event():
    assert find_foreign_asserts(_TBF_FAIL_NVC) == []
    assert find_foreign_asserts(_GHDL_TBF_FAIL) == []
    # The banner is a real severity-failure assert; legacy.py decides whether
    # it is a clean stop. The foreign-assert overlay is not applied to --legacy.
    eos = find_foreign_asserts(_GHDL_EOS)
    assert eos and "End of simulation" in eos[0]["actual"]


def test_apply_rewrites_a_pass_summary(tmp_path: Path):
    work = tmp_path / "run"
    work.mkdir()
    (work / "tbf_summary.json").write_text(
        json.dumps(
            {
                "suite": "tb_tbf_raw_assert",
                "schema_version": 2,
                "tests": [
                    {
                        "name": "checks_pass",
                        "status": "PASS",
                        "checks": 1,
                        "failures": 0,
                        "t_start_ns": 0,
                        "t_end_ns": 0,
                    }
                ],
                "failures": [],
                "totals": {"tests": 1, "checks": 1, "failures": 0, "passed_tests": 1},
                "first_fail_ns": -1,
            }
        ),
        encoding="utf-8",
    )
    rc, out = apply_foreign_asserts(work, _NVC_RAW, 0)
    assert rc == 1
    assert "foreign_assert" in out
    data = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["totals"]["failures"] == 1
    assert data["failures"][0]["what"].startswith("foreign_assert")
    assert data["tests"][0]["status"] == "FAIL"


def test_apply_skips_legacy_and_allow_assert(tmp_path: Path):
    work = tmp_path / "run"
    work.mkdir()
    rc, _ = apply_foreign_asserts(work, _NVC_RAW, 0, legacy=True)
    assert rc == 0
    rc, _ = apply_foreign_asserts(work, _NVC_RAW, 0, allow_assert=True)
    assert rc == 0


def _sims() -> list[str]:
    names = [s for s in ("nvc", "ghdl", "fork", "questa") if s in available_sims()]
    return names


@pytest.mark.parametrize("sim", _sims() or ["nvc"])
def test_raw_assert_fails_by_default(sim: str, tmp_path: Path) -> None:
    if sim not in available_sims():
        pytest.skip(f"{sim} not available")
    data = run_summary(sim, "tb_tbf_raw_assert", tmp_path / sim)
    assert data["_returncode"] == 1
    assert data["totals"]["failures"] >= 1
    assert any("foreign_assert" in (f.get("what") or "") or "raw assert" in (f.get("actual") or "") for f in data["failures"])
    assert "foreign_assert" in data["_output"] or "raw assert from DUT side" in data["_output"]


@pytest.mark.parametrize("sim", _sims() or ["nvc"])
def test_raw_assert_passes_with_allow_assert(sim: str, tmp_path: Path) -> None:
    if sim not in available_sims():
        pytest.skip(f"{sim} not available")
    data = run_summary(sim, "tb_tbf_raw_assert", tmp_path / f"{sim}-allow", extra=["--allow-assert"])
    assert data["_returncode"] == 0
    assert data["totals"]["failures"] == 0
    assert data["totals"]["passed_tests"] >= 1


def test_allow_assert_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sims = [s for s in ("nvc", "ghdl") if s in available_sims()]
    if not sims:
        pytest.skip("nvc/ghdl not available")
    sim = sims[0]
    monkeypatch.setenv("TBF_ALLOW_ASSERT", "1")
    proc = run_tbf(["run", "tb_tbf_raw_assert", "--sim", sim, "--workdir", str(tmp_path / "env")])
    assert proc.returncode == 0, proc.stdout + proc.stderr
