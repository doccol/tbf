"""Tests for tbf_json_pkg (flat JSON reader) and tbf_dsp_pkg (DSP & NN helpers)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf

_JSON_TB = """\
library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_json_pkg.all;

entity tb_tbf_json_test is
end entity tb_tbf_json_test;

architecture sim of tb_tbf_json_test is
begin
  p_Main : process
  begin
    tbf_init("tb_tbf_json_test");
    declare_check : loop
      check_true(tbf_json_has_key(tbf_json_read_file("{json_path}"), "seed"), "has_seed");
      check_true(not tbf_json_has_key(tbf_json_read_file("{json_path}"), "missing"), "no_missing");
      check_eq(tbf_json_get_int(tbf_json_read_file("{json_path}"), "seed"), 42, "seed_val");
      check_eq(tbf_json_get_int(tbf_json_read_file("{json_path}"), "offset"), -7, "offset_val");
      check_eq(tbf_json_get_bool(tbf_json_read_file("{json_path}"), "enable"), true, "enable_val");
      check_eq(tbf_json_get_str(tbf_json_read_file("{json_path}"), "mode"), "fast", "mode_val");
      exit;
    end loop;
    tbf_finish;
    wait;
  end process p_Main;
end architecture sim;
"""

_DSP_TB = """\
library ieee;
use ieee.math_real.all;

library tbf;
use tbf.tbf_pkg.all;
use tbf.tbf_dsp_pkg.all;

entity tb_tbf_dsp_test is
end entity tb_tbf_dsp_test;

architecture sim of tb_tbf_dsp_test is
begin
  p_Main : process
    constant c_A : t_tbf_real_mat(0 to 1, 0 to 1) := ((1.0, 2.0), (3.0, 4.0));
    constant c_B : t_tbf_real_mat(0 to 1, 0 to 1) := ((5.0, 6.0), (7.0, 8.0));
    variable v_C : t_tbf_real_mat(0 to 1, 0 to 1);
    variable v_Iir : real_vector(0 to 3);
    variable v_D : real_vector(0 to 1);
    variable v_Tone : real_vector(0 to 7);
    variable v_Mag : real;
  begin
    tbf_init("tb_tbf_dsp_test");

    v_C := tbf_matmul(c_A, c_B);
    check_near(v_C(0, 0), 19.0, 1.0e-6, "matmul_00");
    check_near(v_C(1, 1), 50.0, 1.0e-6, "matmul_11");

    -- Impulse response of y[n] = x[n] + 0.5 * y[n-1] (a1 = -0.5)
    v_Iir := tbf_iir_biquad((1.0, 0.0, 0.0, 0.0), 1.0, 0.0, 0.0, -0.5, 0.0);
    check_near(v_Iir(0), 1.0, 1.0e-6, "iir_0");
    check_near(v_Iir(1), 0.5, 1.0e-6, "iir_1");
    check_near(v_Iir(2), 0.25, 1.0e-6, "iir_2");

    -- Dense layer with ReLU: [1*1 + 2*(-2) + 0 = -3 -> 0], [3*1 + 4*(-2) + 10 = 5]
    v_D := tbf_dense_layer(c_A, (1.0, -2.0), (0.0, 10.0), use_relu => true);
    check_near(v_D(0), 0.0, 1.0e-6, "dense_relu_0");
    check_near(v_D(1), 5.0, 1.0e-6, "dense_relu_1");

    -- Pure cosine at bin k=1 of N=8 -> |X[1]| = 4.0
    for n in 0 to 7 loop
      v_Tone(n) := cos(MATH_2_PI * real(n) / 8.0);
    end loop;
    v_Mag := tbf_dft_mag(v_Tone, 1);
    check_near(v_Mag, 4.0, 1.0e-5, "dft_mag_k1");

    tbf_finish;
    wait;
  end process p_Main;
end architecture sim;
"""


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_tbf_json_reader(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    jf = tmp_path / "cfg.json"
    jf.write_text('{"seed": 42, "offset": -7, "enable": true, "mode": "fast"}\n', encoding="utf-8")
    tb = tmp_path / "tb_tbf_json_test.vhd"
    tb.write_text(_JSON_TB.format(json_path=str(jf)), encoding="utf-8")
    work = tmp_path / "work"
    proc = run_tbf(
        ["run", "tb_tbf_json_test", "--sim", sim, "--workdir", str(work), "--src", str(tb)]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    data = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] == 6


@pytest.mark.parametrize("sim", ["nvc", "ghdl"])
def test_tbf_dsp_helpers(sim: str, tmp_path: Path) -> None:
    if not have(sim):
        pytest.skip(f"{sim} not available")
    tb = tmp_path / "tb_tbf_dsp_test.vhd"
    tb.write_text(_DSP_TB, encoding="utf-8")
    work = tmp_path / "work"
    proc = run_tbf(
        ["run", "tb_tbf_dsp_test", "--sim", sim, "--workdir", str(work), "--src", str(tb)]
    )
    blob = proc.stdout + proc.stderr
    assert proc.returncode == 0, blob
    data = json.loads((work / "tbf_summary.json").read_text(encoding="utf-8"))
    assert data["totals"]["failures"] == 0
    assert data["totals"]["checks"] == 8
