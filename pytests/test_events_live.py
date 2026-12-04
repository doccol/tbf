"""Tests for live tbf_events.jsonl streaming, early-abort event preservation, and CLI integration."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from _tbf_cli_util import REPO, run_tbf
from tbf_flow import flow
from tbf_flow.runner import run_flows


def _require_nvc() -> None:
    cand = REPO.parent / "nvc" / "build" / "bin"
    if cand.is_dir() and str(cand) not in os.environ.get("PATH", ""):
        os.environ["PATH"] = str(cand) + os.pathsep + os.environ.get("PATH", "")
    if shutil.which("nvc") is None:
        pytest.skip("nvc not available")


def _read_jsonl(path: Path) -> list[dict]:
    assert path.is_file(), f"missing {path}"
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return [json.loads(ln) for ln in lines]


def test_live_events_without_dump_jsonl(tmp_path: Path) -> None:
    _require_nvc()
    tb = tmp_path / "tb_live_no_dump.vhd"
    tb.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;

entity tb_live_no_dump is
end entity tb_live_no_dump;

architecture sim of tb_live_no_dump is
begin
  process
  begin
    tbf_init("tb_live_no_dump");
    tbf_test("live");
    tbf_evt_post("uart\\tx", "byte""0", 42, 7);
    wait for 10 ns;
    tbf_evt_post("ep0", "done", -3, 0);
    tbf_evt_post("mon", "ok", 1, 2);
    check_eq(tbf_evt_count, 3, "count");
    tbf_finish;
    wait;
  end process;
end architecture sim;
""",
        encoding="utf-8",
    )
    wd = tmp_path / "wd"
    proc = run_tbf(["run", "tb_live_no_dump", "--src", str(tb), "--sim", "nvc", "--workdir", str(wd)])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (wd / "tbf_summary.json").is_file()
    rows = _read_jsonl(wd / "tbf_events.jsonl")
    assert len(rows) == 3, rows
    assert rows[0]["src"] == "uart\\tx"
    assert rows[0]["kind"] == 'byte"0'
    assert rows[0]["value"] == 42
    assert rows[0]["blob_id"] == 7
    assert rows[1]["src"] == "ep0"
    assert rows[1]["kind"] == "done"
    assert rows[1]["value"] == -3
    assert rows[1]["t_ns"] == "10"
    assert rows[2]["src"] == "mon"
    assert rows[2]["blob_id"] == 2


def test_live_events_dropped_on_early_stop_on_fail(tmp_path: Path) -> None:
    _require_nvc()
    tb = tmp_path / "tb_live_early_fail.vhd"
    tb.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;
use tbf.tbf_mon_pkg.all;

entity tb_live_early_fail is
end entity tb_live_early_fail;

architecture sim of tb_live_early_fail is
  signal clk : std_logic := '0';
  signal bad : std_logic := '0';
begin
  p_clk : tbf_clk_gen(clk, 10 ns);
  tbf_mon_forbid("forbid0", clk, bad);

  process
  begin
    tbf_init("tb_live_early_fail", stop_on_fail => true);
    tbf_test("early");
    tbf_mon_arm("forbid0");
    tbf_evt_post("drv", "start", 11);
    wait for 12 ns;
    bad <= '1';
    wait for 30 ns;
    -- stop_on_fail aborts in monitor trip before reaching here
    tbf_evt_post("never", "reached", 99);
    tbf_finish;
    wait;
  end process;
end architecture sim;
""",
        encoding="utf-8",
    )
    wd = tmp_path / "wd"
    proc = run_tbf(["run", "tb_live_early_fail", "--src", str(tb), "--sim", "nvc", "--workdir", str(wd)])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    summary = json.loads((wd / "tbf_summary.json").read_text(encoding="utf-8"))
    assert int(summary["totals"]["failures"]) >= 1
    rows = _read_jsonl(wd / "tbf_events.jsonl")
    assert [(r["src"], r["kind"], r["value"]) for r in rows] == [
        ("drv", "start", 11),
        ("forbid0", "trip", 0),
    ]


def test_dump_jsonl_and_subsequent_post_append(tmp_path: Path) -> None:
    _require_nvc()
    tb = tmp_path / "tb_dump_append.vhd"
    tb.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;

entity tb_dump_append is
end entity tb_dump_append;

architecture sim of tb_dump_append is
begin
  process
  begin
    tbf_init("tb_dump_append");
    tbf_test("append");
    tbf_evt_post("a", "first", 1);
    wait for 10 ns;
    tbf_evt_post("b", "second", 2);
    tbf_evt_dump_jsonl("snap.jsonl");
    tbf_evt_dump_jsonl;
    wait for 10 ns;
    tbf_evt_post("c", "third", 3);
    check_eq(tbf_evt_count, 3, "count");
    tbf_finish;
    wait;
  end process;
end architecture sim;
""",
        encoding="utf-8",
    )
    wd = tmp_path / "wd"
    proc = run_tbf(["run", "tb_dump_append", "--src", str(tb), "--sim", "nvc", "--workdir", str(wd)])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    snap = _read_jsonl(wd / "snap.jsonl")
    assert [(r["src"], r["kind"], r["value"]) for r in snap] == [
        ("a", "first", 1),
        ("b", "second", 2),
    ]
    live = _read_jsonl(wd / "tbf_events.jsonl")
    assert [(r["src"], r["kind"], r["value"]) for r in live] == [
        ("a", "first", 1),
        ("b", "second", 2),
        ("c", "third", 3),
    ]


def test_set_jsonl_redirect_disable_and_flush(tmp_path: Path) -> None:
    _require_nvc()
    tb = tmp_path / "tb_redirect.vhd"
    tb.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;

