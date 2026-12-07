"""stdio MCP server: path confinement and argv shape, no live simulator."""

from __future__ import annotations

import json
import re
from io import StringIO
from pathlib import Path

import pytest

from tbf.mcp_server import TOOLS, ArgError, Server, confine, main


_TOOL_COUNT_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "twenty-one": 21, "twenty-two": 22,
    "twenty-three": 23, "twenty-four": 24, "twenty-five": 25,
}


def test_module_docstring_tool_count_matches_tools() -> None:
    import tbf.mcp_server as mcp

    match = re.search(r"Fixed allow-list of ([A-Za-z0-9-]+) tools", mcp.__doc__ or "")
    assert match, mcp.__doc__
    token = match.group(1).lower()
    if token.isdigit():
        count = int(token)
    else:
        assert token in _TOOL_COUNT_WORDS, token
        count = _TOOL_COUNT_WORDS[token]
    assert count == len(mcp.TOOLS)


def test_confine_rejects_escape(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(ArgError):
        confine(root.resolve(), "../outside")
    with pytest.raises(ArgError):
        confine(root.resolve(), str(outside))
    with pytest.raises(ArgError):
        confine(root.resolve(), "-flag")
    nested = root / "subdir"
    nested.mkdir()
    target = nested / "file"
    target.write_text("x", encoding="utf-8")
    got = Path(confine(root.resolve(), "subdir/file"))
    assert got.is_file()
    assert got.is_relative_to(root.resolve())


def _read_lines(buf: StringIO) -> list[dict]:
    return [json.loads(line) for line in buf.getvalue().splitlines() if line.strip()]


def test_list_tools_and_initialize(tmp_path: Path, capsys) -> None:
    out = StringIO()
    server = Server(tmp_path, out=out, inp=StringIO())
    server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}})
    server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    messages = _read_lines(out)
    assert messages[0]["result"]["protocolVersion"] == "2024-11-05"
    names = [tool["name"] for tool in messages[1]["result"]["tools"]]
    assert names == [
        "tbf_run",
        "tbf_whatif",
        "tbf_shrink",
        "tbf_metamorphic",
        "tbf_fault",
        "tbf_adequacy",
        "tbf_discover",
        "tbf_doctor",
        "tbf_cover",
        "tbf_probe",
        "tbf_cdc",
        "tbf_chaos",
        "tbf_fuzz",
        "tbf_rewind",
        "tbf_slice",
        "tbf_fix",
        "tbf_formal",
        "tbf_eq",
        "tbf_signoff",
    ]
    assert set(TOOLS) == set(names)
    for tool in messages[1]["result"]["tools"]:
        assert "inputSchema" in tool
    rc = main(["--list-tools", "--root", str(tmp_path)])
    printed = capsys.readouterr().out.strip().splitlines()
    assert rc == 0
    assert printed == names


def test_tools_call_rejects_path_outside_root(tmp_path: Path, monkeypatch) -> None:
    spawned: list = []

    def boom(*_a, **_k):
        spawned.append(True)
        raise AssertionError("simulator must not start")

    monkeypatch.setattr("tbf.mcp_server.subprocess.run", boom)
    out = StringIO()
    server = Server(tmp_path, out=out, inp=StringIO())
    outside = tmp_path.parent / "not-in-root"
    server.handle(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "tbf_whatif",
                "arguments": {"tb": "tb_demo", "sim": "ghdl", "dut": str(outside / "dut.vhd")},
            },
        }
    )
    server.handle(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "tbf_run",
                "arguments": {"tb": "tb_demo", "sim": "ghdl", "workdir": str(outside)},
            },
        }
    )
    messages = _read_lines(out)
    assert spawned == []
    for msg in messages:
        assert "error" in msg
        assert msg["error"]["code"] == -32602
        assert "root" in msg["error"]["message"]


