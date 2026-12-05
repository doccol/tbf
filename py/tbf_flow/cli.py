"""``python -m tbf_flow`` and ``tbf flow``.

A spec is a YAML flow table or a Python module with ``make_flows()``,
``FLOWS``, or ``@flow`` functions. ``--tb`` is required unless the spec
names the testbench (``TB`` / ``TOP`` in Python, ``tb:`` / ``top:`` in YAML).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

from tbf._common import emit_format, parse_generics, repo_root


# SKIP is a designed "this peer cannot express the case" result, not a
# test failure. FAIL, LEAK, NOT_RUN, and unknown statuses still fail.
_OK_STATUSES = frozenset({"PASS", "SKIP"})


def result_counts(results) -> dict:
    """Return failed/skipped/passed counts for the flow CLI.

    ``failed`` counts every result whose status is not PASS or SKIP.
    The process exits 0 iff ``failed`` is 0.
    """
    failed = sum(1 for rec in results if rec.status not in _OK_STATUSES)
    skipped = sum(1 for rec in results if rec.status == "SKIP")
    passed = sum(1 for rec in results if rec.status == "PASS")
    return {"failed": failed, "skipped": skipped, "passed": passed}


def _result_dict(rec) -> dict:
    res = {
        "name": rec.name,
        "status": rec.status,
        "active_step": rec.active_step,
        "monitor": rec.monitor,
        "fail_ns": rec.fail_ns,
        "fail_line": rec.fail_line,
        "profile": rec.profile,
        "seed": rec.seed,
        "generics": rec.generics,
        "reproducer": rec.reproducer,
        "t_start_ns": rec.t_start_ns,
        "t_end_ns": rec.t_end_ns,
        "measurements": [
            {
                "op": m.op,
                "target": m.target,
                "expected": m.expected,
                "actual": m.actual,
                "glitches": m.glitches,
                "status": m.status,
                "t_ns": m.t_ns,
            }
            for m in rec.measurements
        ],
    }
    if getattr(rec, "compile_error", None) is not None:
        res["compile_error"] = rec.compile_error
    return res


def _load_yaml_spec(path: Path) -> tuple[list, str | None]:
    from tbf.configs.yaml_subset import load_yaml
    from tbf_flow.tables import load_table

    data = load_yaml(path.read_text(encoding="utf-8"))
    tb = None
    if isinstance(data, dict):
        raw = data.get("tb") or data.get("top")
        if raw:
            tb = str(raw)
        if "flows" not in data and isinstance(data.get("dut"), dict):
            raise SystemExit(
                f"tbf: {path} looks like a rig YAML; pass a flow table or a Python flow module"
            )
    return load_table(path), tb


def _flow_items(obj) -> list:
    """Turn a make_flows()/FLOWS dict or sequence into a list of flow values.

    ``list(dict)`` is the keys, and materialize() then raises
    ``TypeError: 'str' object is not callable``.
    """
    if isinstance(obj, dict):
        return list(obj.values())
    return list(obj)


def _load_py_spec(path: Path) -> tuple[list, str | None]:
    from tbf_flow.flow import Flow

    spec = importlib.util.spec_from_file_location("tbf_flow_spec", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"tbf: cannot import flow spec {path}")
    parent = str(path.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    raw_tb = getattr(mod, "TB", None) or getattr(mod, "TOP", None)
    tb = str(raw_tb) if raw_tb else None
    if callable(getattr(mod, "make_flows", None)):
        flows = _flow_items(mod.make_flows())
    elif getattr(mod, "FLOWS", None) is not None:
        flows = _flow_items(mod.FLOWS)
    else:
        flows = []
        for name, val in vars(mod).items():
            if name.startswith("_"):
                continue
            if callable(val) and hasattr(val, "__wrapped__"):
                flows.append(val)
            elif isinstance(val, Flow):
                flows.append(val)
        if not flows:
            raise SystemExit(
                f"tbf: {path} has no make_flows(), FLOWS, or @flow functions"
            )
    return flows, tb


def load_spec(path: Path) -> tuple[list, str | None]:
    """Load flows and an optional default testbench from a YAML table or Python module."""
    if not path.is_file():
        raise SystemExit(f"tbf: flow spec not found: {path}")
    suffix = path.suffix.lower()
    if suffix in {".yaml", ".yml"}:
        return _load_yaml_spec(path)
    if suffix == ".py":
        return _load_py_spec(path)
    raise SystemExit(f"tbf: flow spec must be a .yaml/.yml table or a .py module, got {path}")


def _only_names(items: list[str] | None) -> set[str] | None:
    if not items:
        return None
    names: set[str] = set()
    for item in items:
        for part in str(item).split(","):
            part = part.strip()
            if part:
                names.add(part)
    return names or None


def _flow_name(item) -> str:
    from tbf_flow.flow import materialize

    return materialize(item).name


def _load_summary(path: str | Path):
    src = Path(path)
    try:
        text = src.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"cannot read summary {src}: {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"summary {src} is not JSON: {exc}") from exc


def cmd_peer_report(args: argparse.Namespace) -> int:
    """Compare two recorded summaries. Does not start a simulator or a board."""
    sim_path = getattr(args, "sim_summary", None)
    peer_path = getattr(args, "peer_summary", None)
    if not sim_path or not peer_path:
        print(
            "tbf: flow: --peer-report needs --sim-summary and --peer-summary",
            file=sys.stderr,
        )
        return 2
    from tbf_flow.report import peer_card, peer_human, peer_llm

    try:
        card = peer_card(_load_summary(sim_path), _load_summary(peer_path))
    except ValueError as exc:
        print(f"tbf: flow: {exc}", file=sys.stderr)
        return 2
    out = getattr(args, "out", None)
    if out:
        dest = Path(out)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(card, indent=2) + "\n", encoding="utf-8")
    fmt = getattr(args, "format", "human") or "human"
    if fmt == "json":
        emit_format("json", [], card)
    elif fmt == "llm":
        emit_format("llm", peer_llm(card).splitlines(), card)
    else:
        emit_format(fmt if fmt != "card" else "human", peer_human(card).splitlines(), card)
    return 0 if int(card["mismatch"]) == 0 else 1


def cmd_flow(args: argparse.Namespace) -> int:
    if getattr(args, "peer_report", False):
        return cmd_peer_report(args)
    if not getattr(args, "spec", None):
        print("tbf: flow: missing spec (or pass --peer-report)", file=sys.stderr)
        return 2
    path = Path(str(args.spec))
    try:
        flows, default_tb = load_spec(path)
    except SystemExit:
        raise
    except (OSError, ValueError) as exc:
        print(f"tbf: flow: {exc}", file=sys.stderr)
        return 2
    only = _only_names(getattr(args, "only", None))
    if only:
        flows = [item for item in flows if _flow_name(item) in only]
        if not flows:
            print(f"tbf: flow: --only matched no flows in {path}", file=sys.stderr)
            return 2
    tb = getattr(args, "tb", None) or default_tb
    sim = getattr(args, "sim", None)
    board = getattr(args, "board", None)
    lockstep = bool(getattr(args, "lockstep", False))
    report = None
    if lockstep and not board:
        print("tbf: flow: --lockstep needs --board", file=sys.stderr)
        return 2
    if board:
        from tbf_flow.board import UdpPeer, run_board_flows, run_board_lockstep

        bind = getattr(args, "bind", None) or "0.0.0.0"
        hil = False if getattr(args, "no_hil_monitors", False) else (
            True if getattr(args, "hil_monitors", None) else None
        )
        if lockstep and not getattr(args, "lockstep_ref", None) and not getattr(args, "lockstep_sim", None):
            print(
                "tbf: flow: --lockstep needs --lockstep-ref or --lockstep-sim",
                file=sys.stderr,
            )
            return 2
        peer = UdpPeer(
            bind=(bind, 0),
            default_host=str(board),
            min_timeout_s=getattr(args, "min_timeout_s", None),
        )
        try:
            try:
                if lockstep:
                    results, report = _run_lockstep(args, flows, peer, tb, bind, hil)
                else:
                    results = run_board_flows(
                        flows,
                        peer,
                        bind=bind,
                        min_timeout_s=getattr(args, "min_timeout_s", None),
                        hil_monitors=hil,
                    )
            except SystemExit as exc:
                code = exc.code
                return int(code) if isinstance(code, int) else 2
        finally:
            close = getattr(peer, "close", None)
            if callable(close):
                close()
    else:
        if not tb:
            print("tbf: flow: missing testbench (--tb, or tb:/TB in the spec)", file=sys.stderr)
            return 2
        if not sim:
            print("tbf: flow: pass --sim <sim> or --board <ip>", file=sys.stderr)
            return 2
        from tbf_flow.runner import run_flows

        workdir = Path(args.workdir) if getattr(args, "workdir", None) else (
            repo_root() / "build" / "tbf-flow" / sim / tb
        )
        generics = parse_generics(list(getattr(args, "generic", None) or []))
        src = list(getattr(args, "src", None) or [])
        results = run_flows(
            flows,
            tb,
            sim,
            workdir,
            generics=generics,
            src=src or None,
            verbose=bool(getattr(args, "verbose", False)),
        )
        dest = getattr(args, "pcapng", None)
        try:
            from tbf.pcapng import export_rmii_pcapng

            pcap_path = export_rmii_pcapng(workdir, dest, required=bool(dest))
        except FileNotFoundError as exc:
            print(f"tbf: flow: {exc}", file=sys.stderr)
            return 2
        if pcap_path is not None and getattr(args, "format", "human") == "human":
            print(f"tbf: pcapng {pcap_path}")
    from tbf_flow.report import to_card, to_html, to_llm

    html_out = getattr(args, "html", None)
    if html_out:
        html_dest = Path(html_out)
        html_dest.parent.mkdir(parents=True, exist_ok=True)
        html_dest.write_text(to_html(results), encoding="utf-8")

    counts = result_counts(results)
    data = {
        "tb": tb,
        "sim": sim,
        "board": board,
        "spec": str(path),
        "results": [_result_dict(rec) for rec in results],
        "failed": counts["failed"],
        "skipped": counts["skipped"],
        "passed": counts["passed"],
    }
    if html_out:
        data["html"] = str(html_out)
    fmt = getattr(args, "format", "human")
    has_compile_err = any(getattr(rec, "compile_error", None) is not None for rec in results)
    if fmt == "card" or (fmt == "human" and has_compile_err):
        human = to_card(results).splitlines()
    else:
        human = to_llm(results).splitlines()
    if report is not None:
        data["lockstep"] = report.as_dict()
        extra = [report.line()]
        if report.rewind_cmd:
            extra.append(f"tbf: lockstep rewind: {report.rewind_cmd}")
        human = extra + human
    emit_format(fmt, human, data)
    rc = 0 if data["failed"] == 0 else 1
    if report is not None and not report.match:
        rc = 1
    return rc


def _add_peer_report_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--peer-report",
        action="store_true",
        help="compare recorded --sim-summary and --peer-summary JSON; no simulator and no board",
    )
    parser.add_argument("--sim-summary", default=None, help="recorded simulation summary JSON")
    parser.add_argument("--peer-summary", default=None, help="recorded peer summary JSON")
    parser.add_argument("--out", default=None, help="write the peer-report card JSON to PATH")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tbf_flow")
    parser.add_argument(
        "spec",
        nargs="?",
        default=None,
        help="YAML flow table or Python flow module (omit with --peer-report)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--sim", choices=("ghdl", "nvc", "fork", "questa"), help="simulator (default: TBF_SIM, .tbf.yaml, questa)")
    mode.add_argument("--board", help="board IP for HIL (UDP peer)")
    parser.add_argument("--tb", default=None, help="testbench entity (if the spec does not name one)")
    parser.add_argument("--only", action="append", default=[], help="run only these flow names (repeatable, comma-separated)")
    parser.add_argument("--bind", default=None, help="local bind address for --board (default 0.0.0.0)")
    parser.add_argument("--min-timeout", type=float, default=None, dest="min_timeout_s", help="minimum expect timeout in seconds for --board (default 0.25)")
    parser.add_argument("--hil-monitors", action="store_true", default=None, help="program and read dbg_chk_* over udp_wb_bridge")
    parser.add_argument("--no-hil-monitors", action="store_true", help="do not use on-chip dbg_chk_* twins")
    parser.add_argument("--pcapng", default=None, help="write a Wireshark .pcapng from tbf_rmii_frames.jsonl")
    parser.add_argument("--workdir", default=None)
    parser.add_argument("--src", action="append", default=[])
    parser.add_argument("-g", dest="generic", action="append", default=[])
    parser.add_argument("--format", choices=("human", "llm", "json", "card"), default="human")
    parser.add_argument("-v", "--verbose", action="store_true", help="stream full raw simulator/compiler output")
    parser.add_argument("--html", default=None, metavar="PATH", help="write HTML flow report to PATH")
    parser.add_argument(
        "--lockstep",
        action="store_true",
        help="board: compare dbg_sig_misr window signatures with the simulation and bisect the first divergent beat",
    )
    parser.add_argument(
        "--lockstep-ref",
        default=None,
        help="simulation beat log tbf_sig_<name>.log to compare against",
    )
    parser.add_argument(
        "--lockstep-sim",
        choices=("ghdl", "nvc", "fork", "questa"),
        default=None,
        help="run the spec in this simulator first for the reference, and rewind there on divergence",
    )
    parser.add_argument("--lockstep-name", default="wb_sig", help="signature stream name (default wb_sig)")
    parser.add_argument("--lockstep-window", type=int, default=16, help="first signature window in beats (default 16)")
    parser.add_argument(
        "--lockstep-perturb",
        type=int,
        default=None,
        help="debug: corrupt this beat on the board to prove localization",
    )
    _add_peer_report_args(parser)
    parser.set_defaults(func=cmd_flow)
    return parser


def _run_lockstep(args, flows, peer, tb, bind, hil):
    """Load or simulate the reference, lockstep the board, rewind on divergence."""
    from tbf.sig import load_beats
    from tbf_flow.board import run_board_lockstep

    name = getattr(args, "lockstep_name", None) or "wb_sig"
    ref_arg = getattr(args, "lockstep_ref", None)
    lock_sim = getattr(args, "lockstep_sim", None)
    generics = parse_generics(list(getattr(args, "generic", None) or []))
    src = list(getattr(args, "src", None) or [])
    script = None
    if ref_arg:
        try:
            beats = load_beats(ref_arg)
        except OSError as exc:
            print(f"tbf: flow: {exc}", file=sys.stderr)
            raise SystemExit(2) from exc
        candidate = Path(ref_arg).parent / "warm.script"
        if candidate.is_file():
            script = candidate
    else:
        if not tb:
            print("tbf: flow: --lockstep-sim needs a testbench", file=sys.stderr)
            raise SystemExit(2)
        from tbf_flow.runner import run_flows

        workdir = Path(args.workdir) if getattr(args, "workdir", None) else (
            repo_root() / "build" / "tbf-lockstep" / tb
        )
        run_flows(flows, tb, lock_sim, workdir, generics=generics, src=src or None)
        log = workdir / "warm" / f"tbf_sig_{name}.log"
        if not log.is_file():
            print(f"tbf: flow: no beat log {log}", file=sys.stderr)
            raise SystemExit(2)
        beats = load_beats(log)
        script = workdir / "warm" / "warm.script"
    ref = [b.data for b in beats]
    ref_times = [b.t_ns for b in beats]
    results, report = run_board_lockstep(
        flows,
        peer,
        ref,
        bind=bind,
        window=int(getattr(args, "lockstep_window", 16) or 16),
        perturb=getattr(args, "lockstep_perturb", None),
        min_timeout_s=getattr(args, "min_timeout_s", None),
        hil_monitors=hil,
        ref_times=ref_times,
    )
    if report.beat is not None:
        gens = []
        if script is not None:
            gens.append(f"g_SCRIPT={script}")
        gens.append(f"g_SIG_STOP={report.beat}")
        gens.extend(list(getattr(args, "generic", None) or []))
        sim_name = lock_sim or "nvc"
        if lock_sim:
            from tbf.rewind import run_rewind

            rewind_dir = (
                Path(args.workdir) if getattr(args, "workdir", None) else (
                    repo_root() / "build" / "tbf-lockstep" / str(tb or "tb")
                )
            ) / "lockstep_rewind"
            rc, rr = run_rewind(
                str(tb or ""),
                lock_sim,
                rewind_dir,
                src=src or None,
                generics=gens,
            )
            report.rewind = dict(rr.as_dict())
            report.rewind["rc"] = rc
        report.rewind_cmd = (
            f"tbf verify rewind {tb} --sim {sim_name} "
            + " ".join(f"-g {g}" for g in gens)
            + "".join(f" --src {s}" for s in src)
        )
    return results, report


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    from tbf_cosim.defsim import apply_default_sim

    apply_default_sim(args)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
