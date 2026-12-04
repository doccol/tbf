"""Backward-compatible CLI aliases and --format json/llm schemas."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import json
import os
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import require_files
from tbf._common import resolve_out, resolve_tb
from tbf.cli import build_parser, main
from tbf_flow.cli import load_spec
from tbf_flow.flow import Flow, flow, materialize

ROOT = repo_root()


def _parse(argv: list[str]):
    args = build_parser().parse_args(argv)
    resolve_tb(args)
    resolve_out(args)
    return args


def _tbf(argv: list[str], monkeypatch=None, cwd: Path | None = None):
    from io import StringIO

    old_cwd = Path.cwd()
    if cwd is not None:
        os.chdir(cwd)
    stdout, stderr = StringIO(), StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    try:
        sys.stdout, sys.stderr = stdout, stderr
        rc = main(argv)
    except SystemExit as exc:
        rc = int(exc.code) if isinstance(exc.code, int) else 2
    finally:
        sys.stdout, sys.stderr = old_out, old_err
        if cwd is not None:
            os.chdir(old_cwd)
    return rc, stdout.getvalue(), stderr.getvalue()


def test_old_verbs_are_aliases_of_new_forms():
    mapping = {
        "sims": "env",
        "cache": "env",
        "new": "gen",
        "riggen": "gen",
        "meta": "gen",
        "shrink": "verify",
        "fuzz": "verify",
        "fault": "verify",
        "mutate": "verify",
    }
    parser = build_parser()
    # Help lists both the 8 verbs and the aliases.
    text = parser.format_help()
    for verb in ("run", "flow", "daemon", "gen", "verify", "configs", "cosim", "env"):
        assert verb in text
    for old in mapping:
        assert old in text
    helps = {
        action.dest: action.help
        for action in parser._subparsers._group_actions[0]._choices_actions  # noqa: SLF001
    }
    for old in mapping:
        assert "deprecated" in (helps.get(old) or "")


def test_sims_and_cache_alias_stdout_matches_env(capsys):
    rc_new, out_new, err_new = _tbf(["env", "sims"])
    rc_old, out_old, err_old = _tbf(["sims"])
    assert rc_new == 0 and rc_old == 0
    assert out_new == out_old
    assert err_new == ""
    assert "tbf sims is deprecated" in err_old
    assert "tbf env sims" in err_old

    rc_new, out_new, err_new = _tbf(["env", "cache"])
    rc_old, out_old, err_old = _tbf(["cache"])
    assert rc_new == 0 and rc_old == 0
    assert out_new == out_old
    assert err_new == ""
    assert "tbf cache is deprecated" in err_old


def test_gen_aliases_parse_old_flags():
    args = _parse(["new", "dut.vhd", "--out", "build/tb"])
    assert args.dut.endswith("dut.vhd")
    assert args.out.endswith("build/tb")
    args = _parse(["gen", "tb", "dut.vhd", "-o", "build/tb"])
    assert args.out.endswith("build/tb")

    args = _parse(["riggen", "rig.yaml", "-o", "tb.vhd"])
    assert args.yaml.endswith("rig.yaml")
    assert (args.out or args.o) == "tb.vhd" or str(args.out).endswith("tb.vhd")
    args = _parse(["gen", "rig", "rig.yaml", "--out", "tb.vhd"])
    assert str(args.out).endswith("tb.vhd")

    args = _parse(["meta", "map.regs.yaml", "--outdir", "build/regs"])
    assert str(args.outdir).endswith("build/regs")
    args = _parse(["gen", "regs", "map.regs.yaml", "--out", "build/regs"])
    assert str(args.out).endswith("build/regs")


def test_verify_aliases_accept_old_tb_flag(capsys):
    for old, new in (
        (["shrink", "--tb", "tb_x", "--sim", "nvc", "--script", "fail.script"],
         ["verify", "shrink", "tb_x", "--sim", "nvc", "--script", "fail.script"]),
        (["fuzz", "--tb", "tb_x", "--sim", "nvc", "--script", "seed.script"],
         ["verify", "fuzz", "tb_x", "--sim", "nvc", "--script", "seed.script"]),
        (["fault", "--tb", "tb_x", "--sim", "fork", "--signal", "q"],
         ["verify", "fault", "tb_x", "--sim", "fork", "--signal", "q"]),
        (["mutate", "--tb", "tb_x", "--sim", "nvc", "--dut", "toy.vhd"],
         ["verify", "fault", "tb_x", "--sim", "nvc", "--mutate", "--dut", "toy.vhd"]),
    ):
        old_args = _parse(old)
        new_args = _parse(new)
        assert old_args.tb == "tb_x" and new_args.tb == "tb_x"
        assert old_args.sim == new_args.sim
    err = capsys.readouterr().err
    assert "--tb is deprecated" in err

    mutate = _parse(["mutate", "--tb", "tb_x", "--sim", "nvc"])
    assert mutate.mutate is True
    capsys.readouterr()


def test_run_positional_tb_does_not_warn(capsys):
    args = _parse(["run", "tb_tbf_core", "--sim", "nvc", "--format", "json"])
    assert args.tb == "tb_tbf_core"
    assert args.format == "json"
    assert capsys.readouterr().err == ""


def test_outdir_and_tb_flag_warnings(capsys):
    _parse(["verify", "shrink", "--tb", "tb_x", "--sim", "nvc", "--script", "s", "--outdir", "out"])
    err = capsys.readouterr().err
    assert "--tb is deprecated" in err
    assert "--outdir is deprecated" in err


def test_verify_formal_and_alias_parse(tmp_path: Path):
    from tbf.formal import cmd_formal

    args = _parse(
        [
            "verify",
            "formal",
            "proof.sby",
            "--depth",
            "8",
            "--timeout",
            "3",
            "--dut-entity",
            "byte_fifo",
            "--dut-file",
            "dut.vhd",
            "--formal-vhd",
            "props.vhd",
            "--run-sby",
            "-o",
            "cex-out",
        ]
    )
    alias = _parse(["formal", "--export-sim", "trace.yw", "-o", "cex"])
    assert args.func is cmd_formal
    assert alias.func is cmd_formal
    assert args.path.endswith("proof.sby")
    assert args.depth == 8 and args.timeout == 3 and args.run_sby is True
    assert args.dut_entity == "byte_fifo"
    assert args.dut_files and args.dut_files[0].endswith("dut.vhd")
    assert args.formal_vhd.endswith("props.vhd")
    assert str(args.out).endswith("cex-out")
    assert alias.export_sim.endswith("trace.yw")
    assert str(alias.out).endswith("cex")
    assert alias.path is None

    yw = tmp_path / "trace.yw"
    yw.write_text(
        json.dumps(
            {
                "clocks": ["clk"],
                "signals": [
                    {"path": ["clk"], "width": 1},
                    {"path": ["en"], "width": 1},
                ],
                "steps": ["10", "00"],
                "failed_assert": "a_hold",
                "fail_step": 1,
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    rc, text, err = _tbf(
        ["formal", "--export-sim", str(yw), "-o", str(out), "--format", "json"]
    )
    assert rc == 1
    assert "deprecat" not in err.lower()
    data = json.loads(text)
    assert data["status"] == "exported"
    assert data["script"]
    assert Path(data["script"]).is_file()
    assert data["failed_assert"] == "a_hold"

    rc, text, err = _tbf(
        ["verify", "formal", "--export-sim", str(yw), "-o", str(out / "llm"), "--format", "llm"]
    )
    assert rc == 1
    assert "deprecat" not in err.lower()
    assert 1 <= len(text.strip().splitlines()) <= 15
    assert "exported" in text


def test_verify_whatif_and_alias_parse(monkeypatch):
    from tbf.whatif import WhatIfResult, cmd_whatif

    args = _parse(
        ["verify", "whatif", "tb_x", "--sim", "nvc", "--signal", "en", "--window-ns", "500"]
    )
    alias = _parse(["whatif", "tb_x", "--sim", "nvc"])
    assert args.tb == "tb_x" and alias.tb == "tb_x"
    assert args.sim == "nvc" and alias.sim == "nvc"
    assert args.signal == ["en"]
    assert args.window_ns == 500
    assert args.func.__name__ == "cmd_whatif"
    assert alias.func.__name__ == "cmd_whatif"
    assert args.func.__closure__[0].cell_contents is cmd_whatif
    assert alias.func.__closure__[0].cell_contents is cmd_whatif

    proven = WhatIfResult(
        proven=True,
        trigger="en",
        kind="sa1",
        fail_ns=40,
        window_ns=1000,
        line="PROVEN TRIGGER: forcing en=1 @40ns flips FAIL->PASS",
        suspects=["en"],
        interventions=[],
        mode="elab-cache",
    )
    monkeypatch.setattr("tbf.whatif.run_whatif", lambda *a, **k: proven)
    rc, out, err = _tbf(["whatif", "tb_x", "--sim", "nvc"])
    assert rc == 0
    assert "PROVEN TRIGGER" in out
    assert "deprecat" not in err.lower()


def test_env_json_and_llm_schemas():
    rc, out, err = _tbf(["env", "sims", "--format", "json"])
    assert rc == 0 and err == ""
    data = json.loads(out)
    for name in ("ghdl", "nvc", "fork", "questa"):
        assert name in data
        assert "available" in data[name] and "binary" in data[name]

    rc, out, err = _tbf(["env", "doctor", "--format", "json"])
    assert rc == 0 and err == ""
    data = json.loads(out)
    assert "sims" in data and "repo" in data and "TBF_FORK_NVC" in data
    assert set(data["sims"]) >= {"ghdl", "nvc", "fork", "questa"}

    rc, out, err = _tbf(["env", "sources", "--hal", "portable", "--format", "json"])
    assert rc == 0 and err == ""
    data = json.loads(out)
    assert data["hal"] == "portable"
    assert any(str(s).endswith("tbf_pkg.vhd") for s in data["sources"])
    hal_bodies = [s for s in data["sources"] if "hal" in str(s) and str(s).endswith("_body.vhd")]
    assert len(hal_bodies) == 1
    assert "portable" in str(hal_bodies[0])

    rc, out, err = _tbf(["env", "sims", "--format", "llm"])
    assert rc == 0 and err == ""
    assert 1 <= len(out.strip().splitlines()) <= 15


def test_verify_format_flags_exist():
    for argv in (
        ["verify", "shrink", "tb_x", "--sim", "nvc", "--script", "s", "--format", "json"],
        ["verify", "fuzz", "tb_x", "--sim", "nvc", "--script", "s", "--format", "llm"],
        ["verify", "fault", "tb_x", "--sim", "fork", "--format", "json"],
        ["verify", "metamorphic", "tb_x", "--law", "dirty-reset", "--format", "json"],
        ["flow", "spec.yaml", "--sim", "nvc", "--tb", "tb_x", "--format", "json"],
    ):
        args = _parse(argv)
        assert args.format in {"json", "llm"}


def test_tbf_flow_load_spec_yaml_and_py(tmp_path: Path):
    table = tmp_path / "flows.yaml"
    table.write_text(
        "tb: tb_tbf_rig\n"
        "flows:\n"
        "  - name: boot\n"
        "    steps:\n"
        "      - step: reset\n"
        "        run: 20\n",
        encoding="utf-8",
    )
    flows, tb = load_spec(table)
    assert tb == "tb_tbf_rig"
    assert len(flows) == 1
    assert flows[0].name == "boot"

    py = tmp_path / "flows.py"
    py.write_text(
        "from tbf_flow.flow import flow\n"
        "TB = 'tb_tbf_rig'\n"
        "@flow('ping')\n"
        "def ping(rig):\n"
        "    with rig.step('reset'):\n"
        "        rig.run(20)\n",
        encoding="utf-8",
    )
    flows, tb = load_spec(py)
    assert tb == "tb_tbf_rig"
    assert [item().name if callable(item) else item.name for item in flows] == ["ping"]


def test_load_spec_make_flows_dict_returns_callables(tmp_path: Path):
    """make_flows() / FLOWS may be a name->flow dict; list(dict) is the keys.

    Fail-before (Windows HIL, 2026-11-30 14:30 CET):
    ``tbf flow eth_flows.py --board 192.168.1.50`` raised
    ``TypeError: 'str' object is not callable`` in materialize().
    Evidence: fpga-runs/tbf-n5/evidence/hw/eth_flows.err.txt.
    """
    py = tmp_path / "dict_flows.py"
    py.write_text(
        "from tbf_flow.flow import flow\n"
        "TB = 'tb_tbf_rig'\n"
        "@flow('alpha')\n"
        "def alpha(rig):\n"
        "    with rig.step('reset'):\n"
        "        rig.run(20)\n"
        "@flow('beta')\n"
        "def beta(rig):\n"
        "    with rig.step('go'):\n"
        "        rig.run(20)\n"
        "def make_flows():\n"
        "    return {'alpha': alpha, 'beta': beta}\n",
        encoding="utf-8",
    )
    flows, tb = load_spec(py)
    assert tb == "tb_tbf_rig"
    assert all(not isinstance(item, str) for item in flows)
    assert [materialize(item).name for item in flows] == ["alpha", "beta"]

    flows_only = tmp_path / "flows_attr.py"
    flows_only.write_text(
        "from tbf_flow.flow import flow\n"
        "@flow('only')\n"
        "def only(rig):\n"
        "    with rig.step('reset'):\n"
        "        rig.run(20)\n"
        "FLOWS = {'only': only}\n",
        encoding="utf-8",
    )
    flows, tb = load_spec(flows_only)
    assert tb is None
    assert [materialize(item).name for item in flows] == ["only"]


def test_load_spec_reads_de10_eth_flows() -> None:
    """Host eth_flows.py is optional in a minimal tree and required when present."""
    real = ROOT / "projects" / "de10_eth" / "tbf" / "eth_flows.py"
    require_files(real)
    flows, _tb = load_spec(real)
    names = [materialize(item).name for item in flows]
    assert "arp_reply" in names and "udp_echo" in names
    assert "chk_ids" not in names


def _fake_board_results(rows):
    from tbf_flow.runner import FlowResult

    def fake_run(flows, peer, **kwargs):
        return [
            FlowResult(name=name, status=status, fail_line=fail_line)
            for name, status, fail_line in rows
        ]

    return fake_run


def test_flow_cli_pass_and_skip_exits_zero(tmp_path: Path, monkeypatch):
    """SKIP is not a failure. A board run with only PASS and SKIP must exit 0.

    Fail-before (Windows HIL at c1c0a07, 2026-11-30 14:37 CET): eth_flows.py
    over the DE10-Lite produced 4 PASS + 7 designed SKIP, JSON failed=7,
    and ``tbf flow`` exited 1 (HW_EXIT=1). Evidence:
    fpga-runs/tbf-n5/evidence/fail-before-skip-exit-eth_flows.txt and
    evidence/hw/eth_flows-c1c0a07.json.
    """
    py = tmp_path / "skip_flows.py"
    py.write_text(
        "from tbf_flow.flow import flow\n"
        "@flow('ok')\n"
        "def ok(rig):\n"
        "    pass\n"
        "@flow('raw')\n"
        "def raw(rig):\n"
        "    pass\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "tbf_flow.board.run_board_flows",
        _fake_board_results(
            [
                ("ok", "PASS", None),
                ("raw", "SKIP", "TBF SKIP: raw frame"),
            ]
        ),
    )
    rc, out, err = _tbf(
        ["flow", str(py), "--board", "127.0.0.1", "--bind", "127.0.0.1", "--format", "json"]
    )
    assert rc == 0, out + err
    data = json.loads(out)
    assert data["failed"] == 0
    assert data.get("skipped") == 1
    assert [row["status"] for row in data["results"]] == ["PASS", "SKIP"]


def test_flow_cli_fail_and_leak_still_exit_one(tmp_path: Path, monkeypatch):
    """FAIL and LEAK still fail the process after SKIP is ignored."""
    py = tmp_path / "fail_flows.py"
    py.write_text(
        "from tbf_flow.flow import flow\n"
        "@flow('ok')\n"
        "def ok(rig):\n"
        "    pass\n"
        "@flow('bad')\n"
        "def bad(rig):\n"
        "    pass\n"
        "@flow('leak')\n"
        "def leak(rig):\n"
        "    pass\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "tbf_flow.board.run_board_flows",
        _fake_board_results(
            [
                ("ok", "PASS", None),
                ("bad", "FAIL", "TBF FAIL"),
                ("leak", "LEAK", "state leak"),
            ]
        ),
    )
    rc, out, err = _tbf(
        ["flow", str(py), "--board", "127.0.0.1", "--bind", "127.0.0.1", "--format", "json"]
    )
    assert rc == 1, out + err
    data = json.loads(out)
    assert data["failed"] == 2
    assert data.get("skipped", 0) == 0


def test_flow_rejects_rig_yaml(tmp_path: Path):
    rig = tmp_path / "rig.yaml"
    rig.write_text(
        "rig: tb_tmp\n"
        "dut:\n  entity: toy\n  files: [toy.vhd]\n"
        "clocks:\n  clk: {period_ns: 20}\n"
        "signals: {}\n"
        "map:\n  clk: clk\n"
        "endpoints: {}\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="rig YAML"):
        load_spec(rig)


def test_tbf_cosim_run_entry_still_present():
    from tbf_cosim.__main__ import main as cosim_main

    with pytest.raises(SystemExit):
        # --help exits 0
        try:
            rc = cosim_main(["--help"])
        except SystemExit as exc:
            assert exc.code in (0, None)
            raise
    # Parser still has run/serve/sims.
    import argparse
    from tbf_cosim import __main__ as mod
    # A run argv missing --top must still be a tbf_cosim parse error, not tbf flow.
    with pytest.raises(SystemExit):
        cosim_main(["run", "--sim", "nvc"])