def test_build_argv_tbf_run_uses_format_llm(tmp_path: Path, monkeypatch) -> None:
    recorded: list[list[str]] = []

    class Done:
        returncode = 0
        stdout = "PASS tb_demo\n"
        stderr = ""

    def fake_run(argv, **kwargs):
        recorded.append(list(argv))
        assert kwargs["cwd"] == str(tmp_path.resolve())
        return Done()

    monkeypatch.setattr("tbf.mcp_server.subprocess.run", fake_run)
    out = StringIO()
    server = Server(tmp_path, out=out, inp=StringIO())
    server.handle(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "tbf_run", "arguments": {"tb": "tb_demo", "sim": "fork"}},
        }
    )
    assert recorded, "tools/call did not spawn"
    argv = recorded[0]
    assert argv[1:4] == ["-m", "tbf", "run"]
    assert "--format" in argv and argv[argv.index("--format") + 1] == "llm"
    workdir = argv[argv.index("--workdir") + 1]
    assert Path(workdir).is_relative_to(tmp_path.resolve() / "build" / "mcp")
    msg = _read_lines(out)[0]
    assert msg["result"]["isError"] is False
    assert "PASS tb_demo" in msg["result"]["content"][0]["text"]


def test_build_argv_tbf_adequacy_confines_dut(tmp_path: Path, monkeypatch) -> None:
    """tbf_adequacy maps to verify fault --campaign; a DUT outside --root never spawns."""
    recorded: list[list[str]] = []

    class Done:
        returncode = 0
        stdout = "tbf: adequacy agree=1/1\n"
        stderr = ""

    def fake_run(argv, **kwargs):
        recorded.append(list(argv))
        return Done()

    monkeypatch.setattr("tbf.mcp_server.subprocess.run", fake_run)
    dut = tmp_path / "dut.vhd"
    dut.write_text("entity d is end entity;\n", encoding="utf-8")
    out = StringIO()
    server = Server(tmp_path, out=out, inp=StringIO())
    server.handle(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "tbf_adequacy",
                "arguments": {
                    "tb": "tb_demo",
                    "sim": "ghdl",
                    "dut": "dut.vhd",
                    "with_tb": ["tb_other"],
                    "sims": "ghdl,nvc",
                    "ops": "rel,stuck",
                    "budget": 4,
                },
            },
        }
    )
    assert recorded, "tools/call did not spawn"
    argv = recorded[0]
    assert argv[1:6] == ["-m", "tbf", "verify", "fault", "tb_demo"]
    assert "--campaign" in argv
    assert argv[argv.index("--dut") + 1] == str(dut.resolve())
    assert argv[argv.index("--with-tb") + 1] == "tb_other"
    assert argv[argv.index("--sims") + 1] == "ghdl,nvc"
    assert argv[argv.index("--budget") + 1] == "4"
    outside = tmp_path.parent / "elsewhere.vhd"
    server.handle(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "tbf_adequacy", "arguments": {"tb": "tb_demo", "sim": "ghdl", "dut": str(outside)}},
        }
    )
    server.handle(
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {"name": "tbf_adequacy", "arguments": {"tb": "tb_demo", "sim": "ghdl", "dut": "dut.vhd", "sims": "ghdl;rm"}},
        }
    )
    assert len(recorded) == 1
    errors = [msg for msg in _read_lines(out) if "error" in msg]
    assert len(errors) == 2


