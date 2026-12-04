"""Streamable rig commands and the warm tbf daemon."""

from __future__ import annotations

from tbf_cosim.sims import repo_root, tbf_lib_dir
import os
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf

REPO = repo_root()
EX = tbf_lib_dir() / "examples"


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_stream_commands_in_script_file(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} is not available")
    work = tmp_path / "w"
    proc = run_tbf(
        [
            "run",
            "tb_tbf_rig",
            "--sim",
            sim,
            "--workdir",
            str(work),
            "-g",
            f"g_SCRIPT={ (EX / 'rig_stream.script').resolve().as_posix() }",
        ]
    )
    text = proc.stdout + proc.stderr
    assert proc.returncode == 0, text
    assert "TBF FLOW s1 RESULT=PASS" in text, text
    assert "TBF CAPTURE failures=0" in text, text
    assert "TBF PY_HOOK ok" in text, text
    assert "TBF PY_HOOK bad" not in text
    cap = work / "cap.txt"
    assert cap.is_file(), text
    body = cap.read_text(encoding="utf-8")
    assert "failures=0" in body
    assert "flow=s1" in body


@pytest.mark.parametrize("sim", ["nvc"])
def test_daemon_streams_commands(sim, tmp_path):
    if not have(sim):
        pytest.skip(f"{sim} is not available")
    from tbf.daemon import run_stream

    commands = [
        "flow d1",
        "disarm guard",
        "step a",
        "cmd dev work 1",
        "wait dev 500",
        "expect_seq \"rig.step, dev.done\" 500",
        "endflow",
        "capture dcap.txt",
        "if pass py_hook daemon_ok",
        "quit",
    ]
    # Capture stdout from tbf_main
    import io
    import sys

    buf = io.StringIO()
    old = sys.stdout
    try:
        sys.stdout = buf
        rc, _ = run_stream("tb_tbf_rig", sim, commands, tmp_path / "d")
    finally:
        sys.stdout = old
    text = buf.getvalue()
    assert rc == 0, text
    assert "TBF FLOW d1 RESULT=PASS" in text, text
    assert "TBF PY_HOOK daemon_ok" in text, text
    cap = tmp_path / "d" / "dcap.txt"
    assert cap.is_file(), text


def test_daemon_cli_accepts_src_and_generics(tmp_path, monkeypatch):
    """External rigs such as tb_de10_eth_rig need --src and -g on tbf daemon."""
    from tbf.cli import main

    captured: dict = {}

    def fake_run_stream(tb, sim, commands, workdir, *, generics=None, extra_args=None):
        captured["tb"] = tb
        captured["sim"] = sim
        captured["commands"] = list(commands)
        captured["generics"] = dict(generics or {})
        captured["extra_args"] = list(extra_args or [])
        captured["workdir"] = str(workdir)
        return 0, ""

    monkeypatch.setattr("tbf.daemon.run_stream", fake_run_stream)
    script = tmp_path / "s.script"
    script.write_text("quit\n", encoding="utf-8")
    src = tmp_path / "tb_de10_eth_rig.vhd"
    src.write_text("entity tb_de10_eth_rig is end entity;\n", encoding="utf-8")
    rc = main(
        [
            "daemon",
            "tb_de10_eth_rig",
            "--sim",
            "nvc",
            "--src",
            str(src),
            "-g",
            "g_FOO=1",
            "--script",
            str(script),
            "--workdir",
            str(tmp_path / "w"),
        ]
    )
    assert rc == 0, captured
    assert captured["tb"] == "tb_de10_eth_rig"
    assert captured["generics"].get("g_FOO") == "1", captured
    joined = " ".join(captured["extra_args"])
    assert "--src" in captured["extra_args"], captured["extra_args"]
    assert src.resolve().as_posix() in joined or str(src.resolve()) in joined, captured["extra_args"]


def test_daemon_help_lists_src_and_generic():
    proc = run_tbf(["daemon", "--help"])
    assert proc.returncode == 0, proc.stderr
    assert "--src" in proc.stdout
    assert "-g" in proc.stdout
