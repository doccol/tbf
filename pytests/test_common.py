"""tbf._common helpers: RunSpec, parse_generics, move_aside, read_verdict."""

from __future__ import annotations

from tbf_cosim.sims import tbf_lib_dir
import argparse
import json
from pathlib import Path

import pytest

from tbf._common import (
    RunSpec,
    add_run_args,
    emit_format,
    move_aside,
    parse_generics,
    read_verdict,
    repo_root,
    resolve_out,
    resolve_tb,
)
from tbf.cli import main, repo_root as cli_repo_root


def test_parse_generics_and_runspec():
    assert parse_generics(["g_A=1", "g_B=two"]) == {"g_A": "1", "g_B": "two"}
    assert parse_generics([]) == {}
    with pytest.raises(SystemExit, match="NAME=VALUE"):
        parse_generics(["nope"])
    spec = RunSpec(tb="tb_tbf_core", sim="nvc", generics={"g_FAIL": "0"})
    assert spec.tb == "tb_tbf_core" and spec.format == "human"


def test_add_run_args_mixin():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers()
    run = sub.add_parser("run")
    add_run_args(run)
    args = parser.parse_args(["run", "tb_core", "--sim", "nvc", "-g", "g_A=1", "--format", "json"])
    assert args.tb == "tb_core"
    assert args.sim == "nvc"
    assert args.generic == ["g_A=1"]
    assert args.format == "json"


def test_move_aside(tmp_path):
    path = tmp_path / "keep.txt"
    path.write_text("a", encoding="utf-8")
    move_aside(path)
    assert not path.exists()
    asides = list(tmp_path.glob("keep.txt.aside-*"))
    assert len(asides) == 1
    assert asides[0].read_text(encoding="utf-8") == "a"
    move_aside(path)  # missing path is a no-op


def test_read_verdict_pass_fail_invalid(tmp_path):
    work = tmp_path / "run"
    work.mkdir()
    missing = read_verdict(work)
    assert missing["status"] == "INVALID"
    (work / "tbf_summary.json").write_text(
        json.dumps({"totals": {"tests": 1, "checks": 2, "failures": 0}}),
        encoding="utf-8",
    )
    ok = read_verdict(work)
    assert ok["status"] == "PASS" and ok["failures"] == 0
    (work / "tbf_summary.json").write_text(
        json.dumps({"totals": {"tests": 1, "checks": 2, "failures": 3}}),
        encoding="utf-8",
    )
    bad = read_verdict(work)
    assert bad["status"] == "FAIL" and bad["failures"] == 3
    empty = tmp_path / "empty"
    empty.mkdir()
    assert read_verdict(empty, "tbf: PASS tb_x sim=nvc")["status"] == "PASS"
    assert read_verdict(empty, "tbf: FAIL tb_x sim=nvc")["status"] == "FAIL"


def test_repo_root_matches_cli():
    assert repo_root() == cli_repo_root()
    assert (tbf_lib_dir() / "src" / "manifest.txt").is_file()


def test_main_does_not_chdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    marker = Path.cwd()
    assert main(["sims"]) == 0
    assert Path.cwd() == marker == tmp_path


def test_add_run_args_accepts_deprecated_tb_flag():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    run = sub.add_parser("run")
    add_run_args(run)
    args = parser.parse_args(["run", "--tb", "tb_core", "--sim", "nvc"])
    resolve_tb(args)
    assert args.tb == "tb_core"


def test_resolve_tb_and_out(capsys):
    args = argparse.Namespace(tb=None, tb_flag="tb_x", out=None, outdir="build/out")
    resolve_tb(args)
    resolve_out(args)
    assert args.tb == "tb_x"
    assert args.out == "build/out" and args.outdir == "build/out"
    err = capsys.readouterr().err
    assert "deprecated" in err and "--tb" in err and "--outdir" in err

    clash = argparse.Namespace(tb="a", tb_flag="b")
    with pytest.raises(SystemExit, match="not both"):
        resolve_tb(clash)


def test_emit_format_json_and_llm(capsys):
    data = {"status": "FAIL", "tb": "tb_x", "detail": "x"}
    lines = [f"line {i}" for i in range(20)]
    emit_format("json", lines, data)
    out = capsys.readouterr().out
    parsed = json.loads(out)
    assert parsed["status"] == "FAIL" and parsed["tb"] == "tb_x"
    emit_format("llm", lines, data)
    llm = capsys.readouterr().out.strip().splitlines()
    assert len(llm) == 15
    assert llm[0] == "line 0"