def test_mcp_v2_tools_and_confinement(tmp_path: Path, monkeypatch) -> None:
    recorded: list[list[str]] = []

    class Done:
        returncode = 0
        stdout = "{}\n"
        stderr = ""

    def fake_run(argv, **kwargs):
        recorded.append(list(argv))
        assert kwargs["cwd"] == str(tmp_path.resolve())
        return Done()

    monkeypatch.setattr("tbf.mcp_server.subprocess.run", fake_run)
    db = tmp_path / "run_a.ncdb"
    db.write_text("db", encoding="utf-8")

    out = StringIO()
    server = Server(tmp_path, out=out, inp=StringIO())
    calls = [
        {"name": "tbf_doctor", "arguments": {}},
        {"name": "tbf_discover", "arguments": {"pattern": "tb_*"}},
        {
            "name": "tbf_run",
            "arguments": {
                "tb": "tb_demo",
                "sim": "forkline",
                "filter": "smoke*",
                "isolate_tests": True,
                "timeout": 45,
                "cover": True,
                "cobertura": "out/cov.xml",
            },
        },
        {
            "name": "tbf_cover",
            "arguments": {
                "merge": ["run_a.ncdb"],
                "sim": "forkline",
                "out": "out/merged.fcov.json",
                "cobertura": "out/merged.xml",
            },
        },
        {
            "name": "tbf_probe",
            "arguments": {
                "tb": "tb_demo",
                "action": "why",
                "sim": "nvc",
                "sig": "top.u_dut.q",
                "time": "120ns",
            },
        },
    ]
    for idx, params in enumerate(calls, start=10):
        server.handle({"jsonrpc": "2.0", "id": idx, "method": "tools/call", "params": params})

    assert len(recorded) == 5
    doc_argv, disc_argv, run_argv, cov_argv, probe_argv = recorded
    assert doc_argv[1:] == ["-m", "tbf", "env", "doctor", "--format", "json"]
    assert disc_argv[1:] == ["-m", "tbf", "run", "tb_*", "--discover", "--list", "--format", "json"]
    assert "--sim" in run_argv and run_argv[run_argv.index("--sim") + 1] == "forkline"
    assert "-k" in run_argv and run_argv[run_argv.index("-k") + 1] == "smoke*"
    assert "--isolate-tests" in run_argv
    assert "--timeout" in run_argv and run_argv[run_argv.index("--timeout") + 1] == "45"
    assert "--cover" in run_argv and "--cobertura" in run_argv
    assert cov_argv[1:6] == ["-m", "tbf", "verify", "cover", "--sim"]
    assert "--merge" in cov_argv and str(db.resolve()) in cov_argv
    assert "--cobertura" in cov_argv
    assert probe_argv[1:7] == ["-m", "tbf", "verify", "probe", "tb_demo", "--action"]
    assert probe_argv[probe_argv.index("--sig") + 1] == "top.u_dut.q"
    assert probe_argv[probe_argv.index("--time") + 1] == "120ns"

    outside = tmp_path.parent / "escape"
    bad_calls = [
        {"name": "tbf_discover", "arguments": {"pattern": "-bad"}},
        {"name": "tbf_cover", "arguments": {"merge": [str(outside / "x.ncdb")]}},
        {"name": "tbf_probe", "arguments": {"tb": "tb_demo", "sig": "-flag"}},
        {"name": "tbf_probe", "arguments": {"tb": "tb_demo", "time": "not-a-time"}},
    ]
    err_out = StringIO()
    err_srv = Server(tmp_path, out=err_out, inp=StringIO())
    for idx, params in enumerate(bad_calls, start=20):
        err_srv.handle({"jsonrpc": "2.0", "id": idx, "method": "tools/call", "params": params})
    assert len(recorded) == 5
    assert all("error" in msg and msg["error"]["code"] == -32602 for msg in _read_lines(err_out))


def test_mcp_hardening_minitems_flags_symlinks_and_cover_workdir(tmp_path: Path, monkeypatch) -> None:
    recorded: list[list[str]] = []

    class Done:
        returncode = 0
        stdout = "{}\n"
        stderr = ""

    monkeypatch.setattr("tbf.mcp_server.subprocess.run", lambda argv, **_kw: (recorded.append(list(argv)), Done())[1])
    root = tmp_path / "proj"
    root.mkdir()
    outside = tmp_path / "outside.vhd"
    outside.write_text("-- secret\n", encoding="utf-8")
    escape_link = root / "link.vhd"
    escape_link.symlink_to(outside)

    with pytest.raises(ArgError):
        confine(root.resolve(), "link.vhd")

    db = root / "a.ncdb"
    db.write_text("db", encoding="utf-8")

    out = StringIO()
    srv = Server(root, out=out, inp=StringIO())
    srv.handle({"jsonrpc": "2.0", "id": 30, "method": "tools/call", "params": {"name": "tbf_cover", "arguments": {"merge": []}}})
    srv.handle({"jsonrpc": "2.0", "id": 31, "method": "tools/call", "params": {"name": "tbf_run", "arguments": {"tb": "tb_a", "sim": "nvc", "filter": "-bad"}}})
    srv.handle({"jsonrpc": "2.0", "id": 32, "method": "tools/call", "params": {"name": "tbf_whatif", "arguments": {"tb": "tb_a", "sim": "nvc", "kinds": "--bad"}}})
    srv.handle({"jsonrpc": "2.0", "id": 33, "method": "tools/call", "params": {"name": "tbf_cover", "arguments": {"merge": ["a.ncdb"]}}})

    msgs = _read_lines(out)
    assert msgs[0]["error"]["code"] == -32602 and "too few items" in msgs[0]["error"]["message"]
    assert msgs[1]["error"]["code"] == -32602
    assert msgs[2]["error"]["code"] == -32602
    assert msgs[3]["result"]["isError"] is False
    assert not (root / "build" / "mcp" / "cover").exists()


