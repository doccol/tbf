"""Per-test verdict memo for ``tbf run --isolate-tests --memo``.

The slice checks read ``examples/tb_tbf_rerun_suite.vhd`` and do not need a
simulator. Simulator cases skip when that simulator is not installed.
``TBF_MEMO_DIR`` points at ``tmp_path`` so the repo memo store is untouched.
"""

from __future__ import annotations

import json

import pytest

from tbf import memo

from _tbf_cli_util import REPO, have, run_tbf

_SUITE = REPO / "examples" / "tb_tbf_rerun_suite.vhd"
_SIMS = ("nvc", "ghdl", "questa")


@pytest.fixture(autouse=True)
def _isolate_memo_store(tmp_path, monkeypatch):
    store = tmp_path / "memo-store"
    store.mkdir()
    monkeypatch.setenv("TBF_MEMO_DIR", str(store))
    return store


def _digests(text: str) -> dict[str, str]:
    return {
        name: memo.per_test_digest(text, name)
        for name in ("token", "case_01", "case_64")
    }


def test_slice_rerun_suite_token_constant_and_comments():
    text = _SUITE.read_text(encoding="utf-8")
    base = _digests(text)

    flipped = text.replace(
        "constant c_RERUN_TOKEN : integer := 1;",
        "constant c_RERUN_TOKEN : integer := 2;",
        1,
    )
    assert flipped != text
    flip = _digests(flipped)
    assert flip["token"] != base["token"]
    assert flip["case_01"] == base["case_01"]
    assert flip["case_64"] == base["case_64"]

    # The loop body is case_01's region (one anonymous tbf_run for every case_*).
    commented = text.replace(
        'check_eq(i, i, "case");',
        'check_eq(i, i, "case"); -- case_01 note',
        1,
    )
    note = _digests(commented)
    assert note["token"] == base["token"]
    assert note["case_01"] != base["case_01"]

    header = text.replace(
        "-- The token test reads c_RERUN_TOKEN.",
        "-- The token test reads c_RERUN_TOKEN. extra",
        1,
    )
    head = _digests(header)
    assert head["token"] != base["token"]
    assert head["case_01"] != base["case_01"]

    # An unreferenced declaration stays in the shared remainder.
    unused = text.replace(
        "constant c_RERUN_TOKEN : integer := 1;\n",
        "constant c_RERUN_TOKEN : integer := 1;\n  constant c_UNUSED : integer := 0;\n",
        1,
    )
    extra = _digests(unused)
    assert extra["token"] != base["token"]
    assert extra["case_01"] != base["case_01"]


def test_slice_doubt_misses_the_file():
    dup = _SUITE.read_text(encoding="utf-8").replace(
        'if tbf_run("token") then',
        'if tbf_run("token") then\n    if tbf_run("token") then\n      null;\n    end if;',
        1,
    )
    with pytest.raises(memo.MemoUncertain):
        memo.per_test_digest(dup, "token")

    both = (
        "architecture sim of tb is\n"
        "  constant c : integer := 1;\n"
        "begin\n"
        "  tbf_watchdog(c);\n"
        "  process begin\n"
        '    if tbf_run("a") then\n'
        "      check(c);\n"
        "    end if;\n"
        "    wait;\n"
        "  end process;\n"
        "end architecture;\n"
    )
    with pytest.raises(memo.MemoUncertain, match="inside and outside"):
        memo.per_test_digest(both, "a")


@pytest.mark.parametrize("sim", _SIMS)
def test_isolate_memo_reruns_only_token(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} is not installed")
    # The elab cache key includes the file name, and GHDL records the absolute
    # path. A name unique to this pytest run keeps a later run from reusing a
    # library built for a copy that was edited afterwards.
    src = tmp_path / f"tb_rerun_{tmp_path.parent.name}.vhd"
    original = _SUITE.read_text(encoding="utf-8")
    src.write_text(original, encoding="utf-8")
    wd = tmp_path / "wd"
    cmd = [
        "run", "tb_tbf_rerun_suite",
        "--src", str(src),
        "--sim", sim,
        "--isolate-tests",
        "--memo",
        "--workdir", str(wd),
        "--format", "human",
    ]

    def _blob(proc) -> str:
        return (proc.stdout or "") + (proc.stderr or "")

    first = run_tbf(cmd)
    assert first.returncode == 0, _blob(first)
    assert "cache=memo" not in _blob(first)

    second = run_tbf(cmd)
    assert second.returncode == 0, _blob(second)
    second_lines = _blob(second).splitlines()
    assert any(ln.startswith("test=case_01 ") and "cache=memo" in ln for ln in second_lines), _blob(second)

    text = src.read_text(encoding="utf-8")
    src.write_text(
        text.replace(
            "constant c_RERUN_TOKEN : integer := 1;",
            "constant c_RERUN_TOKEN : integer := 2;",
            1,
        ),
        encoding="utf-8",
    )
    third = run_tbf(cmd)
    blob = _blob(third)
    assert third.returncode == 0, blob
    lines = blob.splitlines()
    token_lines = [ln for ln in lines if ln.startswith("test=token ")]
    case_lines = [ln for ln in lines if ln.startswith("test=case_01 ")]
    assert token_lines and "cache=memo" not in token_lines[0], blob
    assert case_lines and "cache=memo" in case_lines[0], blob
    summary = json.loads((wd / "isolated_tests.json").read_text(encoding="utf-8"))
    assert summary["status"] == "PASS"
    assert summary["passed"] == summary["total"]
    assert all(row["verdict"] == "PASS" for row in summary["tests"])
    assert any(row["test"] == "token" for row in summary["tests"])


@pytest.mark.parametrize("sim", _SIMS)
def test_whole_bench_memo_still_hits(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} is not installed")
    wd = tmp_path / "core"
    cmd = ["run", "tb_tbf_core", "--sim", sim, "--memo", "--workdir", str(wd), "--format", "human"]
    first = run_tbf(cmd)
    blob = (first.stdout or "") + (first.stderr or "")
    assert first.returncode == 0, blob
    assert "cache=memo" not in blob
    second = run_tbf(cmd)
    blob = (second.stdout or "") + (second.stderr or "")
    assert second.returncode == 0, blob
    assert "cache=memo" in blob
