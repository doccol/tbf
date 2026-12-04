"""N3 done gate: whatif isolates a causal signal in under 1 s and exports a shrink script."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import json
import os
import sys
import time
from pathlib import Path

import pytest

from _tbf_cli_util import have, require_files, run_tbf
from tbf.whatif import run_whatif
from tbf_cosim.sims import probe_tbf_abi, tbf_lib_dir

REPO = repo_root()
EX = tbf_lib_dir() / "examples"
DUT_TOY = EX / "dut" / "fault_toy.vhd"
RLE = REPO / "lib" / "eth" / "rtl" / "udp_cap_rle.vhd"
RLE_TB = EX / "tb_tbf_rle_whatif.vhd"
_FORK_RAW = (os.environ.get("TBF_FORK_ABI_NVC") or os.environ.get("TBF_FORK_NVC") or "").strip()
FORK_ABI = Path(_FORK_RAW) if _FORK_RAW else Path()


def _isolation_budget_s() -> float:
    """N3 done gate is <1 s on Linux fork. Windows elab-cache reruns isolate the same
    signal but each cached nvc launch is ~0.3 s, so four interventions exceed 1 s.
    """
    if sys.platform.startswith("linux"):
        return 1.0
    return 5.0


def _fork_ready() -> bool:
    if not FORK_ABI.is_file() or not os.access(FORK_ABI, os.X_OK):
        return False
    if not probe_tbf_abi(str(FORK_ABI)):
        return False
    os.environ["TBF_FORK_NVC"] = str(FORK_ABI)
    return have("fork")


def _cone(fail_ns: int, *signals: str) -> dict:
    events = [
        {
            "signal": name,
            "process": "p",
            "file": "tb.vhd",
            "line": 1,
            "old": "0",
            "new": "0",
            "time_fs": 0,
            "time_ps": 0,
            "delta": 0,
        }
        for name in signals
    ]
    return {
        "schema_version": 2,
        "first_fail_ns": fail_ns,
        "causal_cone": {"signal": signals[0], "depth": 1, "events": events},
    }


def _stuck_fault_toy_tb(dest: Path) -> Path:
    text = (EX / "tb_tbf_fault_toy.vhd").read_text(encoding="utf-8")
    mut = text.replace("w_En  <= '1'", "w_En  <= '0'").replace("w_En <= '1'", "w_En <= '0'")
    assert mut != text
    dest.write_text(mut, encoding="utf-8")
    return dest


def _warmup_fork(tb: str, workdir: Path, src: list[str], generics: dict[str, str] | None = None) -> None:
    args = ["run", tb, "--sim", "fork", "--accel", "on", "--workdir", str(workdir)]
    for key, val in (generics or {}).items():
        args.extend(["-g", f"{key}={val}"])
    for item in src:
        args.extend(["--src", item])
    run_tbf(args)


@pytest.mark.skipif(not _fork_ready(), reason="fork NVC with --tbf-abi is not available")
def test_fault_toy_whatif_isolates_w_en_under_one_second(tmp_path: Path) -> None:
    tb_src = _stuck_fault_toy_tb(tmp_path / "tb_tbf_fault_toy.vhd")
    src = [str(DUT_TOY), str(tb_src)]
    _warmup_fork("tb_tbf_fault_toy", tmp_path / "warm", src)
    summary = _cone(35, "q", "w_En", "spare")
    started = time.perf_counter()
    result = run_whatif(
        "tb_tbf_fault_toy",
        "fork",
        tmp_path / "whatif",
        summary=summary,
        src=src,
        accel="on",
    )
    elapsed = time.perf_counter() - started
    assert result.proven is True, result.line
    assert result.trigger in {"w_En", "w_en"}
    assert result.kind == "sa1"
    budget = _isolation_budget_s()
    detail = [(item.signal, item.kind, item.verdict, round(item.wall_s, 3)) for item in result.interventions]
    print(f"WHATIF_GATE fault_toy trigger={result.trigger} wall_s={elapsed:.3f} budget={budget} {detail}")
    assert elapsed < budget, f"isolation took {elapsed:.3f}s, budget {budget}s"


def test_udp_cap_rle_whatif_isolates_enable_under_one_second(tmp_path: Path) -> None:
    require_files(RLE, RLE_TB)
    if not _fork_ready():
        pytest.skip("fork NVC with --tbf-abi is not available")
    clean = run_tbf(
        [
            "run",
            "tb_tbf_rle_whatif",
            "--sim",
            "fork",
            "--accel",
            "on",
            "--workdir",
            str(tmp_path / "clean"),
            "-g",
            "g_STUCK=0",
        ]
    )
    assert clean.returncode == 0, clean.stdout + clean.stderr
    stuck = run_tbf(
        [
            "run",
            "tb_tbf_rle_whatif",
            "--sim",
            "fork",
            "--accel",
            "on",
            "--workdir",
            str(tmp_path / "stuck"),
            "-g",
            "g_STUCK=1",
        ]
    )
    assert stuck.returncode != 0, stuck.stdout + stuck.stderr
    summary = _cone(45, "i_Enable", "w_En", "i_Clr")
    started = time.perf_counter()
    result = run_whatif(
        "tb_tbf_rle_whatif",
        "fork",
        tmp_path / "whatif",
        summary=summary,
        generics={"g_STUCK": "1"},
        accel="on",
    )
    elapsed = time.perf_counter() - started
    assert result.proven is True, result.line
    assert result.trigger in {"w_En", "w_en"}
    assert result.kind == "sa1"
    budget = _isolation_budget_s()
    detail = [(item.signal, item.kind, item.verdict, round(item.wall_s, 3)) for item in result.interventions]
    print(f"WHATIF_GATE udp_cap_rle trigger={result.trigger} wall_s={elapsed:.3f} budget={budget} {detail}")
    assert elapsed < budget, f"isolation took {elapsed:.3f}s, budget {budget}s"


def test_whatif_exports_shrink_script_fails_on_ghdl_and_questa(tmp_path: Path) -> None:
    """Portable shrink export: a failing tb_tbf_rig script, identical on GHDL and Questa."""
    if not have("ghdl"):
        pytest.skip("ghdl is not available")
    script = EX / "rig_guard_fail.script"
    assert script.is_file()
    # A cone is required so run_whatif does not exit mode=none before shrink.
    # Isolation of a rig-guard trip is not the point of this test.
    summary = _cone(135, "unused_decoy")
    result = run_whatif(
        "tb_tbf_rig",
        "ghdl",
        tmp_path / "shrink",
        summary=summary,
        script=script,
        kinds=["sa0"],
    )
    assert result.shrink_script is not None, "whatif should export shrunk.script"
    dest = Path(result.shrink_script)
    assert dest.is_file()
    text = dest.read_text(encoding="utf-8")
    assert "flow " in text

    def _fail_on(sim: str) -> None:
        if not have(sim):
            pytest.skip(f"{sim} is not available")
        work = tmp_path / f"repro_{sim}"
        proc = run_tbf(
            [
                "run",
                "tb_tbf_rig",
                "--sim",
                sim,
                "--workdir",
                str(work),
                "-g",
                f"g_SCRIPT={dest.resolve().as_posix()}",
            ]
        )
        blob = proc.stdout + proc.stderr
        assert proc.returncode != 0, blob
        summary = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
        assert int((summary.get("totals") or {}).get("failures") or 0) >= 1 or "FAIL" in blob
        print(f"WHATIF_GATE shrink {sim} FAIL")

    _fail_on("ghdl")
    if have("questa"):
        _fail_on("questa")
    else:
        print("WHATIF_GATE shrink questa skipped (not available)")
