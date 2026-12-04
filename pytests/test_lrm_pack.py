"""Oracle, generated-bench, and simulator checks for the LRM conformance pack."""

from __future__ import annotations

import copy

import pytest

from tbf.lrm_pack import (
    FORKLINE_SKIP,
    IMAGE_CASES,
    SHIFT_CASES,
    TEXTIO_CASES,
    TRAP_CASES,
    TRAP_OK_CASES,
    examples_dir,
    hstring,
    judge,
    justify,
    ostring,
    parse_cases,
    render_benches,
    run_pack,
    shift,
)
from tbf_cosim.sims import get_sim
from _tbf_cli_util import have

_REFS = {"C1", "C2", "N1", "N2", "N3", "NEW"}
_TABLE = list(SHIFT_CASES) + list(IMAGE_CASES) + list(TEXTIO_CASES) + list(TRAP_OK_CASES)


def test_oracle_hand_literals():
    assert shift("sll", "bv", "00001111", 4) == "11110000"
    assert shift("sla", "bv", "10110011", 3) == "10011111"
    assert shift("sra", "bv", "10110011", 3) == "11110110"
    assert shift("sra", "sgn", "00001111", 2) == "00000011"
    assert shift("sra", "sgn", "10110011", 2) == "11101100"
    assert shift("srl", "sgn", "10110011", 2) == "00101100"
    assert shift("sla", "sgn", "10110011", -2) == "11101100"
    assert shift("sra", "uns", "10110011", 2) == "00101100"
    assert shift("rol", "bv", "10110011", 9) == "01100111"
    assert shift("rol", "bv", "10110011", 1) == "01100111"
    assert shift("sll", "bv", "10110011", -2) == "00101100"
    assert shift("srl", "bv", "10110011", 2) == "00101100"
    assert hstring("10110") == "16"
    assert hstring("01X1") == "X"
    assert hstring("ZZZZ0001") == "Z1"
    assert ostring("1111") == "17"
    assert justify("42", "right", 5) == "   42"


def test_generated_benches_up_to_date():
    fresh = render_benches()
    for name, text in fresh.items():
        path = examples_dir() / f"{name}.vhd"
        assert path.is_file(), path
        assert path.read_text(encoding="utf-8") == text
        for lineno, line in enumerate(text.splitlines(), 1):
            assert len(line) <= 160, f"{name}:{lineno} is {len(line)} chars"


def test_case_counts_and_refs():
    assert len(SHIFT_CASES) == 86
    assert len(IMAGE_CASES) == 26
    assert len(TEXTIO_CASES) == 26
    assert len(TRAP_CASES) == 20  # 10 textio-path traps + 10 VM-path twins
    assert len(TRAP_OK_CASES) == 10
    ids = [case.id for case in _TABLE] + [case.id for case in TRAP_CASES]
    assert len(ids) == len(set(ids))
    for case in _TABLE + list(TRAP_CASES):
        assert case.ref in _REFS
    assert {case.ref for case in SHIFT_CASES} == {"C1"}
    image_refs = {case.id: case.ref for case in IMAGE_CASES}
    assert {ref for cid, ref in image_refs.items() if cid not in ("att_leftof", "att_rightof", "att_high", "att_low")} == {"N3"}
    assert image_refs["att_high"] == "NEW"
    assert {case.ref for case in TRAP_CASES} == {"C2"}
    ok_refs = {case.id: case.ref for case in TRAP_OK_CASES}
    assert ok_refs["trap_ok_succ_last"] == "N3"  # fails on an enum 'image bug, not a trap
    assert ok_refs["trap_ok_nat_neg"] == "C2"
    assert [c.id for c in TRAP_CASES[10:]] == [c.id + "_vm" for c in TRAP_CASES[:10]]
    textio_refs = {case.id: case.ref for case in TEXTIO_CASES}
    assert textio_refs["hw_8"] == "N1"
    assert textio_refs["ths"] == "N1"
    assert textio_refs["wr_int_r5"] == "N2"
    assert textio_refs["wr_time_ns"] == "NEW"


