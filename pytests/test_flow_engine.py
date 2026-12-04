"""Flow engine: script compile, parse, isolate retry, reports, YAML tables."""

from __future__ import annotations

import re
from pathlib import Path

from tbf_flow.flow import flow
from tbf_flow.report import to_html, to_llm, to_mermaid
from tbf_flow.runner import parse_run, run_flows
from tbf_flow.script import compile_flows
from tbf_flow.tables import load_table

GOLDEN = """\
flow boot
step reset
cmd uart tx AA
run 100
wait all 100000
arm frame
expect_seq "uart.tx, uart.rx" 5000
endflow
"""

PARALLEL = """\
flow par
step a
cmd uart tx 1
step b
cmd wb write 4 1
wait all 100000
endflow
"""


@flow(name="boot")
def boot(rig):
    with rig.step("reset"):
        rig.ep("uart").tx("AA")
        rig.run(100)
    rig.mon.arm("frame")
    rig.expect_sequence(["uart.tx", "uart.rx"], within_ns=5000)
    rig.check_delta("uart.tx", "uart.rx", 10, 100, "turnaround")


@flow(name="par")
def par(rig):
    with rig.parallel():
        with rig.step("a"):
            rig.ep("uart").tx(1)
        with rig.step("b"):
            rig.ep("wb").write(4, 1)


def test_compile_golden():
    assert compile_flows([boot]) == GOLDEN


def test_parallel_step_semantics():
    text = compile_flows([par])
    assert text == PARALLEL
    assert text.count("wait all") == 1
    compiled = boot()
    assert any(op[0] == "wait" and op[1] == "all" for op in compiled.ops)
    assert compiled.post_checks[0].what == "turnaround"


PASS_OUT = """\
TBF STEP 1 reset t_ns=0
TBF EVT t_ns=10 src=uart kind=tx val=AA
TBF EVT t_ns=40 src=uart kind=rx val=AA
TBF FLOW boot RESULT=PASS fails=0 t_start_ns=0 t_end_ns=100
"""

FAIL_OUT = """\
TBF STEP 1 reset t_ns=0
TBF EVT t_ns=10 src=uart kind=tx val=AA
TBF FAIL tb_tbf_rig.boot @ 40 ns  seed=3 test_seed=3  mon=frame: timeout
"""

MISSING_OUT = """\
TBF STEP 1 reset t_ns=5
TBF FAIL tb_tbf_rig.boot @ 15 ns  seed=1 test_seed=1  mon=frame: dropped
"""


def test_parse_pass_fail_missing():
    ok = parse_run(PASS_OUT, [boot()])[0]
    assert ok.status == "PASS"
    assert ok.steps[0].t_ns == 0
    assert len(ok.events) == 2
    bad = parse_run(FAIL_OUT, [boot()])[0]
    assert bad.status == "FAIL"
    assert bad.fail_ns == 40
    assert bad.monitor == "frame"
    assert bad.active_step == "reset"
    assert "RESULT" not in FAIL_OUT or bad.status == "FAIL"
    missing = parse_run(MISSING_OUT, [boot()])[0]
    assert missing.status == "FAIL"
    assert missing.fail_line.startswith("TBF FAIL")


LATE_FAIL_OUT = """\
TBF STEP 1 reset t_ns=0
TBF FLOW boot RESULT=PASS fails=0 t_start_ns=0 t_end_ns=100
TBF EVT t_ns=10 src=dev kind=done val=1
** Error: 100ns+0: TBF FAIL rig.boot @ 100 ns  seed=1 test_seed=2  no_checks:   -- test ran 0 checks
TBF RESULT FAIL
"""


def test_failure_after_the_last_flow_line_belongs_to_that_flow():
    # Finish rules (no_checks, scoreboard drain) fire after the last TBF FLOW line.
    rec = parse_run(LATE_FAIL_OUT, [boot()])[0]
    assert rec.status == "FAIL"
    assert "no_checks" in rec.fail_line
    assert len(rec.events) == 1


QUESTA_PASS_OUT = """\
# TBF STEP 1 reset t_ns=0
# TBF EVT t_ns=10 src=uart kind=tx val=AA
# TBF EVT t_ns=40 src=uart kind=rx val=AA
# TBF FLOW boot RESULT=PASS fails=0 t_start_ns=0 t_end_ns=100
"""


def test_parse_run_accepts_questa_hash_prefix():
    """Questa prefixes stdout and transcript.log lines with '# '."""
    rec = parse_run(QUESTA_PASS_OUT, [boot()])[0]
    assert rec.status == "PASS"
    assert rec.steps[0].name == "reset"
    assert len(rec.events) == 2
    assert rec.events[0].src == "uart"
    assert rec.events[1].val == "AA"


def test_parse_run_reads_questa_transcript_log(tmp_path):
    """vsim -l transcript.log may hold the TBF lines when stdout is empty."""
    from tbf_flow.runner import attach_sim_logs

    (tmp_path / "transcript.log").write_text(QUESTA_PASS_OUT, encoding="utf-8")
    rec = parse_run(attach_sim_logs("vsim: quiet stdout\n", tmp_path), [boot()])[0]
    assert rec.status == "PASS"
    assert len(rec.events) == 2


