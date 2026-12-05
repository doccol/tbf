"""Extract LLM_REFERENCE.md templates and run them on nvc."""

from __future__ import annotations

from tbf_cosim.sims import repo_root, tbf_lib_dir
import re
from pathlib import Path

import pytest

from _tbf_cli_util import have, run_tbf

ROOT = repo_root()
DOC = tbf_lib_dir() / "docs" / "reference" / "LLM_REFERENCE.md"


def _templates() -> list[tuple[str, str]]:
    text = DOC.read_text(encoding="utf-8")
    found: list[tuple[str, str]] = []
    for block in re.findall(r"```vhdl\n(.*?)```", text, flags=re.S):
        first = block.lstrip().splitlines()[0].strip()
        match = re.fullmatch(r"-- template: (\w+)", first)
        if match:
            found.append((match.group(1), block))
    return found


@pytest.mark.parametrize("top", ["tb_llm_wb", "tb_llm_rand", "tb_llm_py"])
def test_llm_template(top: str, tmp_path: Path) -> None:
    if not have("nvc"):
        pytest.skip("nvc not available")
    blocks = dict(_templates())
    assert top in blocks, sorted(blocks)
    src = tmp_path / f"{top}.vhd"
    src.write_text(blocks[top], encoding="utf-8")
    proc = run_tbf(["run", top, "--sim", "nvc", "--src", str(src), "--workdir", str(tmp_path / "w")])
    assert proc.returncode == 0, proc.stdout + proc.stderr
