"""Offline tests for the bench-adequacy campaign engine."""

from __future__ import annotations

from tbf_cosim.sims import repo_root
import json
from pathlib import Path

from tbf.campaign import (
    OPS,
    apply_mutant,
    enumerate_mutants,
    instrument_observer,
    parse_ports,
    run_campaign,
    sample_mutants,
    summary_lines,
    tokenize,
    write_report,
)
from _tbf_cli_util import require_files
from tbf_cosim.sims import tbf_lib_dir

REPO = repo_root()
TIMER = REPO / "lib" / "timer" / "rtl" / "timer_ctrl.vhd"
FIFO = REPO / "lib" / "common" / "rtl" / "byte_fifo.vhd"

FIXTURE = """
-- a < b and c
entity e is
  port (
    clk : in std_logic;
    rst : in std_logic;
    en  : in std_logic;
    a   : in std_logic;
    b   : in std_logic;
    d   : in std_logic;
    s   : in std_logic_vector(1 downto 0);
    q   : out std_logic
  );
end entity e;

architecture rtl of e is
begin
  process (clk)
  begin
    if rst = '1' then
      q <= '0';
    elsif en = '1' and a < b then
      q <= d;
    end if;
    case s is
      when "00" =>
        q <= '0';
      when "01" =>
        q <= '1';
      when others =>
        q <= d;
    end case;
  end process;
  -- a < b and c
  report "a < b and c";
end architecture rtl;
"""


def _by_op(mutants):
    out = {}
    for mutant in mutants:
        out.setdefault(mutant.op, []).append(mutant)
    return out


def test_tokenize_skips_comments_and_keeps_strings():
    text = '-- a < b and "nope"\n/* x"zz" and < */\nx"FC"\nr_IR(0)\'length\n'
    toks = tokenize(text)
    assert [tok.text for tok in toks if tok.kind == "str"] == ['x"FC"']
    assert not any(tok.kind == "char" for tok in toks)
    assert any(tok.kind == "op" and tok.text == "'" for tok in toks)
    assert any(tok.kind == "ident" and tok.text == "length" for tok in toks)
    kinds = [tok.kind for tok in tokenize("en = '1'")]
    assert kinds == ["ident", "op", "char"]


def test_fixture_ops_and_no_comment_edits():
    mutants = enumerate_mutants(FIXTURE)
    grouped = _by_op(mutants)
    rel = grouped["rel"]
    assert len(rel) == 1
    assert rel[0].orig == "<" and rel[0].repl == "<="
    assert all(mutant.orig != "<=" for mutant in rel)
    inv = grouped["inv"]
    assert len(inv) == 1 and inv[0].orig == "'1'" and inv[0].repl == "'0'"
    assert "en" in inv[0].desc
    rst = grouped["rst"]
    assert len(rst) == 1 and rst[0].repl == "false" and "rst" in rst[0].orig
    assert "if false then" in apply_mutant(FIXTURE, rst[0])
    andor = grouped["andor"]
    assert len(andor) == 1 and andor[0].orig == "and" and andor[0].repl == "or"
    case = grouped["case"]
    assert len(case) == 1
    swapped = apply_mutant(FIXTURE, case[0])
    assert swapped.index('when "01"') < swapped.index('when "00"')
    assert "when others" in swapped
    stuck = grouped["stuck"]
    assert stuck
    assert all("q <= q" in apply_mutant(FIXTURE, mutant) for mutant in stuck)
    assert "const" not in grouped
    arch = FIXTURE.lower().find("architecture")
    for mutant in mutants:
        assert mutant.orig != mutant.repl
        assert apply_mutant(FIXTURE, mutant) != FIXTURE
        assert all(start >= arch for start, _end, _repl in mutant.edits)


def test_real_rtl_mutants_are_plausible():
    require_files(TIMER, FIFO)
    for path in (TIMER, FIFO):
        text = path.read_text(encoding="utf-8")
        mutants = enumerate_mutants(text)
        arch = next(
            tok.start for tok in tokenize(text)
            if tok.kind == "ident" and tok.text.lower() == "architecture"
        )
        ids = [mutant.id for mutant in mutants]
        assert len(ids) == len(set(ids))
        counts = _by_op(mutants)
        for op in ("rel", "inv", "rst", "andor", "const", "stuck"):
            assert counts.get(op), f"{path.name} missing {op}"
        if path.name.startswith("timer"):
            assert counts.get("case")
            assert len(mutants) > 20
        for mutant in mutants:
            assert apply_mutant(text, mutant) != text
            assert all(start >= arch for start, _end, _repl in mutant.edits)