def test_mcp_forkline_phase4_cdc_chaos_and_fault_options(tmp_path: Path, monkeypatch) -> None:
    recorded: list[list[str]] = []

    class Done:
        returncode = 0
        stdout = "{}\n"
        stderr = ""

    monkeypatch.setattr("tbf.mcp_server.subprocess.run", lambda argv, **_kw: (recorded.append(list(argv)), Done())[1])
    root = tmp_path / "proj"
    root.mkdir()
    rtl = root / "dut.vhd"
    rtl.write_text("entity dut is end entity;\n", encoding="utf-8")
    sdc = root / "clocks.sdc"
    sdc.write_text("create_clock -period 10 [get_ports clk]\n", encoding="utf-8")
    outside = tmp_path / "outside.sdc"
    outside.write_text("secret\n", encoding="utf-8")

    out = StringIO()
    srv = Server(root, out=out, inp=StringIO())
    calls = [
        {
            "name": "tbf_cdc",
            "arguments": {
                "tb": "dut",
                "src": ["dut.vhd"],
                "sdc": "clocks.sdc",
                "related_clocks": ["clk_a,clk_b"],
                "waive": ["sync_ff"],
                "async_inputs": True,
            },
        },
        {
            "name": "tbf_chaos",
            "arguments": {
                "tb": "tb_dut",
                "src": ["dut.vhd"],
                "scope": "dut.u_core",
                "at": "20ns",
                "stop_time": "5us",
                "xprop": False,
                "rdw": True,
                "seeds": 4,
            },
        },
        {
            "name": "tbf_fault",
            "arguments": {
                "tb": "tb_dut",
                "sim": "forkline",
                "model": "sa0",
                "scope": "tb_dut.u_dut",
                "at": "30ns",
                "coi_prune": False,
            },
        },
        {
            "name": "tbf_adequacy",
            "arguments": {
                "tb": "tb_dut",
                "sim": "forkline",
                "dut": "dut.vhd",
                "sims": "nvc,forkline",
            },
        },
    ]
    for idx, params in enumerate(calls, start=40):
        srv.handle({"jsonrpc": "2.0", "id": idx, "method": "tools/call", "params": params})

    assert len(recorded) == 4
    cdc_argv, chaos_argv, fault_argv, adeq_argv = recorded
    assert cdc_argv[1:6] == ["-m", "tbf", "verify", "cdc", "dut"]
    assert "--sim" in cdc_argv and cdc_argv[cdc_argv.index("--sim") + 1] == "forkline"
    assert cdc_argv[cdc_argv.index("--sdc") + 1] == str(sdc.resolve())
    assert cdc_argv[cdc_argv.index("--related-clocks") + 1] == "clk_a,clk_b"
    assert "--async-inputs" in cdc_argv

    assert chaos_argv[1:6] == ["-m", "tbf", "verify", "chaos", "tb_dut"]
    assert chaos_argv[chaos_argv.index("--scope") + 1] == "dut.u_core"
    assert chaos_argv[chaos_argv.index("--at") + 1] == "20ns"
    assert chaos_argv[chaos_argv.index("--stop-time") + 1] == "5us"
    assert "--no-xprop" in chaos_argv
    assert "--rdw" in chaos_argv
    assert chaos_argv[chaos_argv.index("--seeds") + 1] == "4"

    assert fault_argv[1:6] == ["-m", "tbf", "verify", "fault", "tb_dut"]
    assert fault_argv[fault_argv.index("--model") + 1] == "sa0"
    assert fault_argv[fault_argv.index("--scope") + 1] == "tb_dut.u_dut"
    assert "--no-coi-prune" in fault_argv
    assert adeq_argv[adeq_argv.index("--sims") + 1] == "nvc,forkline"

    bad_out = StringIO()
    bad_srv = Server(root, out=bad_out, inp=StringIO())
    for idx, params in enumerate(
        [
            {"name": "tbf_cdc", "arguments": {"tb": "dut", "sdc": str(outside)}},
            {"name": "tbf_cdc", "arguments": {"tb": "dut", "sdc": "-flag"}},
            {"name": "tbf_chaos", "arguments": {"tb": "tb_dut", "at": "bad-time"}},
            {"name": "tbf_fault", "arguments": {"tb": "tb_dut", "sim": "forkline", "model": "bad"}},
        ],
        start=50,
    ):
        bad_srv.handle({"jsonrpc": "2.0", "id": idx, "method": "tools/call", "params": params})
    assert len(recorded) == 4
    assert all("error" in msg and msg["error"]["code"] == -32602 for msg in _read_lines(bad_out))