def _green_sim() -> dict:
    cases = {
        case.id: {
            "family": case.family,
            "ref": case.ref,
            "got": case.expected,
            "exp": case.expected,
            "status": "pass",
            "note": "",
        }
        for case in _TABLE
    }
    traps = {case.id: {"status": "trapped", "rc": 1} for case in TRAP_CASES}
    return {"available": True, "binary": "fake", "cases": cases, "traps": traps}


def test_parse_and_judge_offline():
    text = "\n".join([
        "TBF EVT t_ns=1 src=lrm kind=sh_bv_sll_p3 val=11110000",
        "# TBF EVT t_ns=2 src=lrm kind=wr_int_r5 val=~~~42",
        "noise that is not an event",
    ])
    parsed = parse_cases(text)
    assert parsed["sh_bv_sll_p3"] == "11110000"
    assert parsed["wr_int_r5"] == "   42"

    ref = _green_sim()
    cand = copy.deepcopy(ref)
    cid = SHIFT_CASES[0].id
    cand["cases"][cid] = {**cand["cases"][cid], "status": "fail", "got": "00000000"}
    ok, lines = judge({"ghdl": ref, "forkline": cand})
    assert ok
    assert any(line == f"candidate forkline RED C1 {cid} got=00000000 exp={SHIFT_CASES[0].expected}" for line in lines)
    assert any(line == f"first divergence: {cid}" for line in lines)

    bad = copy.deepcopy(ref)
    bad["cases"][cid] = {**bad["cases"][cid], "status": "fail", "got": "00000000"}
    ok_bad, bad_lines = judge({"ghdl": bad})
    assert not ok_bad
    assert any(cid in line and line.startswith("reference ") for line in bad_lines)


@pytest.mark.parametrize("sim", ["ghdl", "nvc", "fork", "questa"])
def test_pack_green_on_sim(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} is not available")
    result = run_pack([sim], tmp_path)
    ok, lines = judge(result)
    assert ok, "\n".join(lines)
    info = result[sim]
    assert info["available"] is True
    assert all(rec["status"] == "pass" for rec in info["cases"].values())
    assert len(info["cases"]) == len(_TABLE)
    assert len(info["traps"]) == len(TRAP_CASES)
    assert all(rec["status"] == "trapped" for rec in info["traps"].values())


def test_forkline_candidate(tmp_path):
    try:
        sim = get_sim("forkline")
    except KeyError:
        sim = None
    if sim is None or not sim.available():
        pytest.skip(FORKLINE_SKIP)
    result = run_pack(["forkline"], tmp_path)
    info = result["forkline"]
    assert info["available"] is True
    for case in _TABLE:
        assert case.id in info["cases"]
        assert info["cases"][case.id]["status"] in {"pass", "fail", "abort", "norun"}


def test_signed_sla_is_logical_not_bit_vector_sla():
    """numeric_std sla on signed is shift_left (fill '0'); only bit_vector sla
    replicates the rightmost bit. forkline 9ef0288 mixes the two up."""
    assert shift("sla", "sgn", "10110011", 3) == "10011000"
    assert shift("sla", "bv", "10110011", 3) == "10011111"
    assert shift("sra", "sgn", "10110011", -2) == "11001100"


