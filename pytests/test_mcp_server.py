"""stdio MCP server: path confinement and argv shape, no live simulator."""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path

import pytest

from tbf.mcp_server import TOOLS, ArgError, Server, confine, main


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