def test_mcp_phase4b_tools_and_safety(tmp_path: Path, monkeypatch) -> None:
    recorded: list[list[str]] = []

    class Done:
        returncode = 0
        stdout = "{}\n"
        stderr = ""

    monkeypatch.setattr("tbf.mcp_server.subprocess.run", lambda argv, **_kw: (recorded.append(list(argv)), Done())[1])
    root = tmp_path / "proj"
    root.mkdir()
    rtl = root / "dut.vhd"
    rtl.write_text("entity dut is end entity;\n", encoding="utf-8")
    outside = tmp_path / "escape.vhd"
    outside.write_text("secret\n", encoding="utf-8")

    out = StringIO()
    srv = Server(root, out=out, inp=StringIO())
    calls = [
        {
            "name": "tbf_fuzz",
            "arguments": {
                "tb": "dut",
                "src": ["dut.vhd"],
                "budget": "2s",
                "iterations": 20,
                "seed": 7,
                "clock": "clk",
                "reset": "rst",
                "xguard": True,
                "emit_tb": "out/repro_tb.vhd",
                "oracle": "nvc",
            },
        },
        {
            "name": "tbf_rewind",
            "arguments": {"tb": "tb_dut", "sim": "forkline", "src": ["dut.vhd"], "stop_time": "5us"},
        },
        {
            "name": "tbf_slice",
            "arguments": {"tb": "tb_dut", "sig": "tb_dut.u_dut.q", "at": "50ns", "stop_time": "100ns", "depth": 12},
        },
        {
            "name": "tbf_fix",
            "arguments": {
                "tb": "dut",
                "src": ["dut.vhd"],
                "scope": "dut.u_core",
                "psl": True,
                "prove": True,
                "cycles": 6,
                "solver": "z3",
            },
        },
        {
            "name": "tbf_formal",
            "arguments": {
                "tb": "dut",
                "src": ["dut.vhd"],
                "psl": True,
                "prove": True,
                "cycles": 8,
                "clock": "clk",
                "solver": "z3",
                "verify_witness": True,
            },
        },
        {
            "name": "tbf_eq",
            "arguments": {
                "ref": "dut_ref",
                "impl": "dut_impl",
                "src": ["dut.vhd"],
                "cycles": 6,
                "prove": True,
                "output": ["q"],
                "clock": "clk",
                "solver": "z3",
            },
        },
        {
            "name": "tbf_adequacy",
            "arguments": {"tb": "tb_dut", "sim": "forkline", "dut": "dut.vhd", "elim_equiv": "z3"},
        },
    ]
    for idx, params in enumerate(calls, start=60):
        srv.handle({"jsonrpc": "2.0", "id": idx, "method": "tools/call", "params": params})

    assert len(recorded) == 7
    fuzz_argv, rw_argv, sl_argv, fix_argv, frm_argv, eq_argv, adeq_argv = recorded

    assert fuzz_argv[1:6] == ["-m", "tbf", "verify", "fuzz", "dut"]
    assert fuzz_argv[fuzz_argv.index("--sim") + 1] == "forkline"
    assert fuzz_argv[fuzz_argv.index("--oracle") + 1] == "nvc"
    assert Path(fuzz_argv[fuzz_argv.index("--emit-tb") + 1]) == (root / "out" / "repro_tb.vhd").resolve()

    assert rw_argv[1:6] == ["-m", "tbf", "verify", "rewind", "tb_dut"]
    assert rw_argv[rw_argv.index("--stop-time") + 1] == "5us"

    assert sl_argv[1:6] == ["-m", "tbf", "verify", "slice", "tb_dut"]
    assert sl_argv[sl_argv.index("--sig") + 1] == "tb_dut.u_dut.q"
    assert sl_argv[sl_argv.index("--depth") + 1] == "12"

    assert fix_argv[1:6] == ["-m", "tbf", "verify", "fix", "dut"]
    assert "--apply" not in fix_argv
    assert "--psl" in fix_argv and "--prove" in fix_argv
    assert fix_argv[fix_argv.index("--solver") + 1] == "z3"

    assert frm_argv[1:7] == ["-m", "tbf", "verify", "formal", "--sim", "forkline"]
    assert frm_argv[frm_argv.index("--top") + 1] == "dut"
    assert "--verify-witness" in frm_argv

    assert eq_argv[1:6] == ["-m", "tbf", "verify", "eq", "--sim"]
    assert eq_argv[eq_argv.index("--ref") + 1] == "dut_ref"
    assert eq_argv[eq_argv.index("--impl") + 1] == "dut_impl"
    assert eq_argv[eq_argv.index("--output") + 1] == "q"
    assert "dut_ref_dut_impl" in eq_argv[eq_argv.index("--workdir") + 1]

    assert adeq_argv[adeq_argv.index("--elim-equiv") + 1] == "z3"

    bad_out = StringIO()
    bad_srv = Server(root, out=bad_out, inp=StringIO())
    for idx, params in enumerate(
        [
            {"name": "tbf_fix", "arguments": {"tb": "dut", "apply": True}},
            {"name": "tbf_fuzz", "arguments": {"tb": "dut", "emit_tb": str(outside)}},
            {"name": "tbf_slice", "arguments": {"tb": "tb_dut", "sig": "-flag"}},
            {"name": "tbf_formal", "arguments": {"tb": "dut", "target": "--bad"}},
        ],
        start=70,
    ):
        bad_srv.handle({"jsonrpc": "2.0", "id": idx, "method": "tools/call", "params": params})
    assert len(recorded) == 7
    assert all("error" in msg and msg["error"]["code"] == -32602 for msg in _read_lines(bad_out))


