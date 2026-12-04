"""Rewind soak/replay without a live simulator."""

from __future__ import annotations

import json
from pathlib import Path

from tbf.rewind import RewindResult, run_rewind, waves_requested


def _summary(slot: Path, *, failures: int, fail_ns: int | None = None) -> None:
    slot.mkdir(parents=True, exist_ok=True)
    data: dict = {"schema_version": 2, "totals": {"failures": failures}}
    if fail_ns is not None:
        data["first_fail_ns"] = fail_ns
    (slot / "tbf_summary.json").write_text(json.dumps(data), encoding="utf-8")


def _workdir_of(cmd: list[str]) -> Path:
    return Path(cmd[cmd.index("--workdir") + 1])


def test_waves_requested_respects_env(monkeypatch):
    monkeypatch.delenv("TBF_WAVE", raising=False)
    assert waves_requested() is True
    for off in ("0", "off", "no", " OFF "):
        monkeypatch.setenv("TBF_WAVE", off)
        assert waves_requested() is False
    monkeypatch.setenv("TBF_WAVE", "1")
    assert waves_requested() is True


def test_fork_run_argv_omits_wave_when_tbf_wave_zero(monkeypatch):
    from tbf.cli import _work_commands

    class _Sim:
        name = "fork"
        binary = "nvc"

    sim = _Sim()
    monkeypatch.delenv("TBF_WAVE", raising=False)
    _cmds, run = _work_commands(sim, ["a.vhd"], "tb_x", {}, None, "/work")
    assert "--wave=fail.fst" in run
    assert "--wave-on-error=20us" in run
    monkeypatch.setenv("TBF_WAVE", "0")
    _cmds, quiet = _work_commands(sim, ["a.vhd"], "tb_x", {}, None, "/work")
    assert "--wave=fail.fst" not in quiet
    assert "--wave-on-error=20us" not in quiet


def test_run_rewind_replays_on_fail(tmp_path):
    calls: list[tuple[list[str], dict]] = []

    def runner(cmd, env):
        calls.append((list(cmd), dict(env)))
        slot = _workdir_of(cmd)
        off = str(env.get("TBF_WAVE", "1")).strip().lower() in {"0", "off", "no"}
        _summary(slot, failures=1, fail_ns=40)
        if not off:
            (slot / "fail.fst").write_bytes(b"fst-bytes")
        return 1, "FAIL"

    rc, result = run_rewind("tb_x", "nvc", tmp_path, runner=runner)
    assert rc == 1
    assert len(calls) == 2
    assert calls[0][1].get("TBF_WAVE") == "0"
    assert "--rewind" not in calls[0][0]
    assert "--rewind" not in calls[1][0]
    assert calls[1][1].get("TBF_CONE_JSON_PATH")
    assert calls[1][1].get("TBF_WAVE") not in {"0", "off", "no"}
    assert result.fail_ns == 40
    assert result.mode == "elab-cache"
    assert result.replay_workdir == tmp_path / "rewind_replay"
    data = json.loads((tmp_path / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["rewind"]["mode"] == "elab-cache"
    assert data["first_fail_ns"] == 40
    assert (tmp_path / "fail.fst").read_bytes() == b"fst-bytes"


def test_run_rewind_pass_skips_replay(tmp_path):
    calls: list[list[str]] = []

    def runner(cmd, env):
        calls.append(list(cmd))
        assert env.get("TBF_WAVE") == "0"
        _summary(_workdir_of(cmd), failures=0)
        return 0, "PASS"

    rc, result = run_rewind("tb_ok", "ghdl", tmp_path, runner=runner)
    assert rc == 0
    assert len(calls) == 1
    assert result.failed is False
    assert "PASS" in result.line
    data = json.loads((tmp_path / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["rewind"]["mode"] == "elab-cache"
    assert data["totals"]["failures"] == 0


def test_verify_rewind_and_alias_parse(monkeypatch, capsys):
    from tbf.cli import build_parser, main
    from tbf.rewind import cmd_rewind

    parser = build_parser()
    args = parser.parse_args(["verify", "rewind", "tb_x", "--sim", "nvc"])
    alias = parser.parse_args(["rewind", "tb_x", "--sim", "nvc"])
    assert args.tb == "tb_x" and alias.tb == "tb_x"
    assert args.sim == "nvc" and alias.sim == "nvc"
    assert args.func.__name__ == "cmd_rewind"
    assert alias.func.__name__ == "cmd_rewind"
    assert args.func.__closure__[0].cell_contents is cmd_rewind
    assert alias.func.__closure__[0].cell_contents is cmd_rewind

    proven = RewindResult(
        mode="elab-cache",
        failed=False,
        fail_ns=None,
        soak_wall_s=0.1,
        replay_wall_s=0.0,
        wave_file=None,
        cone_path=None,
        replay_workdir=None,
        line="tbf: rewind PASS tb_x sim=nvc mode=elab-cache",
    )
    monkeypatch.setattr("tbf.rewind.run_rewind", lambda *a, **k: (0, proven))
    rc = main(["rewind", "tb_x", "--sim", "nvc"])
    assert rc == 0
    out = capsys.readouterr()
    assert "rewind PASS" in out.out
    assert "deprecat" not in out.err.lower()


def test_run_has_rewind_flag():
    from tbf.cli import build_parser

    args = build_parser().parse_args(["run", "tb_x", "--sim", "nvc", "--rewind"])
    assert args.rewind is True
    plain = build_parser().parse_args(["run", "tb_x", "--sim", "nvc"])
    assert plain.rewind is False