def test_sample_is_deterministic_and_stratified():
    require_files(TIMER)
    mutants = enumerate_mutants(TIMER.read_text(encoding="utf-8"))
    assert sample_mutants(mutants, 0, 1) == mutants
    assert sample_mutants(mutants, len(mutants), 4) == mutants
    first = sample_mutants(mutants, 5, 3)
    assert first == sample_mutants(mutants, 5, 3)
    present = [op for op in OPS if any(mutant.op == op for mutant in mutants)]
    picked = sample_mutants(mutants, len(present), 9)
    assert set(present) <= {mutant.op for mutant in picked}
    lines = [mutant.line for mutant in picked]
    assert lines == sorted(lines)


def test_ports_and_observer():
    require_files(TIMER, FIFO)
    timer = TIMER.read_text(encoding="utf-8")
    ports = {port.name: port for port in parse_ports(timer)}
    assert ports["o_RData"].kind == "vector" and ports["o_RData"].width == 32
    assert ports["o_RData"].mode == "out"
    assert ports["o_Ack"].kind == "bit" and ports["o_Ack"].width == 1
    assert ports["i_Addr"].mode == "in"
    fifo = FIFO.read_text(encoding="utf-8")
    level = {port.name: port for port in parse_ports(fifo)}["o_Level"]
    assert level.kind == "vector" and level.width == 8
    observed = instrument_observer(fifo)
    assert "p_tbf_obs" in observed
    for port in parse_ports(fifo):
        if port.mode == "out":
            assert port.name in observed
    assert "to_hstring(std_logic_vector(o_Level))" in observed
    assert observed.strip().endswith("end architecture RTL;")
    timer_obs = instrument_observer(timer)
    assert "p_tbf_obs" in timer_obs
    for name in ("o_RData", "o_Ack", "o_IRQ", "o_PWM0", "o_PWM1"):
        assert name in timer_obs
    assert timer_obs.strip().endswith("end architecture RTL;")


def _summary(path: Path, obs: str) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "tbf_summary.json").write_text(
        json.dumps({"tests": [{"t_end_ns": 100}], "totals": {"failures": 0}}),
        encoding="utf-8",
    )
    (path / "tbf_obs.txt").write_text(obs, encoding="utf-8")


def _dut_copy(cmd: list[str], name: str) -> str:
    srcs = []
    index = 0
    while index < len(cmd):
        if cmd[index] == "--src":
            srcs.append(cmd[index + 1])
            index += 2
            continue
        index += 1
    match = next(item for item in srcs if Path(item).name == name)
    return Path(match).read_text(encoding="utf-8")


