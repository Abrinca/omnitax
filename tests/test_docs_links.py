"""Links to files of the repository in the docs and the experiment summaries point at files that exist.

The docs build checks the links between docs pages; links to GitHub (which it cannot check) and the relative links of
``experiments/`` (which are outside the docs) are checked here.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PAGES = sorted([*ROOT.glob("docs/**/*.md"), *ROOT.glob("*.md"), *ROOT.glob("experiments/**/*.md")])
GITHUB = re.compile(r"https://github\.com/Abrinca/omnitax/(?:blob|tree)/main/([^\s)\]>\"'`#]*)")
RELATIVE = re.compile(r"\]\(((?!https?:|mailto:|#)[^)\s#]+)")


def test_there_are_pages_to_check() -> None:
    assert len(PAGES) > 20 and any(p.name == "summary.md" for p in PAGES)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: str(p.relative_to(ROOT)))
def test_github_links_point_at_files_of_the_repository(page: Path) -> None:
    missing = [path for path in GITHUB.findall(page.read_text()) if path and not (ROOT / path).exists()]
    assert not missing, f"{page.relative_to(ROOT)} links to files that are not in the repository: {missing}"


@pytest.mark.parametrize("page", [p for p in PAGES if p.relative_to(ROOT).parts[0] == "experiments"], ids=lambda p: str(p.relative_to(ROOT)))
def test_relative_links_of_the_experiments_resolve(page: Path) -> None:
    missing = [link for link in RELATIVE.findall(page.read_text()) if not (page.parent / link).exists()]
    assert not missing, f"{page.relative_to(ROOT)} has relative links to nothing: {missing}"
