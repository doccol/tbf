"""Coverage-guided flow fuzzing. Parsers need no simulator."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import random
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import have
from tbf.cli import _collect_cover_db, _cover_db_stale
from tbf.fuzz import (
    Coverage,
    fuzz_flows,
    export_ncdb,
    load_run_coverage,
    mutate_ops,
    parse_cobertura,
    parse_cov_dump,
    parse_cover_xml,
)
from tbf.riggen import generate, sources

REPO = repo_root()
PROJ = REPO / "projects" / "de10_can" / "tbf"
YAML = PROJ / "rig_can.yaml"
sys.path.insert(0, str(PROJ))
import can_flows  # noqa: E402

GOOD = ["loopback", "glitch_ignored", "echo", "no_peer_error_passive"]

_DUMP = (
    "WORK.CAN_CTRL.P\tstatement\ts0\t3\n"
    "WORK.PIN.P\tstatement\ts1\t4\n"
)

_COBERTURA = """<?xml version="1.0"?>
<coverage>
  <packages><package name="work"><classes>
    <class filename="can_ctrl.vhd" name="can_ctrl">
      <lines>
        <line number="10" hits="2"/>
        <line number="11" hits="0"/>
      </lines>
    </class>
    <class filename="de10_pins.vhd" name="pins">
      <lines>
        <line number="4" hits="9"/>
      </lines>
    </class>
  </classes></package></packages>
</coverage>
"""

_COVER_XML = """<?xml version="1.0"?>
<scope name="WORK">
  <statement hier="WORK.CAN_CTRL._P0" data="2"/>
  <branch hier="WORK.CAN_CTRL._P0._B0.BIN_TRUE" data="1"/>
  <toggle hier="WORK.PIN._P0.S" data="5"/>
