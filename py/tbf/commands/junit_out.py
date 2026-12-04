"""JUnit output helpers extracted from `tbf.cli`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _junit_wanted(args: argparse.Namespace) -> bool:
    return getattr(args, "format", "human") == "junit" or bool(getattr(args, "junit_xml", None))


def _deliver_junit(args: argparse.Namespace, xml: str) -> None:
    """Print JUnit when ``--format junit``, and write ``--junit-xml`` when set."""
    if getattr(args, "format", "human") == "junit":
        sys.stdout.write(xml)
    dest = getattr(args, "junit_xml", None)
    if not dest:
        return
    from ..junit import write_junit_text

    try:
        write_junit_text(dest, xml)
    except OSError as exc:
        print(f"tbf: cannot write junit xml {dest}: {exc}", file=sys.stderr)
        args._junit_write_failed = True


def _junit_exit(args: argparse.Namespace, rc: int) -> int:
    if getattr(args, "_junit_write_failed", False) and rc == 0:
        return 2
    return rc


def _load_junit_summary(workdir: Path, args: argparse.Namespace, label: str | None) -> dict:
    path = Path(workdir) / "tbf_summary.json"
    data: dict | None = None
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            loaded = None
        if isinstance(loaded, dict):
            data = loaded
    tb = getattr(args, "tb", None)
    if data is None:
        return {
            "suite": label or tb or "tbf",
            "sim": getattr(args, "sim", None),
            "totals": None,
            "error": "missing tbf_summary.json",
        }
    if label:
        data = dict(data)
        data["suite"] = label
    return data


def _emit_junit_dirs(
    args: argparse.Namespace,
    workdirs: list[Path],
    labels: list[str] | None = None,
) -> None:
    """Write JUnit from each workdir's ``tbf_summary.json``."""
    if not _junit_wanted(args):
        return
    from ..junit import junit_from_summary, summaries_to_junit, summary_to_junit

    tb = getattr(args, "tb", None)
    single = len(workdirs) == 1 and not labels
    if single:
        path = Path(workdirs[0]) / "tbf_summary.json"
        if path.is_file():
            try:
                _deliver_junit(args, junit_from_summary(path, tb=tb))
            except (OSError, ValueError, json.JSONDecodeError):
                _deliver_junit(
                    args,
                    summary_to_junit(
                        {"suite": tb or "tbf", "totals": None, "error": "unreadable tbf_summary.json"},
                        tb=tb,
                    ),
                )
            return
    datas = [
        _load_junit_summary(
            Path(workdir),
            args,
            labels[index] if labels and index < len(labels) else None,
        )
        for index, workdir in enumerate(workdirs)
    ]
    if len(datas) == 1 and not labels:
        xml = summary_to_junit(datas[0], tb=tb)
    else:
        xml = summaries_to_junit(datas, tb=tb)
    _deliver_junit(args, xml)


def _emit_junit(args: argparse.Namespace, data: dict, workdir: Path | None) -> None:
    if not _junit_wanted(args):
        return
    if workdir is not None and (Path(workdir) / "tbf_summary.json").is_file():
        _emit_junit_dirs(args, [Path(workdir)])
        return
    from ..junit import summary_to_junit

    payload = data if isinstance(data, dict) else {"totals": None, "error": "missing tbf_summary.json"}
    _deliver_junit(args, summary_to_junit(payload, tb=getattr(args, "tb", None)))