def test_trap_markers_and_diagnostics():
    """Regression: forkline's summary counter "errors=0" is not a diagnostic,
    and report-based (VM-path) markers sit after a simulator prefix."""
    from tbf.lrm_pack import _DIAG_RE, _has_marker

    assert not _DIAG_RE.search("forkline sim `tb`: FAIL at 1 ns (checks=0, errors=0, cow=0 B)")
    assert _DIAG_RE.search("** Error: division or modulo by zero (@ 1 ns)")
    assert _DIAG_RE.search("ghdl:error: simulation failed")
    assert _DIAG_RE.search("# ** Fatal: (vsim-3421) Value -1 for n is out of range 0 to 2147483647.")
    assert _has_marker("** Note: LRM AFTER nat_neg_vm -1 (@ 1 ns)", "LRM AFTER nat_neg_vm")
    assert _has_marker("tv.vhd:15:7:@1ns:(report note): LRM BEFORE div_zero_vm", "LRM BEFORE div_zero_vm")
    assert _has_marker("# ** Note: LRM AFTER succ_last_vm b", "LRM AFTER succ_last_vm")
    assert not _has_marker("LRM AFTER nat_neg_vm2 1", "LRM AFTER nat_neg_vm")
    assert _has_marker("LRM AFTER nat_neg 5", "LRM AFTER nat_neg")


def test_run_all_and_questa_bat_list_every_trap():
    """run_all.sh and Run-TbfQuesta.bat run the pack benches and every trap case."""
    import re
    from pathlib import Path

    lib = Path(__file__).resolve().parents[1]
    run_all = (lib / "run_all.sh").read_text(encoding="utf-8")
    bat = (lib / "questa" / "Run-TbfQuesta.bat").read_text(encoding="utf-8")
    base = re.search(r"^LRM_TRAPS=\(([^)]*)\)", run_all, re.MULTILINE).group(1).split()
    assert "LRM_TRAPS+=(\"${LRM_TRAPS[@]/%/_vm}\")" in run_all
    assert base + [n + "_vm" for n in base] == [case.id for case in TRAP_CASES]
    for tb in ("tb_tbf_lrm_shift", "tb_tbf_lrm_image", "tb_tbf_lrm_textio", "tb_tbf_lrm_trap"):
        assert re.search(rf"^PASS=\(.*\b{tb}\b", run_all, re.MULTILINE)
        assert f"call :RUN {tb}_pass {tb} pass" in bat
    for number, case in enumerate(TRAP_CASES, 1):
        assert f'call :RUN tb_tbf_lrm_trap_{case.id} tb_tbf_lrm_trap trap "-gg_CASE={number}"' in bat
    assert 'findstr /C:"LRM AFTER "' in bat


class _BusyThenOkSim:
    """Fake adapter: the first run prints Questa's license-busy text, the next succeeds."""

    def __init__(self, marker):
        self.marker = marker

    def env(self, wd):
        import os

        return dict(os.environ)

    def compile(self, wd, deps, srcs, tb, generics):
        return []

    def run_cmd(self, wd, tb, generics):
        import sys

        code = (
            "import pathlib,sys;p=pathlib.Path(sys.argv[1]);"
            "busy=not p.exists();p.write_text('x');"
            "print('# ** Error: License checkout has been disallowed because' if busy else 'LRM CASE ok PASS');"
            "sys.exit(12 if busy else 0)"
        )
        return [sys.executable, "-c", code, str(self.marker)]


def test_license_busy_is_retried_not_judged(tmp_path, monkeypatch):
    """Regression: a busy node-locked Questa license made cases 'abort'/'error' (Windows, 2026-12-01)."""
    import tbf.lrm_pack as lp

    assert lp.license_busy("# ** Error: License checkout has been disallowed because\n# only one session")
    assert not lp.license_busy("LRM CASE x PASS\nerrors=0")
    monkeypatch.setattr(lp.time, "sleep", lambda s: None)
    out = lp.run_bench(_BusyThenOkSim(tmp_path / "seen"), "tb_tbf_lrm_shift", tmp_path / "wd")
    assert out.rc == 0 and "LRM CASE ok PASS" in out.output
    monkeypatch.setenv("TBF_LICENSE_WAIT_S", "0")
    (tmp_path / "seen").rename(tmp_path / "seen.moved")
    out = lp.run_bench(_BusyThenOkSim(tmp_path / "seen"), "tb_tbf_lrm_shift", tmp_path / "wd2")
    assert lp.license_busy(out.output)  # no wait budget: the busy result is returned as-is
