"""P4-07: tb_tbf_udp_cap_rle passes, g_FAULT fails, a planted RLE count misses."""

from __future__ import annotations

from pathlib import Path

import pytest

from _tbf_cli_util import REPO, SIMS, have, run_summary, skip_unless_files

TB = "tb_tbf_udp_cap_rle"
RLE_NAME = "udp_cap_rle.vhd"
OLD = "o_Byte     <= std_logic_vector(v_Em_Count);"
NEW = "o_Byte     <= std_logic_vector(v_Em_Count + 1);"

SRCS = (
    "lib/eth/rtl/udp_cap_trig.vhd",
    "lib/eth/rtl/udp_cap_rle.vhd",
    "lib/eth/rtl/udp_cap.vhd",
    "lib/eth/tb/tb_tbf_udp_cap_rle.vhd",
)
pytestmark = skip_unless_files(*(REPO / rel for rel in SRCS))


def _src(rle: Path | None = None) -> list[str]:
    extra: list[str] = []
    for rel in SRCS:
        path = str(rle) if rle is not None and Path(rel).name == RLE_NAME else rel
        extra.extend(["--src", path])
    return extra


@pytest.mark.parametrize("sim", SIMS)
def test_rle_pass(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    data = run_summary(sim, TB, tmp_path / "pass", extra=_src())
    assert data["_returncode"] == 0, data["_output"]
    assert data["totals"]["failures"] == 0
    assert data["totals"]["passed_tests"] == 6


@pytest.mark.parametrize("sim", SIMS)
def test_rle_fault(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    data = run_summary(sim, TB, tmp_path / "fault", generics=["g_FAULT=1"], extra=_src())
    assert data["totals"]["failures"] >= 1
    assert data["_returncode"] != 0


@pytest.mark.parametrize("sim", SIMS)
def test_rle_mutation(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    src = Path("lib/eth/rtl/udp_cap_rle.vhd")
    text = src.read_text(encoding="utf-8")
    assert OLD in text
    mutated = text.replace(OLD, NEW, 1)
    assert mutated != text
    copy = tmp_path / RLE_NAME
    copy.write_text(mutated, encoding="utf-8")
    work = tmp_path / "mut"
    data = run_summary(sim, TB, work, extra=_src(copy))
    assert data["totals"]["failures"] >= 1
    fail0 = data["failures"][0]
    assert fail0.get("what")
    assert fail0.get("expected") not in (None, "")
    assert fail0.get("actual") not in (None, "")
    if sim == "fork":
        wave = work / "fail.fst"
        assert wave.is_file(), data.get("artifacts")
        assert Path(data["artifacts"]["wave_file"]).is_file()
