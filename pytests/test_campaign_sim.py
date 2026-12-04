"""Adequacy campaign on real simulators: fault_toy verdicts agree on every available sim.

The toy bench checks ``q`` and ignores ``spare``. Expected per mutant:
the ``q <= d`` stuck register is killed, ``spare_q <= not spare_q`` stuck
survives with changed outputs (``unchecked``), and ``spare_q <= x"00"`` stuck
is ``unexercised``: a true equivalent, since ``spare_q`` already starts at ``x"00"``. On fork NVC
with ``--tbf-abi`` the signal map must show ``q`` observed and ``spare``
unobserved; without the capability the map is skipped with a note.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from _tbf_cli_util import REPO, have, require_files, run_tbf
from tbf_cosim.sims import get_sim, probe_tbf_abi, tbf_lib_dir

TB = "tb_tbf_fault_toy"
DUT = tbf_lib_dir() / "examples" / "dut" / "fault_toy.vhd"
EXPECT = {
    "stuck000": ("KILL", None),
    "stuck002": ("SURVIVE", "unexercised"),
    "stuck003": ("SURVIVE", "unchecked"),
    "inv000": ("KILL", None),
}


def _sims() -> list[str]:
    return [name for name in ("ghdl", "nvc", "fork", "questa") if have(name)]


def _fork_cap() -> bool:
    if not have("fork"):
        return False
    try:
        return probe_tbf_abi(get_sim("fork").binary)
    except Exception:  # noqa: BLE001 - capability probe only
        return False


def _campaign(tmp_path: Path, sims: list[str], extra: list[str] = ()) -> tuple[int, dict, str]:
    os.environ.pop("TBF_FAULT_SPEC", None)
    work = tmp_path / "camp"
    proc = run_tbf(
        [
            "verify", "fault", TB, "--sim", sims[0], "--sims", ",".join(sims), "--campaign",
            "--dut", str(DUT), "--workdir", str(work), "--ops", "stuck,inv", "-j", "2", *extra,
        ]
    )
    blob = proc.stdout + proc.stderr
    path = work / "campaign.json"
    assert path.is_file(), blob
    assert (work / "campaign.html").is_file(), blob
    return proc.returncode, json.loads(path.read_text(encoding="utf-8")), blob


def test_campaign_verdicts_agree_across_sims(tmp_path):
    sims = _sims()
    if not sims:
        pytest.skip("no simulator is available")
    rc, report, blob = _campaign(tmp_path, sims, ["--no-signals"])
    assert rc == 0, blob
    for tb_d in report["baselines"].values():
        for sim, cell in tb_d.items():
            assert cell["verdict"] == "SURVIVE", (sim, blob)
    assert report["agreement"]["disagree"] == [], blob
    by_id = {row["id"]: row for row in report["mutants"]}
    for mid, (verdict, klass) in EXPECT.items():
        cells = by_id[mid]["results"][TB]
        for sim in sims:
            assert cells[sim]["verdict"] == verdict, (mid, sim, cells)
            assert cells[sim]["class"] == klass, (mid, sim, cells)
    for sim in sims:
        cell = report["scores"][TB][sim]
        assert cell["invalid"] == 0 and cell["timeout"] == 0, (sim, cell)
    assert f"tbf: adequacy agree={len(by_id)}/{len(by_id)}" in blob


def test_campaign_signal_map_or_graceful_skip(tmp_path):
    if not have("fork"):
        pytest.skip("fork NVC is not available")
    rc, report, blob = _campaign(tmp_path, ["fork"], ["--ops", "stuck"])
    assert rc == 0, blob
    if not _fork_cap():
        assert any("no TBF_CAP_FAULT simulator" in note for note in report["notes"]), report["notes"]
        assert report["signals"] == {} or not report["signals"].get(TB)
        return
    rows = {(row["signal"], row["kind"]): row["verdict"] for row in report["signals"][TB]["fork"]}
    assert rows[("q", "sa0")] == "KILL" and rows[("q", "sa1")] == "KILL", rows
    assert rows[("spare", "sa0")] == "SURVIVE" and rows[("spare_q", "sa1")] == "SURVIVE", rows
    assert not any(name in {"clk", "rst", "en", "d"} for name, _kind in rows), rows
    assert set(report["unobserved"][TB]["fork"]) == {"spare", "spare_q"}, report["unobserved"]


def test_every_generated_mutant_is_legal_vhdl_on_ghdl(tmp_path):
    """Regression: mixed and/or chains were illegal on GHDL (and Questa) but accepted by NVC."""
    import shutil
    import subprocess

    from tbf.campaign import apply_mutant, enumerate_mutants, instrument_observer

    require_files(
        REPO / "lib" / "common" / "rtl" / "wb_pkg.vhd",
        REPO / "lib" / "timer" / "rtl" / "timer_ctrl.vhd",
        REPO / "lib" / "common" / "rtl" / "byte_fifo.vhd",
    )
    ghdl = shutil.which("ghdl") or (get_sim("ghdl").binary if have("ghdl") else None)
    if not ghdl:
        pytest.skip("ghdl is not available")
    work = tmp_path / "legal"
    work.mkdir()

    def analyse(path: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [ghdl, "-a", "--std=08", "-frelaxed", str(path)],
            cwd=str(work), capture_output=True, text=True, check=False,
        )

    assert analyse(REPO / "lib" / "common" / "rtl" / "wb_pkg.vhd").returncode == 0
    bad = []
    for rel in ("lib/timer/rtl/timer_ctrl.vhd", "lib/common/rtl/byte_fifo.vhd"):
        text = (REPO / rel).read_text(encoding="utf-8")
        for mutant in enumerate_mutants(text):
            dest = work / f"{mutant.id}.vhd"
            dest.write_text(instrument_observer(apply_mutant(text, mutant)), encoding="utf-8")
            proc = analyse(dest)
            if proc.returncode != 0:
                bad.append((rel, mutant.id, proc.stderr.strip()[:200]))
    assert bad == []
