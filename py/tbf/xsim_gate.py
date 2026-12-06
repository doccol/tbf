"""Cross-simulator gate: compare JUnit or ``tbf_summary.json`` fingerprints.

Two or more result files (or directories that contain one) must agree on

* verdict (``pass`` or ``fail``)
* failure count (``totals.failures`` on a summary; one count per ``<failure>``
  child in JUnit, which matches that total when the failure log is not capped)
* each failure's identity: ``test``, ``what``, and an 80-character prefix of ``msg``

``wall_ms``, JUnit ``time``, ``sim``, ``sim_version``, ``t_ns``, ``expected``,
and ``actual`` are not compared. ``tbf_fail`` stores its text in ``actual``,
so that string is not part of the identity. A mismatch exits 1. Unreadable
input or fewer than two results exits 2.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from tbf._common import emit_format

__all__ = [
    "MSG_PREFIX_LEN",
    "FailureId",
    "Fingerprint",
    "fingerprint_junit",
    "fingerprint_summary",
    "gate",
    "load_fingerprint",
    "locate_result",
]

MSG_PREFIX_LEN = 80

_JUNIT_NAMES = ("junit.xml", "report.xml")


@dataclass(frozen=True)
class FailureId:
    test: str
    what: str
    msg: str

    def as_dict(self) -> dict[str, str]:
        return {"test": self.test, "what": self.what, "msg": self.msg}


@dataclass(frozen=True)
class Fingerprint:
    source: str
    verdict: str
    failure_count: int
    failures: tuple[FailureId, ...]

    def comparable(self) -> tuple:
        ids = tuple(sorted((item.test, item.what, item.msg) for item in self.failures))
        return (self.verdict, int(self.failure_count), ids)

    def as_dict(self) -> dict:
        return {
            "source": self.source,
            "verdict": self.verdict,
            "failure_count": self.failure_count,
            "failures": [item.as_dict() for item in self.failures],
        }


def _text(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _prefix(value: object) -> str:
    return _text(value)[:MSG_PREFIX_LEN]


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        piece = value.strip()
        if piece.lstrip("-").isdigit():
            try:
                return int(piece, 10)
            except ValueError:
                return None
    return None


def _sorted_ids(items: Sequence[FailureId]) -> tuple[FailureId, ...]:
    return tuple(sorted(items, key=lambda item: (item.test, item.what, item.msg)))


def _local(tag: str) -> str:
    if tag.startswith("{"):
        return tag.partition("}")[2]
    return tag


def _split_junit_message(message: str) -> tuple[str, str]:
    """Recover ``(what, msg)`` from a tbf JUnit failure message.

    ``tbf.junit`` joins ``what``, ``expected EXP, got ACT``, and ``msg`` with
    ``": "``. ``expected`` and ``actual`` are dropped. A message with no
    expected-clause and no ``": "`` is ``what`` (check labels); ``msg`` is empty.
    """
    text = _text(message)
    if text in {"", "failed"}:
        return "", ""
    head, sep, tail = text.partition(": expected ")
    if sep:
        what = head.strip()
        body = tail
    elif text.startswith("expected ") and ", got " in text:
        what = ""
        body = text[len("expected ") :]
    else:
        what, sep2, msg = text.partition(": ")
        if not sep2:
            return text, ""
        return what.strip(), msg.strip()
    _expected, sep3, after = body.partition(", got ")
    if not sep3:
        return what, ""
    _actual, sep4, msg = after.partition(": ")
    if not sep4:
        return what, ""
    return what, msg.strip()


def fingerprint_summary(data: dict, *, source: str) -> Fingerprint:
    """Fingerprint one ``tbf_summary.json`` object."""
    if not isinstance(data, dict):
        raise ValueError("tbf_summary.json is not an object")
    totals = data.get("totals") if isinstance(data.get("totals"), dict) else None
    raw = data.get("failures")
    records = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
    declared = _as_int(totals.get("failures")) if totals is not None and "failures" in totals else None
    count = declared if declared is not None else len(records)
    error = _text(data.get("error"))
    failed = data.get("totals") is None or bool(error) or count > 0 or bool(records)
    failures = _sorted_ids(
        FailureId(
            test=_text(item.get("test")),
            what=_text(item.get("what")),
            msg=_prefix(item.get("msg")),
        )
        for item in records
    )
    return Fingerprint(
        source=source,
        verdict="fail" if failed else "pass",
        failure_count=count,
        failures=failures,
    )


def fingerprint_junit(xml: str, *, source: str) -> Fingerprint:
    """Fingerprint a JUnit document (``<testsuites>`` or one ``<testsuite>``)."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError(f"invalid JUnit XML: {exc}") from exc
    tag = _local(root.tag)
    if tag == "testsuites":
        suites = [el for el in list(root) if _local(el.tag) == "testsuite"]
        declared_failures = _as_int(root.get("failures")) or 0
        declared_errors = _as_int(root.get("errors")) or 0
    elif tag == "testsuite":
        suites = [root]
        declared_failures = 0
        declared_errors = 0
    else:
        raise ValueError(f"not a JUnit document (root <{tag}>)")
    found: list[FailureId] = []
    for suite in suites:
        declared_failures += _as_int(suite.get("failures")) or 0
        declared_errors += _as_int(suite.get("errors")) or 0
        for case in list(suite):
            if _local(case.tag) != "testcase":
                continue
            test = _text(case.get("name")) or _text(case.get("classname")) or "test"
            for child in list(case):
                ctag = _local(child.tag)
                if ctag == "error":
                    declared_errors += 1
                elif ctag == "failure":
                    message = child.get("message")
                    if message is None or not str(message).strip():
                        raw = child.text or ""
                        message = raw.split("\n", 1)[1] if "\n" in raw else raw
                    what, msg = _split_junit_message(str(message))
                    found.append(FailureId(test=test, what=_text(what), msg=_prefix(msg)))
    failed = bool(found) or declared_failures > 0 or declared_errors > 0
    return Fingerprint(
        source=source,
        verdict="fail" if failed else "pass",
        failure_count=len(found),
        failures=_sorted_ids(found),
    )


