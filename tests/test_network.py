"""Smoke test: each real default source loads and holds a known node.

Skipped by default; run with ``uv run pytest -m network -s``.
"""

from __future__ import annotations

import pytest

import omnitax

pytestmark = pytest.mark.network

CASES = [
    ("ncbi", "562", "Escherichia coli"),
    ("gtdb", "g__Escherichia", "Escherichia"),
    ("silva", None, "Escherichia-Shigella"),
    ("greengenes", "g__Escherichia", "Escherichia"),
    ("ott", "474506", "Escherichia coli"),
]


@pytest.mark.parametrize(("kind", "id", "name"), CASES, ids=[c[0] for c in CASES])
def test_default_source(kind: str, id: str | None, name: str, tmp_path) -> None:
    tax = omnitax.load(kind, cache_dir=tmp_path)
    taxon = tax[id] if id else tax.search(name, rank="genus")[0]
    assert taxon.name == name
    assert taxon.lineage()[0].parent is None
    assert tax.stats()["nodes"] > 1000
