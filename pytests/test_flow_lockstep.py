"""Board signature lockstep without a simulator or a network."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from tbf.cli import build_parser as tbf_build_parser
from tbf.sig import ID_SIG, MisrModel, beat_bytes
from tbf_flow.board import UnsupportedOnBoard, run_board_lockstep
from tbf_flow.cli import build_parser, cmd_flow
from tbf_flow.wb_udp import SIG_BASE


def _xorshift32(x: int) -> int:
    x &= 0xFFFFFFFF
    x ^= (x << 13) & 0xFFFFFFFF
    x ^= x >> 17
    x ^= (x << 5) & 0xFFFFFFFF
    return x & 0xFFFFFFFF


def _values(n: int = 100, seed: int = 1) -> list[int]:
    x = seed & 0xFFFFFFFF
    out: list[int] = []
    for _ in range(n):
        x = _xorshift32(x)
        x2 = _xorshift32(x)
        x3 = _xorshift32(x2)
        out.append(x | (x2 << 32) | ((x3 & 0xFF) << 64))
        x = x3
    return out


def _ref(values: list[int]) -> list[bytes]:
    return [beat_bytes(v, 9) for v in values]


class FakeClient:
    """Wishbone window at SIG_BASE over a MisrModel."""

    def __init__(self, model: MisrModel) -> None:
        self.model = model

    def read(self, addr: int) -> int:
        return self.model.read(int(addr) - SIG_BASE)

    def write(self, addr: int, val: int) -> None:
        self.model.write(int(addr) - SIG_BASE, int(val))


def _feed(model: MisrModel, values: list[int], drop: int | None = None):
    def run():
        for i, value in enumerate(values):
            if drop is not None and i == drop:
                continue
            model.beat(value)
        return []

    return run


def test_lockstep_clean_match():
    n = 97
    values = _values(n)
    model = MisrModel(nbytes=9)
    _results, report = run_board_lockstep(
        [],
        object(),
        _ref(values),
        window=16,
        client=FakeClient(model),
        run_flows_fn=_feed(model, values),
    )
    assert report.match is True
    assert report.runs == 1
    assert report.windows == math.ceil(n / 16)
    assert report.beats_ref == n
    assert report.beats_board == n
    assert report.line().startswith(
        f"tbf: lockstep MATCH beats={n} windows={report.windows} W={report.window} total="
    )
    data = report.as_dict()
    assert data["total_ref_hex"] == f"{report.total_ref & 0xFFFFFFFF:08X}"
    assert data["total_board_hex"] == data["total_ref_hex"]
    assert isinstance(data["total_ref"], int)


def test_lockstep_perturb_localizes_beat():
    n = 97
    values = _values(n)
    ref_times = [i * 10 for i in range(n)]
    model = MisrModel(nbytes=9)
    _results, report = run_board_lockstep(
        [],
        object(),
        _ref(values),
        window=16,
        perturb=37,
        client=FakeClient(model),
        run_flows_fn=_feed(model, values),
        ref_times=ref_times,
    )
    assert report.match is False
    assert report.beat == 37
    assert report.localization["reason"] == "localized"
    assert report.runs <= 4
    assert report.beat_t_ns == ref_times[37]
    assert report.perturb == 37
    assert "DIVERGED beat=37" in report.line()


def test_lockstep_dropped_beat():
    values = _values(97)
    model = MisrModel(nbytes=9)
    _results, report = run_board_lockstep(
        [],
        object(),
        _ref(values),
        window=16,
        client=FakeClient(model),
        run_flows_fn=_feed(model, values, drop=50),
    )
    assert report.beat == 50
    assert report.localization["reason"] == "localized"


def test_lockstep_wrong_id():
    class Bad:
        def read(self, addr: int) -> int:
            return 0

        def write(self, addr: int, val: int) -> None:
            return None

    with pytest.raises(UnsupportedOnBoard, match="dbg_sig_misr"):
        run_board_lockstep([], object(), [], client=Bad())


def test_parsers_accept_lockstep_flags():
    argv = ["--board", "1.2.3.4", "--lockstep", "--lockstep-ref", "x.log", "--lockstep-perturb", "5"]
    args = build_parser().parse_args(["spec.yaml", *argv])
    assert args.lockstep is True
    assert args.board == "1.2.3.4"
    assert args.lockstep_ref == "x.log"
    assert args.lockstep_perturb == 5
    assert args.lockstep_window == 16
    assert args.lockstep_name == "wb_sig"
    assert args.lockstep_sim is None

    flow = tbf_build_parser().parse_args(["flow", "spec.yaml", *argv])
    assert flow.cmd == "flow"
    assert flow.lockstep is True
    assert flow.lockstep_perturb == 5
    assert flow.lockstep_ref == "x.log"
    assert flow.lockstep_window == 16
    assert flow.lockstep_name == "wb_sig"


def test_cmd_flow_lockstep_requires_board(tmp_path: Path, capsys):
    spec = tmp_path / "flows.py"
    spec.write_text("TB = 'tb_demo'\n\ndef make_flows():\n    return []\n", encoding="utf-8")
    args = build_parser().parse_args([str(spec), "--sim", "nvc", "--lockstep"])
    rc = cmd_flow(args)
    err = capsys.readouterr().err
    assert rc == 2
    assert "--lockstep needs --board" in err


def test_id_constant_matches_model():
    assert MisrModel().read(0) == ID_SIG