</scope>
"""


def test_parse_cov_dump_and_filter():
    cov = parse_cov_dump(_DUMP)
    assert cov.total == 2
    assert cov.hit_count == 2
    kept = cov.filter("can_ctrl")
    assert kept.total == 1
    assert kept.hit_count == 1
    assert list(kept.bins)[0][0] == "WORK.CAN_CTRL.P"


def test_parse_cobertura_filters_filename():
    cov = parse_cobertura(_COBERTURA)
    kept = cov.filter("can_ctrl")
    assert kept.total == 2
    assert kept.hit_count == 1
    assert all("can_ctrl.vhd" in ident[0] for ident in kept.bins)


def test_parse_cover_xml_hier():
    cov = parse_cover_xml(_COVER_XML)
    assert cov.total == 3
    kept = cov.filter("can_ctrl")
    assert kept.hit_count == 2
    assert all("CAN_CTRL" in ident[0] for ident in kept.bins)
    pin = cov.filter("PIN")
    assert pin.total == 1


def test_load_run_coverage_prefers_dump(tmp_path):
    (tmp_path / "tbf_cov.dump").write_text(_DUMP, encoding="utf-8")
    (tmp_path / "tb.ncdb").write_bytes(b"not a real database")
    cov = load_run_coverage(tmp_path, nvc_bin="nvc-should-not-run", unit="can_ctrl")
    assert cov.hit_count == 1
    assert cov.total == 1


def test_mutate_ops_is_deterministic_and_changes_something():
    ops: list[tuple] = [("run", 20)] * 18
    ops.append(("cmd", "peer", "write", ("0x40", "1")))
    ops.append(("cmd", "key", "pulse", ("0", "200", "2")))
    assert len(ops) == 20
    a = mutate_ops(ops, random.Random(1))
    b = mutate_ops(ops, random.Random(1))
    assert a == b
    assert a != ops
    assert ops[-2] == ("cmd", "peer", "write", ("0x40", "1"))
    assert ops[-1] == ("cmd", "key", "pulse", ("0", "200", "2"))


def test_fuzz_lifts_can_ctrl_coverage(tmp_path):
    if not have("nvc"):
        pytest.skip("nvc not available")
    vhd = tmp_path / "tb_de10_can_rig.vhd"
    vhd.write_text(generate(YAML), encoding="utf-8")
    made = can_flows.make_flows(10)
    flows = [made[name] for name in GOOD]
    result = fuzz_flows(
        flows,
        tb="tb_de10_can_rig",
        sim="nvc",
        workdir=tmp_path / "fuzz",
        generics={"g_DEBOUNCE": "10"},
        src=sources(YAML) + [str(vhd)],
        iterations=12,
        seed=1,
        unit="can_ctrl",
    )
    print(
        f"FUZZ_GATE baseline={result.baseline_hits} fuzz={result.fuzz_hits} "
        f"total_baseline={result.baseline_total} kept={result.kept}"
    )
    assert result.baseline_hits >= 1, result.notes
    assert result.fuzz_hits > result.baseline_hits, result.notes



class _CoverSim:
    name = "nvc"
    cover = "statement,branch,toggle"


def test_cover_db_collect_copies_larger_cache(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    work = tmp_path / "work"
    cache.mkdir()
    work.mkdir()
    src = cache / "tb.ncdb"
    dest = work / "tb.ncdb"
    dest.write_bytes(b"tiny")
    src.write_bytes(b"coverage-hits-here")
    assert _cover_db_stale(dest, src)
    _collect_cover_db(_CoverSim(), cache, work, "tb")
    assert dest.read_bytes() == b"coverage-hits-here"
    asides = list(work.glob("tb.ncdb.aside-*"))
    assert asides and asides[0].read_bytes() == b"tiny"
    # A second collect with identical files must not replace again.
    before = list(work.iterdir())
    _collect_cover_db(_CoverSim(), cache, work, "tb")
    assert dest.read_bytes() == b"coverage-hits-here"
    assert len(list(work.glob("tb.ncdb.aside-*"))) == len([p for p in before if "aside" in p.name])


def test_export_ncdb_retries_after_one_failure(tmp_path, monkeypatch):
    ncdb = tmp_path / "tb.ncdb"
    ncdb.write_bytes(b"db")
    dest = tmp_path / "tb.cover.xml"
    calls = {"n": 0}

    def fake_run(cmd, capture_output=True, text=True, check=False):
        calls["n"] += 1
        class Proc:
            returncode = 1
            stdout = ""
            stderr = "locked"
        if calls["n"] >= 2:
            dest.write_text(_COVER_XML, encoding="utf-8")
            Proc.returncode = 0
        return Proc()

    monkeypatch.setattr("tbf.fuzz.subprocess.run", fake_run)
    monkeypatch.setattr("tbf.fuzz.time.sleep", lambda _s: None)
    cov = export_ncdb(ncdb, "nvc", dest)
    assert calls["n"] >= 2
    assert cov.filter("can_ctrl").hit_count == 2


def test_fuzz_feeds_covering_mutants_back_into_seeds(tmp_path, monkeypatch):
    """A mutant that hits a new bin must be mutated further, not only 1-hop from the original seeds."""
    import tbf.fuzz as fuzz
    from tbf_flow.flow import Flow

    def fake_run(text, tb, sim, try_dir, generics, src, runner):
        dest = Path(try_dir)
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "try.script").write_text(text, encoding="utf-8")

    def fake_mutate(ops, rng):
        del rng
        names = [op[1] for op in ops if op and op[0] == "step"]
        if "mid" in names:
            return [("step", "deep")]
        return [("step", "mid")]

    def fake_load(workdir, nvc_bin, unit):
        del nvc_bin, unit
        path = Path(workdir) / "try.script"
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        bins = {("base",): 1}
        if "step mid" in text:
            bins[("mid",)] = 1
        if "step deep" in text:
            bins[("mid",)] = 1
            bins[("deep",)] = 1
        return Coverage(bins)

    monkeypatch.setattr(fuzz, "_run_script", fake_run)
    monkeypatch.setattr(fuzz, "mutate_ops", fake_mutate)
    monkeypatch.setattr(fuzz, "load_run_coverage", fake_load)
    monkeypatch.setattr(fuzz, "_nvc_bin", lambda sim: "nvc")

    seed = Flow(name="seed", ops=[("step", "seed")], steps=[])
    result = fuzz_flows(
        [seed],
        tb="tb_x",
        sim="nvc",
        workdir=tmp_path / "fuzz",
        iterations=4,
        seed=1,
        unit="unit",
        runner=lambda *a, **k: (0, ""),
    )
    assert result.fuzz_hits >= 3, result.notes
    assert any("deep" in text for text in result.corpus_scripts), result.corpus_scripts