def locate_result(path: Path) -> Path:
    """Resolve a file or a directory to one summary or JUnit file.

    A directory uses ``tbf_summary.json`` when that file is present. Otherwise
    it uses ``junit.xml``, ``report.xml``, or the only ``*.xml`` in the directory.
    """
    if path.is_dir():
        summary = path / "tbf_summary.json"
        if summary.is_file():
            return summary
        preferred = [path / name for name in _JUNIT_NAMES if (path / name).is_file()]
        if len(preferred) == 1:
            return preferred[0]
        if len(preferred) > 1:
            raise ValueError(f"multiple JUnit XML files in {path}")
        xmls = sorted(item for item in path.iterdir() if item.is_file() and item.suffix.lower() == ".xml")
        if len(xmls) == 1:
            return xmls[0]
        if not xmls:
            raise ValueError(f"no tbf_summary.json or JUnit XML in {path}")
        raise ValueError(f"multiple JUnit XML files in {path}")
    if path.is_file():
        return path
    raise ValueError(f"not a file or directory: {path}")


def _fingerprint_text(text: str, *, source: str, file_path: Path) -> Fingerprint:
    stripped = text.lstrip()
    name = file_path.name.lower()
    if name.endswith(".xml") or stripped.startswith("<") or stripped.startswith("<?xml"):
        return fingerprint_junit(text, source=source)
    try:
        loaded = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"not JSON or JUnit XML: {exc}") from exc
    return fingerprint_summary(loaded, source=source)


def load_fingerprint(path: str | Path) -> Fingerprint:
    """Load one result file or directory."""
    given = Path(path)
    src = locate_result(given)
    text = src.read_text(encoding="utf-8-sig")
    return _fingerprint_text(text, source=str(given), file_path=src)


def _render(items: Sequence[Fingerprint], identical: bool) -> tuple[list[str], dict]:
    status = "PASS" if identical else "FAIL"
    lines = [f"xsim: {status} identical={'yes' if identical else 'NO'} results={len(items)}"]
    for item in items:
        lines.append(f"  {item.source}: verdict={item.verdict} failures={item.failure_count}")
        for fail in item.failures:
            lines.append(f"    - {fail.test} what={fail.what} msg={fail.msg}")
    if not identical and items:
        base = items[0]
        base_ids = tuple(sorted((fail.test, fail.what, fail.msg) for fail in base.failures))
        for other in items[1:]:
            if other.comparable() == base.comparable():
                continue
            lines.append(f"mismatch: {base.source} != {other.source}")
            if base.verdict != other.verdict:
                lines.append(f"  verdict {base.verdict} != {other.verdict}")
            if base.failure_count != other.failure_count:
                lines.append(f"  failures {base.failure_count} != {other.failure_count}")
            other_ids = tuple(sorted((fail.test, fail.what, fail.msg) for fail in other.failures))
            if base_ids != other_ids:
                lines.append("  failure identity differs")
    data = {
        "status": status,
        "identical": identical,
        "results": [item.as_dict() for item in items],
    }
    return lines, data


def gate(paths: Sequence[str | Path], *, fmt: str = "human", emit: bool = True) -> int:
    """Compare result sets. Returns 0 when they match, 1 on a mismatch, 2 on bad input."""
    if len(paths) < 2:
        print("tbf: xsim: need two or more result files or directories", file=sys.stderr)
        return 2
    loaded: list[Fingerprint] = []
    for path in paths:
        try:
            loaded.append(load_fingerprint(path))
        except (OSError, ValueError) as exc:
            print(f"tbf: xsim: {path}: {exc}", file=sys.stderr)
            return 2
    base = loaded[0].comparable()
    identical = all(item.comparable() == base for item in loaded[1:])
    lines, data = _render(loaded, identical)
    if emit:
        emit_format(fmt, lines, data)
    return 0 if identical else 1