def test_mcp_all_18_tools_roundtrip_through_cli_parser(tmp_path: Path) -> None:
    import sys
    from tbf.cli import build_parser
    from tbf.mcp_server import build_argv, confine_args, validate_args

    root = tmp_path / "proj"
    root.mkdir()
    for rel in ("dut.vhd", "clocks.sdc", "cov.ncdb", "fail.script", "sum.json"):
        (root / rel).write_text("entity dut is end entity;\n", encoding="utf-8")

    sample_args: dict[str, dict] = {
        "tbf_run": {
            "tb": "tb_dut",
            "sim": "forkline",
            "src": ["dut.vhd"],
            "generic": ["W=8"],
            "filter": "smoke*",
            "isolate_tests": True,
            "timeout": 30,
            "cover": True,
            "cobertura": "out/cov.xml",
            "triage": True,
            "format": "llm",
        },
        "tbf_whatif": {
            "tb": "tb_dut",
            "sim": "nvc",
            "summary": "sum.json",
            "signal": ["sig_q"],
            "kinds": "sa0,sa1",
            "window_ns": 500,
            "script": "fail.script",
            "dut": "dut.vhd",
        },
        "tbf_shrink": {"tb": "tb_dut", "sim": "nvc", "script": "fail.script"},
        "tbf_metamorphic": {"tb": "tb_dut", "sim": "nvc", "law": "cross-sim"},
        "tbf_fault": {
            "tb": "tb_dut",
            "sim": "forkline",
            "dut": "dut.vhd",
            "model": "sa0",
            "scope": "tb_dut.u_dut",
            "at": "50ns",
            "coi_prune": False,
        },
        "tbf_adequacy": {
            "tb": "tb_dut",
            "sim": "forkline",
            "dut": "dut.vhd",
            "with_tb": ["tb_other"],
            "sims": "nvc,forkline",
            "ops": "rel,inv",
            "budget": 5,
            "elim_equiv": "z3",
        },
        "tbf_discover": {"pattern": "tb_*"},
        "tbf_doctor": {},
        "tbf_cover": {
            "merge": ["cov.ncdb"],
            "sim": "nvc",
            "out": "out/merged.ncdb",
            "cobertura": "out/cov.xml",
            "merge_mode": "union",
        },
        "tbf_probe": {
            "tb": "tb_dut",
            "action": "why",
            "sim": "nvc",
            "src": ["dut.vhd"],
            "sig": "tb_dut.u_dut.q",
            "time": "50ns",
        },
        "tbf_cdc": {
            "tb": "dut",
            "src": ["dut.vhd"],
            "generic": ["W=8"],
            "related_clocks": ["clk_a,clk_b"],
            "sdc": "clocks.sdc",
            "waive": ["dut.u_sync/*"],
            "async_inputs": True,
        },
        "tbf_chaos": {
            "tb": "tb_dut",
            "src": ["dut.vhd"],
            "generic": ["W=8"],
            "scope": "dut.u",
            "at": "20ns",
            "stop_time": "5us",
            "xprop": False,
            "rdw": True,
            "seeds": 3,
        },
        "tbf_fuzz": {
            "tb": "dut",
            "src": ["dut.vhd"],
            "budget": "2s",
            "iterations": 10,
            "seed": 7,
            "clock": "clk",
            "reset": "rst",
            "xguard": True,
            "emit_tb": "out/repro_tb.vhd",
            "oracle": "nvc",
        },
        "tbf_rewind": {"tb": "tb_dut", "sim": "forkline", "src": ["dut.vhd"], "stop_time": "5us"},
        "tbf_slice": {
            "tb": "tb_dut",
            "src": ["dut.vhd"],
            "sig": "tb_dut.u_dut.q",
            "at": "50ns",
            "stop_time": "100ns",
            "depth": 8,
        },
        "tbf_fix": {
            "tb": "dut",
            "src": ["dut.vhd"],
            "scope": "dut.u",
            "psl": True,
            "prove": True,
            "cycles": 6,
            "solver": "z3",
        },
        "tbf_formal": {
            "tb": "dut",
            "src": ["dut.vhd"],
            "psl": True,
            "prove": True,
            "cycles": 8,
            "clock": "clk",
            "solver": "z3",
            "verify_witness": True,
        },
        "tbf_eq": {
            "ref": "dut_ref",
            "impl": "dut_impl",
            "src": ["dut.vhd"],
            "cycles": 6,
            "prove": True,
            "output": ["q"],
            "clock": "clk",
            "solver": "z3",
        },
        "tbf_signoff": {
            "tb": "tb_dut",
            "dut": "dut.vhd",
            "dut_top": "dut",
            "src": ["dut.vhd"],
            "sims": "auto",
            "stages": "default",
            "repeat": 1,
            "min_score": 80,
            "budget": 10,
            "chaos_seeds": 4,
            "rdw": True,
            "formal_cycles": 8,
            "prove": False,
            "solver": "z3",
            "related_clocks": ["clk_a,clk_b"],
            "waive": ["unsync:*"],
            "stop_time": "1us",
            "fail_fast": True,
            "require_multi_sim": False,
            "strict_stages": False,
            "format": "llm",
            "workdir": "out/signoff",
        },
    }

    assert len(TOOLS) == 19
    assert set(sample_args) == set(TOOLS)
    parser = build_parser()
    root_real = root.resolve()
    for name, raw in sample_args.items():
        schema = TOOLS[name]["inputSchema"]
        validated = validate_args(schema, raw)
        confined = confine_args(schema, validated, root_real)
        argv = build_argv(name, confined, root_real)
        assert argv[:3] == [sys.executable, "-m", "tbf"]
        ns = parser.parse_args(argv[3:])
        assert hasattr(ns, "func"), name


