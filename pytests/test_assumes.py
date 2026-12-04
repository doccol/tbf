"""Assume cross-check. No simulator, no sby, no network."""

from __future__ import annotations

import json
from pathlib import Path

from tbf.cli import main
from tbf.formal import Cycle, check_assumes


INIT = """
-- psl assume_init_reset : assume init = '1' -> i_Rst = '1';
"""


def _cycles(*rows: dict[str, str]):
    return [Cycle(values=dict(row)) for row in rows]


def test_assume_init_reset_holds():
    steps = _cycles({"init": "1", "i_Rst": "1"}, {"init": "0", "i_Rst": "0"})
    report = check_assumes(INIT, steps)
    assert report.holds == 1
    assert report.violations == 0
    assert report.ok
    assert report.results[0].status == "hold"
    assert report.results[0].name == "assume_init_reset"


def test_assume_init_reset_violates():
    steps = _cycles({"init": "1", "i_Rst": "0"}, {"init": "0", "i_Rst": "1"})
    report = check_assumes(INIT, steps)
    assert report.violations == 1
    assert report.results[0].status == "violate"
    assert report.results[0].cycle == 0
    assert report.ok is False


def test_always_implication_vacuous():
    text = "-- psl assume_mutex : assume always wr = '1' -> rd = '0';\n"
    steps = _cycles({"wr": "0", "rd": "1"}, {"wr": "0", "rd": "0"})
    report = check_assumes(text, steps)
    assert report.vacuous == 1
    assert report.ok
    strict = check_assumes(text, steps, strict_vacuity=True)
    assert strict.vacuous == 1
    assert strict.ok is False


def test_missing_signal_skipped():
    text = "-- psl assume_foo : assume always i_Foo = '1';\n"
    steps = _cycles({"i_Rst": "1"}, {"i_Rst": "0"})
    report = check_assumes(text, steps)
    assert report.skipped == 1
    assert report.results[0].status == "skipped"
    assert report.ok


def test_and_or_not_and_integer():
    text = """
    -- psl assume_mix : assume always (not (i_Wr = '1') or i_Rd = '0') and i_Div < 8;
    """
    steps = _cycles({"i_Wr": "0", "i_Rd": "1", "i_Div": "0111"})
    report = check_assumes(text, steps)
    assert report.results[0].status == "hold"
    bad = check_assumes(text, _cycles({"i_Wr": "1", "i_Rd": "1", "i_Div": "1"}))
    assert bad.results[0].status == "violate"
    wide = check_assumes(text, _cycles({"i_Wr": "0", "i_Rd": "0", "i_Div": "1000"}))
    assert wide.results[0].status == "violate"


def test_case_insensitive_name():
    text = "-- psl assume_rst : assume always i_rst = '0';\n"
    steps = _cycles({"I_RST": "0"})
    report = check_assumes(text, steps)
    assert report.results[0].status == "hold"


def test_cli_check_assumes_json(tmp_path: Path, capsys):
    formal = tmp_path / "formal.vhd"
    formal.write_text(INIT, encoding="utf-8")
    trace = tmp_path / "trace.json"
    trace.write_text(
        json.dumps(
            {
                "steps": [
                    {"init": "1", "i_Rst": "1"},
                    {"init": "0", "i_Rst": "0"},
                ]
            }
        ),
        encoding="utf-8",
    )
    rc = main(
        [
            "formal",
            "--check-assumes",
            str(formal),
            "--trace",
            str(trace),
            "--format",
            "json",
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    data = json.loads(out)
    for key in ("holds", "violations", "vacuous", "skipped", "results", "ok"):
        assert key in data
    assert data["holds"] == 1
    assert data["violations"] == 0
    assert data["ok"] is True
    assert data["results"][0]["status"] == "hold"

    bad = tmp_path / "bad.json"
    bad.write_text(
        json.dumps({"steps": [{"init": "1", "i_Rst": "0"}]}),
        encoding="utf-8",
    )
    rc = main(
        [
            "verify",
            "formal",
            "--check-assumes",
            str(formal),
            "--trace",
            str(bad),
            "--format",
            "human",
        ]
    )
    text = capsys.readouterr().out
    assert rc == 1
    assert "violate" in text
    assert "assume_init_reset: violate at cycle 0" in text