entity tb_redirect is
end entity tb_redirect;

architecture sim of tb_redirect is
begin
  process
  begin
    tbf_init("tb_redirect");
    tbf_test("redir");
    tbf_evt_set_jsonl("custom.jsonl");
    tbf_evt_post("r", "one", 10);
    tbf_evt_flush;
    tbf_evt_set_jsonl("");
    tbf_evt_post("r", "two", 20);
    tbf_evt_flush;
    check_eq(tbf_evt_count, 2, "count");
    tbf_finish;
    wait;
  end process;
end architecture sim;
""",
        encoding="utf-8",
    )
    wd = tmp_path / "wd"
    proc = run_tbf(["run", "tb_redirect", "--src", str(tb), "--sim", "nvc", "--workdir", str(wd)])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not (wd / "tbf_events.jsonl").exists()
    custom = _read_jsonl(wd / "custom.jsonl")
    assert [(r["src"], r["kind"], r["value"]) for r in custom] == [("r", "one", 10)]

    # Calling tbf_evt_flush with zero events creates an empty default tbf_events.jsonl.
    tb_empty = tmp_path / "tb_flush_empty.vhd"
    tb_empty.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;

entity tb_flush_empty is
end entity tb_flush_empty;

architecture sim of tb_flush_empty is
begin
  process
  begin
    tbf_init("tb_flush_empty");
    tbf_test("empty");
    tbf_evt_flush;
    check_true(true, "ok");
    tbf_finish;
    wait;
  end process;
end architecture sim;
""",
        encoding="utf-8",
    )
    wd2 = tmp_path / "wd2"
    proc2 = run_tbf(["run", "tb_flush_empty", "--src", str(tb_empty), "--sim", "nvc", "--workdir", str(wd2)])
    assert proc2.returncode == 0, proc2.stdout + proc2.stderr
    assert (wd2 / "tbf_events.jsonl").is_file()
    assert (wd2 / "tbf_events.jsonl").read_text(encoding="utf-8") == ""


def test_flow_preserves_events_across_warm_and_early_fail_iso(tmp_path: Path) -> None:
    _require_nvc()

    @flow("f_ok")
    def f_ok(rig) -> None:
        with rig.watch("guard"):
            with rig.step("work_ok"):
                rig.ep("dev").cmd("work", 2)

    @flow("f_bad")
    def f_bad(rig) -> None:
        with rig.watch("guard"):
            with rig.step("work_bad"):
                rig.ep("dev").cmd("work", 7)

    flow_dir = tmp_path / "flows"
    results = run_flows([f_ok, f_bad], "tb_tbf_rig", "nvc", flow_dir, isolate=True)
    assert [r.status for r in results] == ["PASS", "FAIL"], results

    warm_rows = _read_jsonl(flow_dir / "warm" / "tbf_events.jsonl")
    warm_pairs = [(r["src"], r["kind"]) for r in warm_rows]
    # f_ok completed with dev.done; f_bad failed early inside monitor trip before endflow
    assert ("dev", "done") in warm_pairs, warm_rows
    assert ("guard", "trip") in warm_pairs, warm_rows
    assert warm_pairs.count(("rig", "step")) == 2, warm_rows

    iso_rows = _read_jsonl(flow_dir / "iso" / "f_bad" / "tbf_events.jsonl")
    iso_pairs = [(r["src"], r["kind"]) for r in iso_rows]
    assert iso_pairs == [("rig", "step"), ("guard", "trip")], iso_rows


def test_memo_and_repeat_preserve_events_jsonl(tmp_path: Path) -> None:
    _require_nvc()
    tb = tmp_path / "tb_memo_evts.vhd"
    tb.write_text(
        """library ieee;
use ieee.std_logic_1164.all;
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_evt_pkg.all;

entity tb_memo_evts is
end entity tb_memo_evts;

architecture sim of tb_memo_evts is
begin
  process
  begin
    tbf_init("tb_memo_evts");
    tbf_test("memo_evts");
    tbf_evt_post("src0", "ping", 123);
    check_eq(tbf_evt_count, 1, "cnt");
    tbf_finish;
    wait;
  end process;
end architecture sim;
""",
        encoding="utf-8",
    )

    w_memo = tmp_path / "memo_wd"
    first = run_tbf(["run", "tb_memo_evts", "--src", str(tb), "--sim", "nvc", "--memo", "--workdir", str(w_memo)])
    assert first.returncode == 0, first.stdout + first.stderr
    assert "cache=memo" not in first.stdout
    expected_rows = _read_jsonl(w_memo / "tbf_events.jsonl")
    assert [(r["src"], r["kind"], r["value"]) for r in expected_rows] == [("src0", "ping", 123)]

    second = run_tbf(["run", "tb_memo_evts", "--src", str(tb), "--sim", "nvc", "--memo", "--workdir", str(w_memo)])
    assert second.returncode == 0, second.stdout + second.stderr
    assert "cache=memo" in second.stdout, second.stdout + second.stderr
    summary = json.loads((w_memo / "tbf_summary.json").read_text(encoding="utf-8"))
    assert summary["cache"] == "memo"
    restored_rows = _read_jsonl(w_memo / "tbf_events.jsonl")
    assert restored_rows == expected_rows

    w_rep = tmp_path / "rep_wd"
    rep = run_tbf(["run", "tb_memo_evts", "--src", str(tb), "--sim", "nvc", "--repeat", "2", "--workdir", str(w_rep)])
    assert rep.returncode == 0, rep.stdout + rep.stderr
    for idx in (1, 2):
        slot_rows = _read_jsonl(w_rep / f"repeat_{idx}" / "tbf_events.jsonl")
        assert slot_rows == expected_rows
