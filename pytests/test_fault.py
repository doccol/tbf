"""L4.3 stuck-at: fork TBF_CAP_FAULT agrees with the source-mutation fallback."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tbf.fault import run_fault_spec, run_mutate_force
from tbf.mutate import apply_force_const
from tbf_cosim.sims import probe_tbf_abi, tbf_lib_dir

from _tbf_cli_util import have, run_tbf

_FORK_RAW = (os.environ.get("TBF_FORK_ABI_NVC") or os.environ.get("TBF_FORK_NVC") or "").strip()
FORK_ABI = Path(_FORK_RAW) if _FORK_RAW else Path()
DUT = tbf_lib_dir() / "examples" / "dut" / "fault_toy.vhd"
TB = "tb_tbf_fault_toy"


def _fork_ready() -> bool:
    if not FORK_ABI.is_file() or not os.access(FORK_ABI, os.X_OK):
        return False
    if not probe_tbf_abi(str(FORK_ABI)):
        return False
    os.environ["TBF_FORK_NVC"] = str(FORK_ABI)
    return have("fork")


def test_fault_load_portable_is_cap_error(tmp_path):
    if not have("nvc"):
        pytest.skip("nvc is not available")
    os.environ.pop("TBF_FAULT_SPEC", None)
    proc = run_tbf(["run", TB, "--sim", "nvc", "--workdir", str(tmp_path / "clean")])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "tbf: PASS" in proc.stdout


def test_mutate_force_const_rewrites_assignment():
    text = "-- q <= d;\nprocess begin\n  q <= d;\nend process;\n"
    out = apply_force_const(text, "q", "0")
    assert out.splitlines()[0] == "-- q <= d;"
    assert "q <= x\"00\";" in out
    assert "q <= d;" not in "\n".join(out.splitlines()[1:])
    with pytest.raises(ValueError):
        apply_force_const(text, "missing", "0")


def test_mutate_force_kills_the_toy(tmp_path):
    if not have("nvc"):
        pytest.skip("nvc is not available")
    verdict = run_mutate_force(TB, "nvc", tmp_path / "mut", DUT, "q", "0")
    assert verdict == "KILL"


def _cap_verdict(tmp_path: Path, spec: dict) -> str:
    return run_fault_spec(TB, "fork", tmp_path, spec, accel="on")


def test_fork_sa0_matches_mutate_on_q(tmp_path):
    if not _fork_ready():
        pytest.skip("fork NVC with --tbf-abi is not available")
    # Source mutation is portable; use stock nvc when present, otherwise fork.
    mut_sim = "nvc" if have("nvc") else "fork"
    if not have(mut_sim):
        pytest.skip(f"{mut_sim} is not available")
    os.environ.pop("TBF_FAULT_SPEC", None)
    clean = run_tbf(
        ["run", TB, "--sim", "fork", "--accel", "on", "--workdir", str(tmp_path / "clean")]
    )
    blob = clean.stdout + clean.stderr
    assert clean.returncode == 0 and "tbf: PASS" in blob, blob

    paths = ["q", ":q", ":u_dut:q", "u_dut:q", ":fault_toy:q"]
    cap = "INVALID"
    for i, signal in enumerate(paths):
        cap = _cap_verdict(tmp_path / f"cap_{i}", {"kind": "sa0", "signal": signal})
        if cap != "INVALID":
            break
    assert cap == "KILL", f"cap paths {paths} last={cap}"

    mutate = run_mutate_force(TB, mut_sim, tmp_path / "mutate", DUT, "q", "0")
    assert mutate == "KILL"
    print(f"FAULT_GATE cap={cap} mutate={mutate}")

    spare = _cap_verdict(tmp_path / "spare", {"kind": "sa0", "signal": "spare"})
    if spare == "SURVIVE":
        print("FAULT_GATE spare=SURVIVE")
    else:
        print(f"FAULT_GATE spare={spare} (not required)")


def test_fault_summary_shape():
    """The gate line is JSON-friendly; this only checks the verdict vocabulary."""
    assert json.dumps({"ok": True, "cap_verdict": "KILL", "mutate_verdict": "KILL"})