QUESTA_PASS_OUT_AFTER_FLOW = """\
# TBF STEP 1 reset t_ns=0
# TBF FLOW boot RESULT=PASS fails=0 t_start_ns=0 t_end_ns=100
# TBF EVT t_ns=10 src=uart kind=tx val=AA
# TBF EVT t_ns=40 src=uart kind=rx val=AA
"""


def test_attach_sim_logs_does_not_duplicate_stdout_and_transcript(tmp_path):
    """vsim writes the same '# TBF ...' lines to stdout and transcript.log.

    Cross-sim on the laptop saw exactly 2x Questa events (8 vs 16, 40 vs 80)
    because attach_sim_logs appended transcript.log on top of stdout.
    events_from_text is the path used by the TB universes.
    """
    from tbf.metamorphic import events_from_text
    from tbf_flow.runner import attach_sim_logs

    (tmp_path / "transcript.log").write_text(QUESTA_PASS_OUT, encoding="utf-8")
    text = attach_sim_logs(QUESTA_PASS_OUT, tmp_path)
    assert len(events_from_text(text)) == 2

    (tmp_path / "transcript.log").write_text(QUESTA_PASS_OUT_AFTER_FLOW, encoding="utf-8")
    rec = parse_run(attach_sim_logs(QUESTA_PASS_OUT_AFTER_FLOW, tmp_path), [boot()])[0]
    assert rec.status == "PASS"
    assert len(rec.events) == 2


def test_attach_sim_logs_does_not_duplicate_transcript_and_stdout_txt(tmp_path):
    """Do not append both transcript.log and stdout.txt when they match."""
    from tbf.metamorphic import events_from_text
    from tbf_flow.runner import attach_sim_logs

    (tmp_path / "transcript.log").write_text(QUESTA_PASS_OUT, encoding="utf-8")
    (tmp_path / "stdout.txt").write_text(QUESTA_PASS_OUT, encoding="utf-8")
    text = attach_sim_logs("vsim: quiet stdout\n", tmp_path)
    assert len(events_from_text(text)) == 2


def _script_names(cmd: list[str]) -> list[str]:
    script = ""
    for arg in cmd:
        if arg.startswith("g_SCRIPT="):
            script = Path(arg.split("=", 1)[1]).read_text(encoding="utf-8")
    return re.findall(r"^flow (\S+)", script, flags=re.M)


def test_isolate_leak_and_fail(tmp_path):
    @flow(name="good")
    def good(rig):
        with rig.step("a"):
            rig.run(1)

    @flow(name="leak")
    def leak(rig):
        with rig.step("b"):
            rig.run(1)

    @flow(name="bad")
    def bad(rig):
        with rig.step("c"):
            rig.run(1)

    def stub(cmd: list[str]) -> tuple[int, str]:
        names = _script_names(cmd)
        if names == ["good", "leak", "bad"]:
            return 1, (
                "TBF STEP 1 a t_ns=0\n"
                "TBF FLOW good RESULT=PASS fails=0 t_start_ns=0 t_end_ns=10\n"
                "TBF STEP 1 b t_ns=20\n"
                "TBF FAIL tb_tbf_rig.leak @ 30 ns  seed=1 test_seed=1  mon=leak_mon: boom\n"
            )
        if names == ["leak"]:
            return 0, (
                "TBF STEP 1 b t_ns=0\n"
                "TBF FLOW leak RESULT=PASS fails=0 t_start_ns=0 t_end_ns=5\n"
            )
        if names == ["bad"]:
            return 1, (
                "TBF STEP 1 c t_ns=0\n"
                "TBF FAIL tb_tbf_rig.bad @ 7 ns  seed=2 test_seed=2  mon=bad_mon: no\n"
            )
        raise AssertionError(names)

    results = run_flows(
        [good, leak, bad],
        tb="tb_tbf_rig",
        sim="nvc",
        workdir=tmp_path,
        generics={"g_SEED": "1"},
        profile="nightly",
        isolate=True,
        runner=stub,
    )
    by = {r.name: r for r in results}
    assert by["good"].status == "PASS"
    assert by["leak"].status == "LEAK"
    assert by["leak"].fail_ns == 30
    assert by["leak"].monitor == "leak_mon"
    assert by["bad"].status == "FAIL"
    assert by["bad"].fail_ns == 7
    assert by["bad"].monitor == "bad_mon"


def test_reports_contain_fail_ns_and_monitor():
    rec = parse_run(FAIL_OUT, [boot()])[0]
    rec.reproducer = "python -m tbf run tb_tbf_rig --sim nvc -g g_SCRIPT=/tmp/s"
    rec.profile = "nightly"
    text = to_llm([rec])
    assert "fail_ns=40" in text
    assert "monitor=frame" in text
    assert "seed=3" in text
    diagram = to_mermaid(rec)
    assert "FAIL" in diagram
    assert "40" in diagram
    page = to_html([rec])
    assert 'class="mermaid"' in page
    assert "40" in page
    assert "frame" in page
    assert "reset" in page


TABLE = """\
- name: boot
  steps:
    - step: reset
      cmd: [uart, tx, AA]
      run: 100
    - arm: frame
    - expect_seq: [uart.tx, uart.rx, 5000]
  checks:
    - [uart.tx, uart.rx, 10, 100, turnaround]
"""


def test_table_matches_dsl():
    loaded = load_table(TABLE)
    assert compile_flows(loaded) == compile_flows([boot])
    assert loaded[0].post_checks[0].what == boot().post_checks[0].what
    assert loaded[0].post_checks[0].lo_ns == 10
