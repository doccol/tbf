"""Integration with the VHDL rig. Skipped until tb_tbf_rig.vhd lands."""

from __future__ import annotations

from tbf_cosim.sims import repo_root, tbf_lib_dir
from pathlib import Path

import pytest

REPO = repo_root()
RIG_TB = tbf_lib_dir() / "examples" / "tb_tbf_rig.vhd"
DEMO = tbf_lib_dir() / "examples" / "rig_demo.script"


@pytest.mark.skipif(not RIG_TB.is_file(), reason="tb_tbf_rig.vhd is not in the tree yet")
def test_rig_demo_on_nvc(tmp_path):
    if not DEMO.is_file():
        pytest.skip("rig_demo.script is not in the tree yet")
    from tbf_cosim.sims import available_sims
    if "nvc" not in available_sims():
        pytest.skip("nvc is not available")
    from tbf_flow.runner import _default_runner
    import sys

    script = DEMO.resolve()
    work = tmp_path / "rig"
    work.mkdir()
    cmd = [
        sys.executable,
        "-m",
        "tbf",
        "run",
        "tb_tbf_rig",
        "--sim",
        "nvc",
        "--workdir",
        str(work),
        "-g",
        f"g_SCRIPT={script}",
    ]
    rc, out = _default_runner(cmd)
    assert rc == 0, out
    assert "TBF FLOW" in out
    assert "RESULT=PASS" in out
