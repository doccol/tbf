"""Delta debugging for rig scripts. Algorithm tests need no simulator."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import sys
from pathlib import Path

import pytest

from _tbf_cli_util import have, require_files
from tbf.riggen import generate, sources
from tbf.shrink import cmd_shrink, ddmin, parse_script, shrink_script
from tbf_flow.flow import Flow
from tbf_flow.runner import parse_run
from tbf_flow.script import compile_flows

REPO = repo_root()
PROJ = REPO / "projects" / "de10_can" / "tbf"
YAML = PROJ / "rig_can.yaml"


def _flow(name: str, ops: list[tuple]) -> str:
    return compile_flows([Flow(name=name, ops=ops, steps=[])])


def test_ddmin_reduces_to_the_needed_ops():
    ops: list[tuple] = [("pad", i) for i in range(200)]
    ops[17] = ("need_a",)
    ops[181] = ("need_b",)
    calls = 0

    def interesting(candidate: list) -> bool:
        nonlocal calls
        calls += 1
        kinds = {op[0] for op in candidate}
        return "need_a" in kinds and "need_b" in kinds

    got = ddmin(ops, interesting)
    assert len(got) == 2
    assert {op[0] for op in got} == {"need_a", "need_b"}
    assert calls < 200 * 2


def test_ddmin_rejects_a_passing_input():
    with pytest.raises(ValueError):
        ddmin([("run", 1), ("run", 2)], lambda _c: False)


def test_parse_script_round_trip():
    ops = [
        ("step", "planted"),
        ("cmd", "hex10", "expect", ("0", "65535", "1000")),
        ("run", 20),
        ("wait", "all", 100000),
        ("arm", "send_latency"),
        ("disarm", "send_latency"),
        ("expect_seq", ("stb.rise", "pins.set"), 5000),
        ("expect_seq", ("only.one",), None),
    ]
    text = _flow("demo", ops)
    noisy = "# header\n\n" + text + "\n\n# tail\n"
    parsed = parse_script(noisy)
    assert len(parsed) == 1
    name, got = parsed[0]
    assert name == "demo"
    assert got == ops
    again = _flow(name, got)
    assert parse_script(again) == [(name, ops)]

    def kept(script: str) -> list[str]:
        return [ln for ln in script.splitlines() if ln.strip() and not ln.strip().startswith("#")]

    assert kept(again) == kept(noisy)


def test_parse_script_l1_streamable_ops():
    """shrink must parse blob, checkpoint, capture, py_hook, if, and quit."""
    ops = [
        ("blob", "load", "1", "frame.bin"),
        ("blob", "save", "1", "out.bin"),
        ("checkpoint", "after_reset", ()),
        ("capture", "cap.txt"),
        ("capture", None),
        ("py_hook", "on_pass", ("arg1",)),
        ("if", "pass", ("capture", "ok.txt")),
        ("if", "fail", ("py_hook", "on_fail", ())),
        ("quit",),
        ("raw", ("future_op", "a", "b")),
    ]
    text = _flow("l1", ops)
    parsed = parse_script(text)
    assert parsed[0][1] == ops
    again = _flow("l1", parsed[0][1])
    assert parse_script(again)[0][1] == ops

    # And a raw script line form, as a user would write it.
    raw = (
        "flow demo\n"
        "blob load 1 frame.bin\n"
        "checkpoint after_reset\n"
        "capture cap.txt\n"
        "py_hook on_pass arg1\n"
        "if pass capture ok.txt\n"
        "quit\n"
        "endflow\n"
    )
    name, got = parse_script(raw)[0]
    assert name == "demo"
    assert got[0] == ("blob", "load", "1", "frame.bin")
    assert got[1][0] == "checkpoint"
    assert got[2][0] == "capture"
    assert got[3][0] == "py_hook"
    assert got[4][0] == "if"
    assert got[5] == ("quit",)



def _planted_ops() -> list[tuple]:
    ops: list[tuple] = [("run", 20)] * 197
    ops.append(("step", "planted"))
    ops.append(("cmd", "hex10", "expect", ("0", "65535", "1000")))
    ops.append(("wait", "all", 100000))
    return ops


def _fake_runner(cmd: list[str]) -> tuple[int, str]:
    script = ""
    for i, part in enumerate(cmd):
        if part.startswith("g_SCRIPT="):
            script = Path(part.split("=", 1)[1]).read_text(encoding="utf-8")
            break
    name = "planted"
    for line in script.splitlines():
        if line.startswith("flow "):
            name = line.split(None, 1)[1].strip().strip('"')
            break
    if "cmd hex10 expect" in script:
        out = (
            "TBF STEP 0 planted t_ns=20\n"
            "TBF FAIL hex10 expect timeout expected=0 mask=65535 actual=65535 @ 1000 ns\n"
        )
        return 1, out
    out = f"TBF FLOW {name} RESULT=PASS fails=0 t_start_ns=0 t_end_ns=20\n"
    return 0, out


def test_shrink_script_with_fake_runner(tmp_path):
    ops = _planted_ops()
    assert len(ops) == 200
    script = _flow("planted", ops)
    result = shrink_script(script, _fake_runner, tb="tb_de10_can_rig", sim="nvc", workdir=tmp_path / "w")
    assert len(result.shrunk_ops) <= 5
    assert any(op[0] == "cmd" and op[2] == "expect" for op in result.shrunk_ops)
    assert result.status == "FAIL"
    rc, out = _fake_runner(
        ["python", "-m", "tbf", "run", "tb", "--sim", "nvc", "-g", "g_SCRIPT=" + str(_write(tmp_path, result.shrunk_script))]
    )
    assert rc == 1
    parsed = parse_run(out, [Flow(name="planted", ops=result.shrunk_ops, steps=[])])
    assert parsed[0].status == "FAIL"


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "shrunk_check.script"
    path.write_text(text, encoding="utf-8")
    return path


def test_cli_rejects_passing_script(tmp_path, monkeypatch):
    script = tmp_path / "pass.script"
    script.write_text(_flow("ok", [("run", 20)]), encoding="utf-8")

    def passing(_cmd: list[str]) -> tuple[int, str]:
        return 0, "TBF FLOW ok RESULT=PASS fails=0 t_start_ns=0 t_end_ns=20\n"

    monkeypatch.setattr("tbf.shrink._default_runner", passing)
    args = type("A", (), {})()
    args.tb = "tb_de10_can_rig"
    args.sim = "nvc"
    args.script = str(script)
    args.workdir = str(tmp_path / "w")
    args.outdir = str(tmp_path / "out")
    args.generic = []
    args.src = []
    assert cmd_shrink(args) == 2
    assert not (tmp_path / "out" / "shrunk.script").exists()


def test_de10_can_200_step_failure_shrinks_to_5_or_fewer(tmp_path):
    require_files(YAML)
    if not have("nvc"):
        pytest.skip("nvc not available")
    vhd = tmp_path / "tb_de10_can_rig.vhd"
    vhd.write_text(generate(YAML), encoding="utf-8")
    ops: list[tuple] = [("run", 20)] * 197
    ops.append(("step", "planted"))
    ops.append(("cmd", "hex10", "expect", ("0", "0xFFFF", "1000")))
    ops.append(("wait", "all", 100000))
    assert len(ops) == 200
    script = _flow("planted", ops)
    # The unshrunken script must fail on its own before shrink is trusted.
    from tbf_flow.runner import _default_runner

    probe = tmp_path / "probe"
    probe.mkdir()
    script_path = probe / "full.script"
    script_path.write_text(script, encoding="utf-8")
    cmd = [
        sys.executable, "-m", "tbf", "run", "tb_de10_can_rig",
        "--sim", "nvc",
        "--workdir", str(probe / "run"),
        "-g", f"g_SCRIPT={script_path}",
        "-g", "g_DEBOUNCE=10",
    ]
    for item in sources(YAML) + [str(vhd)]:
        cmd.extend(["--src", item])
    _rc, out = _default_runner(cmd)
    full = parse_run(out, [Flow(name="planted", ops=ops, steps=[])])
    assert full[0].status == "FAIL", out[-500:]
    result = shrink_script(
        script,
        None,
        tb="tb_de10_can_rig",
        sim="nvc",
        workdir=tmp_path / "shrink",
        generics={"g_DEBOUNCE": "10"},
        src=sources(YAML) + [str(vhd)],
    )
    assert len(result.original_ops) == 200
    assert len(result.shrunk_ops) <= 5
    assert result.status == "FAIL"
    check = tmp_path / "again"
    check.mkdir()
    shrunk_path = check / "shrunk.script"
    shrunk_path.write_text(result.shrunk_script, encoding="utf-8")
    again_cmd = [
        sys.executable, "-m", "tbf", "run", "tb_de10_can_rig",
        "--sim", "nvc",
        "--workdir", str(check / "run"),
        "-g", f"g_SCRIPT={shrunk_path}",
        "-g", "g_DEBOUNCE=10",
    ]
    for item in sources(YAML) + [str(vhd)]:
        again_cmd.extend(["--src", item])
    _rc2, out2 = _default_runner(again_cmd)
    again = parse_run(out2, [Flow(name="planted", ops=result.shrunk_ops, steps=[])])
    assert again[0].status == "FAIL", out2[-500:]
    print(
        f"SHRINK_GATE original={len(result.original_ops)} "
        f"shrunk={len(result.shrunk_ops)} trials={result.trials}"
    )
