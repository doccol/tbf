"""Source check: allocated access objects are not returned via .all."""

from __future__ import annotations

from tbf_cosim.sims import repo_root, tbf_lib_dir
import re
from pathlib import Path

REPO = repo_root()
SOURCES = (
    tbf_lib_dir() / "src/tbf_pkg.vhd",
    tbf_lib_dir() / "src/tbf_py_pkg.vhd",
    tbf_lib_dir() / "src/tbf_binio_pkg.vhd",
)
LEAK = re.compile(r"return\s+\w+\.all\s*;")


def _code_lines(text: str):
    for lineno, raw in enumerate(text.splitlines(), start=1):
        code = raw.split("--", 1)[0]
        if code.strip():
            yield lineno, code


def test_no_return_access_all():
    hits = []
    for path in SOURCES:
        text = path.read_text(encoding="utf-8")
        for lineno, code in _code_lines(text):
            if LEAK.search(code):
                hits.append(f"{path}:{lineno}:{code.strip()}")
    assert hits == []