def test_run_campaign_fake_runner(tmp_path):
    dut = tmp_path / "toy.vhd"
    dut.write_text(FIXTURE, encoding="utf-8")
    bench = tmp_path / "tb_toy.vhd"
    bench.write_text("entity tb_toy is end;\n", encoding="utf-8")

    def runner(cmd, env, timeout):
        del env, timeout
        workdir = Path(cmd[cmd.index("--workdir") + 1])
        sim = cmd[cmd.index("--sim") + 1]
        text = _dut_copy(cmd, dut.name)
        parts = set(workdir.parts)
        if "andor000" in parts:
            _summary(workdir, "BASE")
            return None, "partial"
        if "stuck000" in parts and sim == "s2":
            _summary(workdir, "BASE")
            return 0, "TBF RESULT PASS"
        if "q <= q" in text:
            _summary(workdir, "DIFF")
            return 1, "TBF RESULT FAIL"
        if "case000" in parts:
            _summary(workdir, "DIFF")
            return 0, "TBF RESULT PASS"
        _summary(workdir, "BASE")
        return 0, "TBF RESULT PASS"

    report = run_campaign(
        ["tb_toy"], ["s1", "s2"], dut, tmp_path / "camp",
        src=[str(bench), str(dut)], signals=False, jobs=1, runner=runner,
    )
    assert report["schema"] == "tbf.adequacy/1"
    assert report["baselines"]["tb_toy"]["s1"]["verdict"] == "SURVIVE"
    assert report["baselines"]["tb_toy"]["s1"]["end_ns"] == 100
    rows = {row["id"]: row for row in report["mutants"]}
    assert rows["stuck001"]["results"]["tb_toy"]["s1"]["verdict"] == "KILL"
    assert rows["andor000"]["results"]["tb_toy"]["s1"]["verdict"] == "TIMEOUT"
    assert rows["case000"]["results"]["tb_toy"]["s1"]["class"] == "unchecked"
    assert rows["rst000"]["results"]["tb_toy"]["s1"]["class"] == "unexercised"
    assert rows["rel000"]["results"]["tb_toy"]["s1"]["class"] == "unexercised"
    assert "stuck000" in report["agreement"]["disagree"]
    assert report["agreement"]["agree"] < report["agreement"]["total"]
    assert report["combined"]["s1"]["valid"] > 0
    score = report["scores"]["tb_toy"]["s1"]
    assert score["timeout"] >= 1 and score["killed"] >= score["timeout"]
    assert score["unchecked"] >= 1 and score["unexercised"] >= 1
    assert any(item["id"] == "rel000" and "<" in item["orig"] for item in report["survivors"])
    json_path, html_path = write_report(report, tmp_path / "camp")
    assert json_path.is_file() and html_path.is_file()
    page = html_path.read_text(encoding="utf-8")
    assert "&lt;" in page
    lines = summary_lines(report)
    assert lines[0].startswith("tbf: adequacy tb=tb_toy sim=s1 score=")
    assert any(line.startswith("tbf: adequacy agree=") for line in lines)


def test_signal_faults_and_skip_note(tmp_path):
    dut_text = """
entity toy is
  port (q : out std_logic);
end entity toy;
architecture rtl of toy is
  signal r : std_logic;
begin
  r <= '0';
  q <= r;
end architecture rtl;
"""
    dut = tmp_path / "toy.vhd"
    dut.write_text(dut_text, encoding="utf-8")
    wired = tmp_path / "tb_cap.vhd"
    wired.write_text(
        "entity tb_cap is end;\narchitecture sim of tb_cap is\nbegin\n"
        "  u_dut : entity work.toy port map (q => open);\n"
        "  -- calls tbf_fault_load\nend;\n",
        encoding="utf-8",
    )
    bare = tmp_path / "tb_bare.vhd"
    bare.write_text("entity tb_bare is end;\narchitecture sim of tb_bare is\nbegin\nend;\n", encoding="utf-8")
    seen: list[str] = []

    def runner(cmd, env, timeout):
        del timeout
        workdir = Path(cmd[cmd.index("--workdir") + 1])
        _summary(workdir, "BASE")
        spec = env.get("TBF_FAULT_SPEC")
        if spec is None:
            return 0, "TBF RESULT PASS"
        seen.append(spec)
        if '"kind":"sa1"' in spec:
            return 0, "TBF RESULT PASS"
        kind = "seu" if '"kind":"seu"' in spec else "sa0"
        return 1, f"TBF RESULT FAIL\nTBF_FAULT_BIND kind={kind}"

    report = run_campaign(
        ["tb_cap"], ["fork"], dut, tmp_path / "sig",
        src=[str(wired), str(dut)], signals=True, seu=1, jobs=1,
        runner=runner, cap_sims={"fork"},
    )
    assert seen
    assert all("TBF_FAULT_SPEC" not in item for item in seen)
    payload = json.loads(seen[0])
    assert "faults" in payload or payload.get("kind") == "seu" or "signal" in json.dumps(payload)
    entries = report["signals"]["tb_cap"]["fork"]
    verdicts = {entry["verdict"] for entry in entries}
    assert "KILL" in verdicts and "INVALID" in verdicts
    assert any(entry["path"].startswith("u_dut:") for entry in entries)
    lines = summary_lines(report)
    assert any(line.startswith("tbf: adequacy unobserved tb=tb_cap sim=fork signals=") for line in lines)

    seen.clear()
    skipped = run_campaign(
        ["tb_bare"], ["fork"], dut, tmp_path / "skip",
        src=[str(bare), str(dut)], signals=True, jobs=1,
        runner=runner, cap_sims={"fork"},
    )
    assert not seen
    assert any("bench does not call tbf_fault_load" in note for note in skipped["notes"])
    quiet = run_campaign(
        ["tb_cap"], ["s1"], dut, tmp_path / "nocap",
        src=[str(wired), str(dut)], signals=True, jobs=1,
        runner=runner, cap_sims=set(),
    )
    assert any("no TBF_CAP_FAULT simulator" in note for note in quiet["notes"])


