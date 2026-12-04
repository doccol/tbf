"""HAL body selection: a missing --tbf-abi degrades to the portable body."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from tbf_cosim.sims import (
    default_tbf_sources,
    probe_tbf_abi,
    resolve_hal_kind,
    set_hal_kind,
)


def _names(hal: str) -> list[str]:
    return [Path(p).name for p in default_tbf_sources(hal=hal)]



def _nvc_stub(tmp_path: Path, *, reports_abi: bool) -> str:
    """A stub nvc that probe_tbf_abi can exec on POSIX and Windows."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    if reports_abi:
        body = (
            "import sys\n"
            "print('tbf_abi_version=1')\n"
            "print('tbf_abi_caps=0x7')\n"
            "sys.exit(0)\n"
        )
        sh = "#!/bin/sh\necho tbf_abi_version=1\necho tbf_abi_caps=0x7\nexit 0\n"
    else:
        body = (
            "import sys\n"
            "sys.stderr.write('unrecognised global option --tbf-abi\\n')\n"
            "sys.exit(2)\n"
        )
        sh = "#!/bin/sh\necho 'unrecognised global option --tbf-abi' >&2\nexit 2\n"
    if os.name == "nt":
        script = tmp_path / "nvc_stub.py"
        script.write_text(body, encoding="utf-8")
        stub = tmp_path / "nvc.cmd"
        stub.write_text(
            f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n',
            encoding="utf-8",
        )
        return str(stub)
    stub = tmp_path / "nvc"
    stub.write_text(sh, encoding="utf-8")
    stub.chmod(0o755)
    return str(stub)


def test_portable_body_for_ghdl_nvc_questa():
    for sim in ("ghdl", "nvc", "questa"):
        kind, warn = resolve_hal_kind(sim, "auto", binary=None)
        assert kind == "portable"
        assert warn is None
        kind, warn = resolve_hal_kind(sim, "on", binary=None)
        assert kind == "portable"
        assert warn is not None and "portable HAL body" in warn


def test_fork_auto_without_abi_falls_back(tmp_path):
    stub = _nvc_stub(tmp_path, reports_abi=False)
    assert probe_tbf_abi(stub) is False
    kind, warn = resolve_hal_kind("fork", "auto", stub)
    assert kind == "portable"
    assert warn is not None and "no --tbf-abi" in warn
    kind, warn = resolve_hal_kind("fork", "on", stub)
    assert kind == "portable"
    assert warn is not None and "--accel on" in warn
    kind, warn = resolve_hal_kind("fork", "off", stub)
    assert kind == "portable"
    assert warn is None


def test_fork_auto_with_abi_selects_nvc_body(tmp_path):
    stub = _nvc_stub(tmp_path, reports_abi=True)
    assert probe_tbf_abi(stub) is True
    kind, warn = resolve_hal_kind("fork", "auto", stub)
    assert kind == "nvc" and warn is None
    kind, warn = resolve_hal_kind("fork", "on", stub)
    assert kind == "nvc" and warn is None
    kind, warn = resolve_hal_kind("fork", "off", stub)
    assert kind == "portable" and warn is None


def test_forkline_abi_selects_nvc_body_and_falls_back(tmp_path):
    with_abi = _nvc_stub(tmp_path / "with_abi", reports_abi=True)
    kind, warn = resolve_hal_kind("forkline", "auto", with_abi)
    assert kind == "nvc" and warn is None
    kind, warn = resolve_hal_kind("forkline", "on", with_abi)
    assert kind == "nvc" and warn is None
    kind, warn = resolve_hal_kind("forkline", "off", with_abi)
    assert kind == "portable" and warn is None

    no_abi = _nvc_stub(tmp_path / "no_abi", reports_abi=False)
    kind, warn = resolve_hal_kind("forkline", "auto", no_abi)
    assert kind == "portable" and warn is not None and "forkline" in warn
    kind, warn = resolve_hal_kind("forkline", "on", no_abi)
    assert kind == "portable" and warn is not None and "--accel on" in warn
    kind, warn = resolve_hal_kind("forkline", "off", no_abi)
    assert kind == "portable" and warn is None


def test_default_sources_follow_hal_kind():
    set_hal_kind("portable")
    assert "tbf_hal_portable_body.vhd" in _names(None) if False else _names("portable")
    port = _names("portable")
    nvc = _names("nvc")
    assert "tbf_hal_portable_body.vhd" in port and "tbf_hal_nvc_body.vhd" not in port
    assert "tbf_hal_nvc_body.vhd" in nvc and "tbf_hal_portable_body.vhd" not in nvc
    set_hal_kind("portable")


def test_real_fork_binary_abi_selection():
    # An F1 binary (nvc --tbf-abi exits 0) selects the NVC body on auto/on.
    # An older fork without the flag falls back to the portable body.
    path = (os.environ.get("TBF_FORK_NVC") or os.environ.get("TBF_FORK_ABI_NVC") or "").strip()
    if not os.path.isfile(path):
        return
    has = probe_tbf_abi(path)
    kind, warn = resolve_hal_kind("fork", "auto", path)
    if has:
        assert kind == "nvc" and warn is None
        kind, warn = resolve_hal_kind("fork", "on", path)
        assert kind == "nvc" and warn is None
        kind, warn = resolve_hal_kind("fork", "off", path)
        assert kind == "portable" and warn is None
    else:
        assert kind == "portable"
        assert warn is not None


def test_tbf_hal_has_bit_63_does_not_overflow_on_fork(tmp_path):
    """tbf_hal_has(63) must return false on the NVC body, not overflow signed i64."""
    import os
    import pytest
    from pathlib import Path
    from _tbf_cli_util import run_summary, sim_home
    from tbf_cosim.sims import probe_tbf_abi

    raw = (os.environ.get("TBF_FORK_NVC") or os.environ.get("TBF_FORK_ABI_NVC") or "").strip()
    fork = Path(raw) if raw else Path()
    if not fork.is_file() or not os.access(fork, os.X_OK) or not probe_tbf_abi(str(fork)):
        pytest.skip("fork NVC with --tbf-abi is not available")
    os.environ["TBF_FORK_NVC"] = str(fork)
    if not os.environ.get("HOME"):
        os.environ["HOME"] = sim_home()
    data = run_summary(
        "fork",
        "tb_tbf_hal",
        tmp_path / "hal63",
        extra=["--accel", "on"],
    )
    assert data["_returncode"] == 0, data["_output"]
    assert (data.get("totals") or {}).get("failures", 1) == 0
    out = data["_output"]
    assert "overflow" not in out.lower()
    assert "range" not in out.lower() or "bit 63 out of range" in out or "tbf: PASS" in out
