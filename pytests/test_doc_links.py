"""Relative markdown links in the tbf docs resolve, and every tbf doc is indexed."""

from __future__ import annotations

from tbf_cosim.sims import repo_root, tbf_lib_dir
import re
from pathlib import Path

REPO = repo_root()
SCAN = [
    tbf_lib_dir() / "README.md",
    REPO / "README.md",
    REPO / "docs" / "SIM_WORKFLOW.md",
]
DOCS = tbf_lib_dir() / "docs"
LINK_RE = re.compile(r"(?<!!)\[[^\[\]]+\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def _files() -> list[Path]:
    found = [p for p in SCAN if p.is_file()]
    found.extend(sorted(DOCS.rglob("*.md")))
    return found


def _slug(title: str) -> str:
    out: list[str] = []
    for ch in title.strip().lower():
        if ch.isspace():
            out.append("-")
        elif ch == "-" or ch.isalnum():
            out.append(ch)
    return "".join(out)


def _heading_slugs(text: str) -> set[str]:
    slugs: list[str] = []
    counts: dict[str, int] = {}
    fence = False
    for line in text.splitlines():
        if line.startswith("```"):
            fence = not fence
            continue
        if fence or not line.startswith("#"):
            continue
        marks = 0
        while marks < len(line) and line[marks] == "#":
            marks += 1
        if marks == 0 or marks > 6 or marks == len(line) or line[marks] != " ":
            continue
        title = line[marks:].strip().rstrip("#").strip()
        base = _slug(title)
        n = counts.get(base, 0)
        counts[base] = n + 1
        slugs.append(base if n == 0 else f"{base}-{n}")
    return set(slugs)


def _links(text: str) -> list[str]:
    targets: list[str] = []
    fence = False
    for line in text.splitlines():
        if line.startswith("```"):
            fence = not fence
            continue
        if fence:
            continue
        targets.extend(LINK_RE.findall(line))
    return targets


def test_relative_doc_links_resolve() -> None:
    problems: list[str] = []
    for path in _files():
        text = path.read_text(encoding="utf-8")
        for raw in _links(text):
            if raw.startswith(("http://", "https://", "mailto:", "#")):
                continue
            target, _, anchor = raw.partition("#")
            if target == "":
                continue
            dest = (path.parent / target).resolve()
            if not dest.exists():
                problems.append(f"{path.relative_to(REPO)}: missing {raw}")
                continue
            if anchor and dest.is_file() and dest.suffix == ".md":
                slugs = _heading_slugs(dest.read_text(encoding="utf-8"))
                if anchor not in slugs:
                    problems.append(
                        f"{path.relative_to(REPO)}: no heading #{anchor} in {raw}"
                    )
    assert problems == [], "\n".join(problems)


def _linked_docs(text: str, base: Path) -> set[str]:
    found: set[str] = set()
    for raw in _links(text):
        target = raw.split("#", 1)[0]
        if not target.endswith(".md"):
            continue
        dest = (base / target).resolve()
        try:
            found.add(dest.relative_to(DOCS.resolve()).as_posix())
        except ValueError:
            continue
    return found


def test_every_tbf_doc_is_linked_from_readme() -> None:
    # Every doc must be reachable from the repo README via docs/README.md.
    # The scan is recursive, so a nested README is a separate document.
    root = tbf_lib_dir() / "README.md"
    readme = root.read_text(encoding="utf-8")
    index_path = DOCS / "README.md"
    assert index_path.is_file(), "docs/README.md must exist so GitHub shows it for docs/"
    assert "docs/README.md" in readme, "README.md must link docs/README.md"
    linked = _linked_docs(readme, root.parent)
    linked |= _linked_docs(index_path.read_text(encoding="utf-8"), index_path.parent)
    linked.add("README.md")
    missing = sorted(
        p.relative_to(DOCS).as_posix()
        for p in DOCS.rglob("*.md")
        if p.relative_to(DOCS).as_posix() not in linked
    )
    assert missing == [], "README.md/docs/README.md do not link: " + ", ".join(missing)


def test_tbf_abi_md_matches_landed_fork():
    """TBF_ABI.md must describe 67023c9dc caps and Windows named events, not the F1 stubs."""
    text = (DOCS / "reference" / "TBF_ABI.md").read_text(encoding="utf-8")
    lower = text.lower()
    assert "0x1ef" in lower
    assert "0x1e7" in lower
    assert "67023c9dc" in text
    assert "createevent" in lower or "named win32" in lower or "named event" in lower
    assert "does not use `waitonaddress`" in lower or "not `waitonaddress`" in lower or "not waitonaddress" in lower