def test_char_literal_after_reserved_word_is_not_a_tick():
    """Regression: ``else '0'`` lexed as tick + num, giving bogus const mutants."""
    toks = tokenize("a <= '1' when b else '0'; n := x'length; m := f(x)'high;")
    kinds = [(tok.kind, tok.text) for tok in toks]
    assert ("char", "'0'") in kinds
    assert ("num", "0") not in kinds
    assert kinds[kinds.index(("ident", "x")) + 1] == ("op", "'")
    assert kinds[kinds.index(("op", ")")) + 1] == ("op", "'")
    require_files(TIMER)
    timer = TIMER.read_text(encoding="utf-8")
    consts = [m for m in enumerate_mutants(timer, ["const"]) if m.line in (71, 72, 73)]
    assert consts == []


def test_signal_plan_skips_input_ports(tmp_path):
    """Input ports are collapsed into bench nets and never bind; only outputs and internals are faulted."""
    dut = tmp_path / "toy.vhd"
    dut.write_text(
        "entity toy is\n  port (a : in std_logic; q : out std_logic);\nend entity toy;\n"
        "architecture rtl of toy is\n  signal r : std_logic;\nbegin\n  r <= a;\n  q <= r;\nend architecture rtl;\n",
        encoding="utf-8",
    )
    bench = tmp_path / "tb_cap.vhd"
    bench.write_text(
        "entity tb_cap is end;\narchitecture sim of tb_cap is\nbegin\n"
        "  u_dut : entity work.toy port map (a => '0', q => open);\n  -- tbf_fault_load\nend;\n",
        encoding="utf-8",
    )
    specs: list[str] = []

    def runner(cmd, env, timeout):
        del timeout
        workdir = Path(cmd[cmd.index("--workdir") + 1])
        _summary(workdir, "BASE")
        spec = env.get("TBF_FAULT_SPEC")
        if spec:
            specs.append(spec)
            return 1, "TBF RESULT FAIL\nTBF_FAULT_BIND kind=1"
        return 0, "TBF RESULT PASS"

    report = run_campaign(
        ["tb_cap"], ["fork"], dut, tmp_path / "w", ops=["stuck"],
        src=[str(bench), str(dut)], signals=True, jobs=1, runner=runner, cap_sims={"fork"},
    )
    names = {entry["signal"] for entry in report["signals"]["tb_cap"]["fork"]}
    assert names == {"q", "r"}
    assert not any('"u_dut:a"' in spec for spec in specs)


def test_unknown_op_is_rejected():
    import pytest

    with pytest.raises(ValueError, match="unknown mutation operator"):
        enumerate_mutants("architecture a of e is begin end architecture;", ["nope"])


def test_andor_flip_in_a_chain_is_parenthesised():
    """Regression: a lone flip in ``a and b and c`` mixed and/or (illegal; GHDL rejects, NVC 1.23 accepts)."""
    text = (
        "entity e is port (q : out bit); end entity;\narchitecture a of e is\n  signal x, y, z : bit;\nbegin\n"
        "  p : process (x) begin\n    if x = '1' and y = '0' and z = '1' then q <= '1'; end if;\n"
        "    q <= x or y;\n  end process;\nend architecture;\n"
    )
    muts = enumerate_mutants(text, ["andor"])
    outs = [apply_mutant(text, m) for m in muts]
    assert "if (x = '1' or y = '0') and z = '1' then" in outs[0]
    assert "if x = '1' and (y = '0' or z = '1') then" in outs[1]
    assert "q <= x and y;" in outs[2]
    for out in outs:
        line = [ln for ln in out.splitlines() if ln.strip().startswith("if ")][0]
        bare = line.replace("(x = '1' or y = '0')", "P").replace("(y = '0' or z = '1')", "P")
        assert not (" and " in bare and " or " in bare), line
