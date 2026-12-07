"""PCAPng writer for RMII frame logs (portable, no TBF_CAP_NET)."""

from __future__ import annotations

import shutil
import subprocess
import struct
from pathlib import Path

from tbf.pcapng import (
    DEFAULT_PCAPNG,
    FRAME_LOG_NAME,
    export_rmii_pcapng,
    load_frame_log,
    write_pcapng,
)

HELLO = bytes.fromhex(
    "020000000001020000000099080045000027000040004011f7c1"
    "c0a8010ac0a801329c4013880013000048454c4c4f2044453130"
)  # may be truncated; tests use short hand-made frames


def test_write_and_reload_roundtrip(tmp_path: Path):
    frame = bytes.fromhex("ffffffffffff0200000000010806") + bytes(46)
    dest = write_pcapng(tmp_path / "cap.pcapng", [{"t_ns": 1234, "data": frame}])
    data = dest.read_bytes()
    assert data.startswith(struct.pack("<I", 0x0A0D0D0A))
    assert struct.pack("<I", 0x1A2B3C4D) in data
    assert frame in data
    # timestamp 1234 ns, little-endian low word at the EPB
    assert struct.pack("<I", 1234) in data


def test_export_from_jsonl(tmp_path: Path):
    frame = bytes(60)
    log = tmp_path / FRAME_LOG_NAME
    log.write_text(
        '{"t_ns":100,"src":"phy_tx","dir":"tx","len":60,"hex":"%s"}\n'
        '{"t_ns":200,"src":"phy_rx","dir":"rx","len":60,"hex":"%s"}\n'
        % (frame.hex(), frame.hex()),
        encoding="utf-8",
    )
    dest = export_rmii_pcapng(tmp_path)
    assert dest == tmp_path / DEFAULT_PCAPNG
    frames = load_frame_log(log)
    assert len(frames) == 2
    assert frames[0]["dir"] == "tx" and frames[1]["dir"] == "rx"
    assert dest.is_file() and dest.stat().st_size > 0


def test_export_without_log_is_none_or_empty(tmp_path: Path):
    assert export_rmii_pcapng(tmp_path) is None
    dest = export_rmii_pcapng(tmp_path, tmp_path / "empty.pcapng")
    assert dest is not None and dest.is_file()
    # SHB + IDB only, still a valid pcapng
    assert dest.read_bytes().startswith(struct.pack("<I", 0x0A0D0D0A))


def test_tshark_parses_export(tmp_path: Path):
    tshark = shutil.which("tshark")
    if not tshark:
        # User-space installs may live under ~/.local/bin or ~/bin.
        for cand in (
            Path.home() / "bin" / "tshark",
            Path.home() / ".local" / "bin" / "tshark",
        ):
            if cand.is_file():
                tshark = str(cand)
                break
    if not tshark:
        import pytest

        pytest.skip("tshark not installed")
    frame = bytes.fromhex("0200000000010200000000990800") + bytes(46)
    dest = write_pcapng(tmp_path / "cap.pcapng", [{"t_ns": 1_000_000, "data": frame}])
    out = subprocess.run(
        [tshark, "-r", str(dest), "-T", "fields", "-e", "frame.number"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    assert "1" in out.stdout


def test_export_from_token_line(tmp_path: Path):
    frame = bytes(60)
    log = tmp_path / FRAME_LOG_NAME
    log.write_text(
        f"t_ns=100 src=phy_tx dir=tx len=60 hex={frame.hex()}\n",
        encoding="utf-8",
    )
    frames = load_frame_log(log)
    assert len(frames) == 1
    assert frames[0]["dir"] == "tx" and frames[0]["data"] == frame
    dest = export_rmii_pcapng(tmp_path)
    assert dest is not None and dest.is_file()
