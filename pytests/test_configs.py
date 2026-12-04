"""Profiles, pairwise sweeps, generic checks, and optional nvc config runs."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from tbf.configs.generics import parse_entity_generics, validate
from tbf.configs.pairwise import pairwise, pairwise_report, product
from tbf.configs.plan import configs_run, group_by_elab, plan
from tbf.configs.profiles import eval_constraint, load_profiles
from tbf.configs.yaml_subset import _parse_subset
from tbf_cosim.sims import available_sims

ENTITY = """
entity demo is
  generic (
    g_A : integer := 1;
    g_B : boolean := false;
    g_CLK_HZ : natural := 1000000;
    g_TIMEOUT_US : time := 10 us;
    g_MODE : string := "fast";
    g_SCALE : real := 1.0;
    g_EN : std_logic := '1';
    g_N : positive := 4
  );
  port (clk : in std_logic);
end entity demo;
"""

PROFILE = """
profiles:
  fast_sim: { g_CLK_HZ: 1000000, g_TIMEOUT_US: 10 }
  hw_exact: { extends: fast_sim, g_CLK_HZ: 50000000 }
  both: { extends: [fast_sim, hw_exact], g_MODE: "hw" }
  loop_a: { extends: loop_b, g_A: 1 }
  loop_b: { extends: loop_a, g_A: 2 }
sweep:
  g_A: [1, 2, 3]
  g_B: [false, true]
constraints:
  - "not (g_A == 3 and g_B == true)"
"""


def test_parse_preserves_spelling_and_types(tmp_path: Path) -> None:
    path = tmp_path / "demo.vhd"
    path.write_text(ENTITY, encoding="utf-8")
    found = parse_entity_generics(path)
    assert set(found) >= {"g_A", "g_CLK_HZ", "g_EN"}
    assert found["g_A"].type == "integer"
    assert found["g_B"].default == "false"
    again = parse_entity_generics(path, entity="DEMO")
    assert again["g_N"].type == "positive"


def test_extends_later_wins_and_cycle(tmp_path: Path) -> None:
    path = tmp_path / "p.yaml"
    path.write_text(PROFILE, encoding="utf-8")
    loaded = load_profiles(path)
    assert loaded.resolve("hw_exact") == {"g_CLK_HZ": 50000000, "g_TIMEOUT_US": 10}
    assert loaded.resolve("both")["g_CLK_HZ"] == 50000000
    assert loaded.resolve("both")["g_MODE"] == "hw"
    with pytest.raises(ValueError, match="cycle"):
        loaded.resolve("loop_a")


def test_subset_parser_matches_documented_shapes() -> None:
    loaded = _parse_subset(PROFILE)
    assert loaded["profiles"]["fast_sim"]["g_CLK_HZ"] == 1000000
    assert loaded["sweep"]["g_B"] == [False, True]


def test_constraint_evaluator_rejects_calls() -> None:
    assert eval_constraint("not (g_A == 3 and g_B == true)", {"g_A": 3, "g_B": True}) is False
    assert eval_constraint("g_A == 3 and g_B == true", {"g_A": 3, "g_B": False}) is False
    with pytest.raises(ValueError, match="rejected"):
        eval_constraint("__import__('os')", {})


def test_pairwise_covers_every_pair_and_respects_constraints() -> None:
    params = {f"g_{index}": [1, 2, 3] for index in range(8)}
    rows = pairwise(params, seed=0)
    assert 9 <= len(rows) <= 22
    assert len(rows) < 6561
    for left, right in itertools.combinations(params, 2):
        seen = {(row[left], row[right]) for row in rows}
        assert seen == set(itertools.product([1, 2, 3], repeat=2))
    constrained, dropped = pairwise_report(
        {"g_A": [1, 2, 3], "g_B": [False, True]},
        ["not (g_A == 3 and g_B == true)"],
        seed=0,
    )
    assert all(not (row["g_A"] == 3 and row["g_B"] is True) for row in constrained)
    assert {"g_A": 3, "g_B": True} in dropped
    full = product({"g_A": [1, 2], "g_B": [False, True]})
    assert len(full) == 4


def test_misspelled_generic_suggests_and_does_not_launch(tmp_path: Path, monkeypatch, capsys) -> None:
    vhd = tmp_path / "demo.vhd"
    vhd.write_text(ENTITY, encoding="utf-8")
    yaml = tmp_path / "bad.yaml"
    yaml.write_text("profiles:\n  bad: { g_CL_HZ: 1 }\n", encoding="utf-8")

    def boom(*_args, **_kwargs):
        raise AssertionError("simulator launched")

    monkeypatch.setattr("tbf.configs.plan.execute_run", boom)
    rc = configs_run("tb_demo", str(yaml), "nvc", entity=str(vhd))
    assert rc == 2
    err = capsys.readouterr().err
    assert "did you mean" in err
    assert "g_CLK_HZ" in err


def test_validate_types() -> None:
    declared = parse_entity_generics_text()
    assert validate({"g_A": "nope"}, declared)
    assert validate({"g_N": 0}, declared)
    assert validate({"g_EN": "Z"}, declared) == []


def parse_entity_generics_text():
    from tbf.configs.generics import GenericInfo
    from tbf.scaffold import parse_entity

    entity = parse_entity(ENTITY)
    return {item.name: GenericInfo(item.type, item.default) for item in entity.generics}


def test_group_by_elab_dedups() -> None:
    specs = plan("tb", ["nvc", "nvc"], [{"g_A": 1}, {"g_A": 1}, {"g_A": 2}])
    groups = group_by_elab(specs)
    assert len(groups) == 2
    assert all(len(key[1]) == 12 for key in groups)


def test_configs_run_fifo_sweep_and_expected_fail(tmp_path: Path) -> None:
    if "nvc" not in available_sims():
        pytest.skip("nvc is not available")
    sweep = tmp_path / "sweep.yaml"
    sweep.write_text(
        "sweep:\n  g_DEPTH: [4, 8]\n  g_N: [4, 8]\n",
        encoding="utf-8",
    )
    rc = configs_run("tb_tbf_fifo", str(sweep), "nvc", pairwise_mode=True, jobs=2)
    assert rc == 0
    fail = tmp_path / "fail.yaml"
    fail.write_text(
        "profiles:\n"
        "  ok: { g_DEPTH: 4, g_N: 40, g_FAULT: 0 }\n"
        "  bad: { g_DEPTH: 4, g_N: 40, g_FAULT: 1, expect_fail: true }\n",
        encoding="utf-8",
    )
    rc_fail = configs_run("tb_tbf_fifo", str(fail), "nvc", jobs=2)
    assert rc_fail == 0
