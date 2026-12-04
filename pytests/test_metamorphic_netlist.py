"""rtl-vs-synth law: same TB on RTL vs a post-synth netlist."""

from __future__ import annotations

from pathlib import Path

import pytest
from _tbf_cli_util import REPO, have, run_tbf

from tbf.metamorphic import Observation, judge_law, run_rtl_vs_synth, stream_of
from tbf.netlist import ghdl_synth_available, strip_signal_inits
from tbf_flow.runner import Event

SIMS = tuple(name for name in ("nvc", "ghdl", "fork") if have(name))


def _obs(name, kind, status, events, sim="nvc"):
    evs = [Event(*item) if not isinstance(item, Event) else item for item in events]
    return Observation(
        name=name,
        kind=kind,
        status=status,
        sim=sim,
        events=evs,
        stream=stream_of(evs),
        flow_status=[("tb_demo", status)],
    )


def test_strip_signal_inits_keeps_constants():
    text = "  signal n10 : std_logic := '1';\n  constant c : integer := 3;\n"
    out = strip_signal_inits(text)
    assert "signal n10 : std_logic;" in out
    assert ":= '1'" not in out
    assert "constant c : integer := 3;" in out


def test_rtl_vs_synth_passes_on_matching_streams():
    evs = [(10, "ep", "byte", "1"), (20, "ep", "byte", "2")]
    u0 = _obs("U0", "rtl", "PASS", evs)
    u1 = _obs("U1", "synth", "PASS", evs)
    result = judge_law(u0, [u1], "rtl-vs-synth", equiv="stream")
    assert result.status == "PASS"


def test_rtl_vs_synth_kills_status_or_stream_mismatch():
    evs = [(10, "ep", "byte", "1")]
    u0 = _obs("U0", "rtl", "PASS", evs)
    u1 = _obs("U1", "synth", "FAIL", evs)
    killed = judge_law(u0, [u1], "rtl-vs-synth", equiv="stream")
    assert killed.status == "FAIL", "fail-before: a failing synth universe must fail the law"
    u1b = _obs("U1", "synth", "PASS", [(10, "ep", "byte", "9")])
    killed_evt = judge_law(u0, [u1b], "rtl-vs-synth", equiv="stream")
    assert killed_evt.status == "FAIL", "fail-before: a bit-level EVT mismatch must fail the law"



def test_ghdl_cache_hit_restrips_planted_signal_inits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A cache hit must not serve a netlist that still has signal initialisers.

    Fail-before: ``build/tbf-netlist-cache`` had ``.ok`` and
    ``signal n10 : std_logic := '1'`` (GHDL moved the init off ``r``).
    ``rtl-vs-synth`` then reported PASS on ``tb_tbf_init_mismatch``.
    """
    from tbf.netlist import apply_netlist
    from tbf.sources import tb_sources

    if not ghdl_synth_available():
        pytest.skip("ghdl --synth is not available")
    monkeypatch.setenv("TBF_NETLIST_CACHE", str(tmp_path / "cache"))
    sources = tb_sources("tb_tbf_init_mismatch")
    first = apply_netlist(sources, backend="ghdl", tb="tb_tbf_init_mismatch")
    text = first.netlist.read_text(encoding="utf-8")
    planted = text.replace("signal n10 : std_logic;", "signal n10 : std_logic := '1';")
    if ":= '1'" not in planted:
        planted = text.replace("signal r : std_logic;", "signal r : std_logic := '1';")
    assert ":= '1'" in planted
    first.netlist.write_text(planted, encoding="utf-8")
    second = apply_netlist(sources, backend="ghdl", tb="tb_tbf_init_mismatch")
    out = second.netlist.read_text(encoding="utf-8")
    assert "signal n10 : std_logic := '1'" not in out
    assert "signal r : std_logic := '1'" not in out


def test_timer_rtl_vs_synth_passes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if not SIMS:
        pytest.skip("no simulator is available")
    if not ghdl_synth_available():
        pytest.skip("ghdl --synth is not available")
    monkeypatch.setenv("TBF_NETLIST_CACHE", str(tmp_path / "cache"))
    sim = SIMS[0]
    result = run_rtl_vs_synth(
        tb="tb_tbf_timer",
        sim=sim,
        workdir=tmp_path / "timer",
        backend="ghdl",
    )
    assert result.status == "PASS", result.diffs or result.notes
    assert result.universes[0].status == "PASS"
    assert result.universes[1].status == "PASS"


def test_init_mismatch_rtl_vs_synth_is_killed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Seeded ``signal r := '1'`` vs async-reset '0' is killed after init drop."""
    if not SIMS:
        pytest.skip("no simulator is available")
    if not ghdl_synth_available():
        pytest.skip("ghdl --synth is not available")
    monkeypatch.setenv("TBF_NETLIST_CACHE", str(tmp_path / "cache"))
    sim = SIMS[0]
    result = run_rtl_vs_synth(
        tb="tb_tbf_init_mismatch",
        sim=sim,
        workdir=tmp_path / "mismatch",
        backend="ghdl",
    )
    assert result.status == "FAIL", "the init/reset mismatch mutant must be killed"
    assert result.universes[0].status == "PASS"
    assert result.universes[1].status != "PASS"


def test_cli_rtl_vs_synth_timer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if not SIMS:
        pytest.skip("no simulator is available")
    if not ghdl_synth_available():
        pytest.skip("ghdl --synth is not available")
    monkeypatch.setenv("TBF_NETLIST_CACHE", str(tmp_path / "cache"))
    sim = SIMS[0]
    proc = run_tbf(
        [
            "verify",
            "metamorphic",
            "tb_tbf_timer",
            "--sim",
            sim,
            "--law",
            "rtl-vs-synth",
            "--workdir",
            str(tmp_path / "cli"),
            "--format",
            "json",
        ]
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "rtl-vs-synth" in proc.stdout
    assert '"status": "PASS"' in proc.stdout or '"status": "PASS"' in proc.stdout.replace(" ", "")