def test_mcp_tbf_signoff_validation_and_confinement(tmp_path: Path) -> None:
    import sys
    from tbf.mcp_server import build_argv, confine_args, validate_args

    dut = tmp_path / "dut.vhd"
    dut.write_text("entity dut is end entity;\n", encoding="utf-8")
    sdc = tmp_path / "clocks.sdc"
    sdc.write_text("create_clock -period 10 [get_ports clk]\n", encoding="utf-8")
    outside_sdc = tmp_path.parent / "outside.sdc"
    outside_sdc.write_text("create_clock -period 10 [get_ports clk]\n", encoding="utf-8")

    spec = TOOLS["tbf_signoff"]["inputSchema"]
    root_real = tmp_path.resolve()

    good = validate_args(
        spec,
        {
            "tb": "tb_dut",
            "dut": "dut.vhd",
            "sdc": "clocks.sdc",
            "stages": "run,cdc,formal",
            "stop_time": "250ns",
        },
    )
    confined = confine_args(spec, good, root_real)
    argv = build_argv("tbf_signoff", confined, root_real)
    assert argv[:5] == [sys.executable, "-m", "tbf", "verify", "signoff"]
    assert "--sdc" in argv

    esc = validate_args(spec, {"tb": "tb_dut", "sdc": str(outside_sdc)})
    with pytest.raises(ArgError):
        confine_args(spec, esc, root_real)

    with pytest.raises(ArgError):
        validate_args(spec, {"tb": "tb_dut", "stages": "run,bogus"})

    with pytest.raises(ArgError):
        validate_args(spec, {"tb": "tb_dut", "stop_time": "10xyz"})


