"""JUnit XML from a ``tbf_summary.json`` object.

CI parsers read ``<testsuites>`` / ``<testsuite>`` / ``<testcase>``. A bench
check that failed is a ``<failure>`` child. A run that never produced a bench
verdict is an ``<error>`` child. A repeated run adds a ``tbf_repeat`` property
and, when the iterations mix PASS with a failure, ``tbf_flaky`` plus a
``FLAKY`` marker on the failure or error.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

__all__ = [
    "junit_from_summary",
    "summaries_to_junit",
    "summary_to_junit",
    "write_junit_text",
]


def _xml_text(value: object) -> str:
    """Drop characters ElementTree will not put in a document."""
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    return "".join(ch for ch in text if ch in "\t\n\r" or ord(ch) >= 32)


def _clip(value: object, limit: int = 400) -> str:
    text = _xml_text(value).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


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


def _seconds(value: float) -> str:
    text = f"{max(0.0, value):.6f}".rstrip("0").rstrip(".")
    return text or "0"


def _case_seconds(row: dict) -> float:
    start = _as_int(row.get("t_start_ns"))
    end = _as_int(row.get("t_end_ns"))
    if start is None or end is None:
        return 0.0
    return max(0.0, (end - start) / 1e9)


def _wall_seconds(data: dict) -> float | None:
    wall = _as_int(data.get("wall_ms"))
    if wall is None:
        return None
    return max(0.0, wall / 1000.0)


def _suite_name(data: dict, tb: str | None) -> str:
    suite = data.get("suite")
    if isinstance(suite, str) and suite.strip():
        return _xml_text(suite).strip() or "tbf"
    if tb and str(tb).strip():
        return _xml_text(tb).strip() or "tbf"
    return "tbf"


def _row_failed(row: dict) -> bool:
    status = _xml_text(row.get("status")).strip().upper()
    if status in {"FAIL", "FAILED", "FAILURE"}:
        return True
    count = _as_int(row.get("failures"))
    return count is not None and count > 0


def _row_skipped(row: dict) -> bool:
    status = _xml_text(row.get("status")).strip().upper()
    return status in {"SKIP", "SKIPPED"}


def _run_failed(data: dict) -> bool:
    if _xml_text(data.get("error")).strip():
        return True
    totals = data.get("totals")
    if totals is None:
        return True
    failures = data.get("failures")
    if isinstance(failures, list) and any(isinstance(item, dict) for item in failures):
        return True
    if isinstance(totals, dict):
        count = _as_int(totals.get("failures"))
        if count is None and totals.get("failures") not in (None, "", 0, "0"):
            return True
        if count is not None and count > 0:
            return True
    tests = data.get("tests")
    if isinstance(tests, list):
        for row in tests:
            if isinstance(row, dict) and _row_failed(row):
                return True
    return False


def _flaky_label(data: dict) -> str:
    """``FLAKY`` plus the iteration list, or ``""`` when the run is stable."""
    if not isinstance(data, dict) or data.get("flaky") is not True:
        return ""
    iterations = data.get("iterations")
    if isinstance(iterations, list):
        shown = ", ".join(
            piece for piece in (_xml_text(item).strip() for item in iterations) if piece
        )
        if shown:
            return f"FLAKY (iterations {shown})"
    return "FLAKY"


def _repeat_value(data: dict) -> str | None:
    """Decimal ``repeat`` when the summary recorded more than one iteration."""
    if not isinstance(data, dict) or "repeat" not in data:
        return None
    count = _as_int(data.get("repeat"))
    if count is None or count <= 1:
        return None
    return str(count)


def _prefixed(text: str, prefix: str, limit: int) -> str:
    body = text.strip()
    if prefix:
        body = f"{prefix}: {body}" if body else prefix
    return _clip(body, limit)


def _failure_message(item: dict, *, prefix: str = "") -> str:
    what = _clip(item.get("what"), 80)
    expected = _clip(item.get("expected"), 160)
    actual = _clip(item.get("actual"), 160)
    msg = _clip(item.get("msg"), 160)
    parts: list[str] = []
    if what:
        parts.append(what)
    if expected or actual:
        parts.append(f"expected {expected}, got {actual}")
    if msg:
        parts.append(msg)
    return _prefixed(": ".join(parts) if parts else "failed", prefix, 400)


def _failure_body(item: dict, *, prefix: str = "") -> str:
    test = _clip(item.get("test"), 200)
    task = _clip(item.get("task"), 200)
    head = f"{test}/{task}" if task else test
    t_ns = item.get("t_ns")
    stamp = _xml_text(t_ns).strip()
    where = f"{head} @{stamp}ns".strip() if stamp else head
    detail = f"{where}\n{_failure_message(item)}".strip()
    if prefix:
        detail = f"{prefix}\n{detail}" if detail else prefix
    return _clip(detail, 4000)


def _add_failure(case: ET.Element, item: dict, *, prefix: str = "") -> None:
    node = ET.SubElement(
        case,
        "failure",
        {"message": _failure_message(item, prefix=prefix), "type": "tbf.failure"},
    )
    node.text = _failure_body(item, prefix=prefix)


def _group_failures(data: dict) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    items = data.get("failures")
    if not isinstance(items, list):
        return grouped
    for item in items:
        if not isinstance(item, dict):
            continue
        name = _xml_text(item.get("test")).strip()
        grouped.setdefault(name, []).append(item)
    return grouped


def _testcase(classname: str, name: str, seconds: float) -> ET.Element:
    return ET.Element(
        "testcase",
        {
            "classname": classname or "tbf",
            "name": name or "test",
            "time": _seconds(seconds),
        },
    )


def _synthetic(data: dict, classname: str, *, prefix: str = "") -> ET.Element:
    seconds = _wall_seconds(data) or 0.0
    case = _testcase(classname, classname or "tbf", seconds)
    totals = data.get("totals") if isinstance(data.get("totals"), dict) else {}
    count = _as_int(totals.get("failures")) if isinstance(totals, dict) else None
    items = data.get("failures")
    records = [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []
    if records or (count is not None and count > 0):
        if not records:
            records = [{"test": classname, "what": "fail", "msg": _xml_text(data.get("error"))}]
        for item in records:
            _add_failure(case, item, prefix=prefix)
        return case
    message = _prefixed(_xml_text(data.get("error") or "missing tbf_summary.json"), prefix, 400)
    node = ET.SubElement(case, "error", {"message": message, "type": "tbf.error"})
    node.text = message
    return case


def _testcases(data: dict, classname: str, *, prefix: str = "") -> list[ET.Element]:
    grouped = _group_failures(data)
    cases: list[ET.Element] = []
    consumed: set[str] = set()
    rows = data.get("tests")
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = _xml_text(row.get("name")).strip() or "test"
            case = _testcase(classname, name, _case_seconds(row))
            if name not in consumed:
                fails = grouped.pop(name, [])
                consumed.add(name)
            else:
                fails = []
            if _row_skipped(row) and not fails and not _row_failed(row):
                ET.SubElement(case, "skipped")
            elif fails or _row_failed(row):
                if not fails:
                    fails = [{"test": name, "what": "fail", "msg": _xml_text(row.get("msg"))}]
                for item in fails:
                    _add_failure(case, item, prefix=prefix)
            cases.append(case)
    for name, fails in grouped.items():
        case = _testcase(classname, name or classname or "test", 0.0)
        for item in fails:
            _add_failure(case, item, prefix=prefix)
        cases.append(case)
    marked = any(child.tag in {"failure", "error"} for case in cases for child in case)
    if _run_failed(data) and not marked:
        cases.append(_synthetic(data, classname, prefix=prefix))
    return cases


def _counts(cases: list[ET.Element]) -> tuple[int, int, int, int]:
    failures = errors = skipped = 0
    for case in cases:
        tags = {child.tag for child in list(case)}
        if "failure" in tags:
            failures += 1
        elif "error" in tags:
            errors += 1
        elif "skipped" in tags:
            skipped += 1
    return len(cases), failures, errors, skipped


def _build_suite(data: dict, *, tb: str | None) -> ET.Element:
    if not isinstance(data, dict):
        data = {"totals": None, "error": "tbf_summary.json is not an object", "suite": tb or "tbf"}
    classname = _suite_name(data, tb)
    label = _flaky_label(data)
    cases = _testcases(data, classname, prefix=label)
    tests, failures, errors, skipped = _counts(cases)
    wall = _wall_seconds(data)
    if wall is None:
        wall = 0.0
        for case in cases:
            try:
                wall += float(case.get("time") or 0)
            except ValueError:
                continue
    suite = ET.Element(
        "testsuite",
        {
            "name": classname,
            "tests": str(tests),
            "failures": str(failures),
            "errors": str(errors),
            "skipped": str(skipped),
            "time": _seconds(wall),
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    )
    props: list[tuple[str, str]] = []
    sim = _xml_text(data.get("sim")).strip()
    if sim:
        props.append(("sim", sim))
    if "seed" in data and data.get("seed") is not None:
        props.append(("seed", _xml_text(data.get("seed")).strip()))
    if data.get("schema_version") is not None:
        props.append(("schema_version", _xml_text(data.get("schema_version")).strip()))
    repeat = _repeat_value(data)
    if repeat is not None:
        props.append(("tbf_repeat", repeat))
    if label:
        props.append(("tbf_flaky", "true"))
    if props:
        block = ET.SubElement(suite, "properties")
        for key, value in props:
            ET.SubElement(block, "property", {"name": key, "value": value})
    for case in cases:
        suite.append(case)
    repro = _clip(data.get("repro_cmd"), 2000)
    if label:
        repro = _clip("\n".join(part for part in (repro, label) if part), 2000)
    if repro:
        out = ET.SubElement(suite, "system-out")
        out.text = repro
    error = _clip(data.get("error"), 2000)
    if error and label and "FLAKY" not in error:
        error = _clip(f"{label}: {error}", 2000)
    if error:
        err = ET.SubElement(suite, "system-err")
        err.text = error
    return suite


def _document(suites: list[ET.Element]) -> str:
    tests = failures = errors = skipped = 0
    seconds = 0.0
    for suite in suites:
        tests += int(suite.get("tests") or 0)
        failures += int(suite.get("failures") or 0)
        errors += int(suite.get("errors") or 0)
        skipped += int(suite.get("skipped") or 0)
        try:
            seconds += float(suite.get("time") or 0)
        except ValueError:
            continue
    root = ET.Element(
        "testsuites",
        {
            "name": "tbf",
            "tests": str(tests),
            "failures": str(failures),
            "errors": str(errors),
            "skipped": str(skipped),
            "time": _seconds(seconds),
        },
    )
    for suite in suites:
        root.append(suite)
    ET.indent(root, space="  ")
    body = ET.tostring(root, encoding="unicode", short_empty_elements=False)
    if not body.endswith("\n"):
        body += "\n"
    return '<?xml version="1.0" encoding="utf-8"?>\n' + body


def summary_to_junit(data: dict, *, tb: str | None = None) -> str:
    """Return JUnit XML for one ``tbf_summary.json`` object."""
    return _document([_build_suite(data, tb=tb)])


def summaries_to_junit(items: list[dict], *, tb: str | None = None) -> str:
    """Return one document with one ``<testsuite>`` per summary object."""
    suites = [_build_suite(item, tb=tb) for item in items] if items else []
    if not suites:
        empty = {
            "suite": tb or "tbf",
            "totals": {"tests": 0, "checks": 0, "failures": 0, "passed_tests": 0},
        }
        suites = [_build_suite(empty, tb=tb)]
    return _document(suites)


def junit_from_summary(path: str | Path, *, tb: str | None = None) -> str:
    """Read ``tbf_summary.json`` and return JUnit XML.

    Raises ``OSError`` when the file cannot be read, ``ValueError`` when it
    is not a JSON object, and ``json.JSONDecodeError`` when it is not JSON.
    """
    loaded = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("tbf_summary.json is not an object")
    return summary_to_junit(loaded, tb=tb)


def write_junit_text(path: str | Path, xml: str) -> Path:
    """Atomically write JUnit XML. Returns the destination path."""
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    try:
        tmp.write_text(xml, encoding="utf-8", newline="\n")
        os.replace(tmp, dest)
    except OSError:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise
    return dest
