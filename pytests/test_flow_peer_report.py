"""Recorded sim-vs-peer flow report. No simulator, no board, no socket."""

from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from tbf.cli import build_parser as tbf_build_parser
from tbf_flow.cli import build_parser, cmd_flow
from tbf_flow.report import peer_card, peer_llm

from _tbf_cli_util import run_tbf


def _write(path: Path, payload) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _identical() -> tuple[list[dict], list[dict]]:
    rows = [
        {"name": "arp_reply", "status": "PASS", "t_ns": 100},
        {"name": "icmp_echo", "status": "PASS", "fail_ns": 200, "detail": "ok"},
    ]
    return rows, [dict(row) for row in rows]


def test_peer_card_identical_is_all_match():
    sim, peer = _identical()
    card = peer_card(sim, peer)
    assert card["mismatch"] == 0
    assert card["timing"] == 0
    assert card["match"] == 2
    assert {row["result"] for row in card["rows"]} == {"match"}
    text = peer_llm(card)
    assert "mismatch" not in text.lower()
    assert "PASS" in text or "match" in text


def test_cli_identical_exits_0(tmp_path: Path):
    sim, peer = _identical()
    sim_path = _write(tmp_path / "sim.json", sim)
    peer_path = _write(tmp_path / "peer.json", {"checks": peer})
    proc = run_tbf([
        "flow",
        "--peer-report",
        "--sim-summary",
        str(sim_path),
        "--peer-summary",
        str(peer_path),
        "--format",
        "llm",
    ])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "mismatch" not in proc.stdout.lower()
    assert "PASS" in proc.stdout or "match" in proc.stdout


def test_planted_status_mismatch_exits_1(tmp_path: Path):
    sim = [
        {"name": "arp_reply", "status": "PASS", "t_ns": 100},
        {"name": "icmp_echo", "status": "PASS", "t_ns": 200},
    ]
    peer = [
        {"name": "arp_reply", "status": "FAIL", "detail": "no reply", "fail_ns": 100},
        {"name": "icmp_echo", "status": "PASS", "t_ns": 200},
    ]
    card_path = tmp_path / "card.json"
    proc = run_tbf([
        "flow",
        "--peer-report",
        "--sim-summary",
        str(_write(tmp_path / "sim.json", {"flows": sim})),
        "--peer-summary",
        str(_write(tmp_path / "peer.json", peer)),
        "--out",
        str(card_path),
        "--format",
        "llm",
    ])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "arp_reply" in proc.stdout
    assert "mismatch" in proc.stdout
    card = json.loads(card_path.read_text(encoding="utf-8"))
    by_name = {row["name"]: row for row in card["rows"]}
    assert by_name["arp_reply"]["result"] == "mismatch"
    assert by_name["icmp_echo"]["result"] == "match"
    assert card["mismatch"] == 1


def test_missing_name_is_mismatch():
    card = peer_card(
        [{"name": "arp_reply", "status": "PASS"}],
        [{"name": "arp_reply", "status": "PASS"}, {"name": "dropped", "status": "PASS"}],
    )
    by_name = {row["name"]: row for row in card["rows"]}
    assert by_name["dropped"]["result"] == "mismatch"
    assert by_name["dropped"]["sim"] is None
    assert "dropped" in peer_llm(card)


def test_same_pass_different_time_is_timing(tmp_path: Path):
    sim = [{"name": "echo", "status": "PASS", "t_ns": 10}]
    peer = [{"name": "echo", "status": "PASS", "fail_ns": 40}]
    card = peer_card(sim, peer)
    assert card["rows"][0]["result"] == "timing"
    assert card["mismatch"] == 0
    text = peer_llm(card)
    assert "echo" in text
    assert "timing" in text
    proc = run_tbf([
        "flow",
        "--peer-report",
        "--sim-summary",
        str(_write(tmp_path / "sim.json", sim)),
        "--peer-summary",
        str(_write(tmp_path / "peer.json", peer)),
        "--format",
        "llm",
    ])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "echo" in proc.stdout
    assert "timing" in proc.stdout


def test_fail_same_reason_different_time_is_timing():
    sim = [{"name": "hold", "status": "FAIL", "detail": "late", "fail_ns": 10}]
    peer = [{"name": "hold", "status": "FAIL", "fail_line": "late", "t_ns": 80}]
    card = peer_card(sim, peer)
    assert card["rows"][0]["result"] == "timing"
    flipped = peer_card(sim, [{"name": "hold", "status": "FAIL", "detail": "early", "fail_ns": 10}])
    assert flipped["rows"][0]["result"] == "mismatch"


def test_lockstep_dict_without_checks_is_one_row():
    """A serialized lockstep report (no checks list) compares as one row."""
    sim = {
        "match": True,
        "beats_ref": 16,
        "beats_board": 16,
        "total_ref": 1,
        "localization": {"reason": "match"},
    }
    peer = {
        "match": False,
        "beats_ref": 16,
        "beats_board": 16,
        "total_ref": 2,
        "localization": {"reason": "localized"},
        "beat_t_ns": 370,
    }
    card = peer_card(sim, peer)
    assert card["rows"][0]["name"] == "lockstep"
    assert card["rows"][0]["result"] == "mismatch"
    wrapped = peer_card(
        {**sim, "checks": [{"name": "wb_sig", "status": "PASS", "t_ns": 5}]},
        {**peer, "checks": [{"name": "wb_sig", "status": "PASS", "t_ns": 5}]},
    )
    assert wrapped["rows"][0]["name"] == "wb_sig"
    assert wrapped["rows"][0]["result"] == "match"


def test_peer_report_needs_no_board_and_opens_no_socket(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    opened: list[object] = []

    def _refuse(*_args, **_kwargs):
        opened.append(True)
        raise AssertionError("peer report opened a socket")

    monkeypatch.setattr(socket, "socket", _refuse)
    sim, peer = _identical()
    args = build_parser().parse_args([
        "--peer-report",
        "--sim-summary",
        str(_write(tmp_path / "a.json", sim)),
        "--peer-summary",
        str(_write(tmp_path / "b.json", peer)),
        "--format",
        "json",
    ])
    assert args.spec is None
    assert args.board is None
    rc = cmd_flow(args)
    assert rc == 0
    assert opened == []

    flow = tbf_build_parser().parse_args([
        "flow",
        "--peer-report",
        "--sim-summary",
        "sim.json",
        "--peer-summary",
        "peer.json",
        "--format",
        "llm",
    ])
    assert flow.spec is None
    assert flow.peer_report is True
    assert flow.board is None