def test_mcp_tbf_signoff_workspace_discover_and_affected_since(tmp_path: Path) -> None:
    import sys
    from tbf.cli import build_parser
    from tbf.mcp_server import build_argv, confine_args, validate_args

    spec = TOOLS["tbf_signoff"]["inputSchema"]
    root_real = tmp_path.resolve()
    parser = build_parser()

    ws_args = validate_args(
        spec,
        {
            "discover": True,
            "affected_since": "HEAD~1",
            "tag": ["smoke", "ci"],
            "include_skipped": True,
            "stages": "run,cdc",
            "format": "llm",
        },
    )
    confined = confine_args(spec, ws_args, root_real)
    argv = build_argv("tbf_signoff", confined, root_real)
    assert argv[:5] == [sys.executable, "-m", "tbf", "verify", "signoff"]
    assert "--discover" in argv
    assert "--affected-since" in argv and "HEAD~1" in argv
    assert "--tag" in argv and "smoke" in argv and "ci" in argv
    assert "--include-skipped" in argv
    ns = parser.parse_args(argv[3:])
    assert ns.discover is True
    assert ns.affected_since == "HEAD~1"
    assert ns.tags == ["smoke", "ci"]
    assert ns.include_skipped is True
    assert ns.tb is None

    glob_args = validate_args(spec, {"tb": "tb_*", "discover": True, "format": "json"})
    glob_argv = build_argv("tbf_signoff", confine_args(spec, glob_args, root_real), root_real)
    ns_glob = parser.parse_args(glob_argv[3:])
    assert ns_glob.tb == "tb_*"
    assert ns_glob.discover is True

    with pytest.raises(ArgError):
        build_argv("tbf_signoff", validate_args(spec, {"stages": "run"}), root_real)

    with pytest.raises(ArgError):
        validate_args(spec, {"discover": True, "affected_since": "--evil"})

    with pytest.raises(ArgError):
        validate_args(spec, {"discover": True, "tag": ["-bad"]})

    with pytest.raises(ArgError):
        validate_args(spec, {"tb": "--evil", "discover": True})





