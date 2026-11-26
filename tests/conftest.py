"""Shared fixtures: the fixture taxonomies on each backend (memory, SQLite file, server)."""

from __future__ import annotations

import tarfile
from pathlib import Path

import pytest
from starlette.testclient import TestClient

import omnitax
from omnitax import Taxonomy, api
from omnitax.client import Client
from omnitax.remote import RemoteStore
from omnitax.server import create_app

DATA = Path(__file__).parent / "data"


def load_gtdb() -> Taxonomy:
    return omnitax.load("gtdb", "232", files=[DATA / "gtdb" / n for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv")])


def gtdb_links() -> list[tuple[str, str]]:
    return list(omnitax.loaders.gtdb_links("232", files=[DATA / "gtdb" / f"{k}_metadata_r232.tsv" for k in ("bac120", "ar53")]))


@pytest.fixture(scope="session")
def ncbi_file(tmp_path_factory) -> Path:
    """A file with the fixture NCBI (with and without links to GTDB), GTDB and a custom tree."""
    path = tmp_path_factory.mktemp("db") / "taxonomies.sqlite"
    ncbi = omnitax.load("ncbi", "current", files=[DATA / "ncbi"])
    ncbi.save(path)
    Taxonomy(ncbi.with_genomes(gtdb_links()).store, "ncbi", "linked").save(path)
    load_gtdb().save(path)
    omnitax.load("custom", "t", files=[DATA / "custom.tsv"]).save(path)
    return path


def client_for_app(app) -> Client:
    """A client that talks to ``app`` in process."""
    client = Client(base_url="http://testserver")
    client._client = TestClient(app)  # a TestClient is an httpx.Client
    return client


@pytest.fixture(scope="module", params=["memory", "sqlite", "remote"])
def backend(request, ncbi_file):
    """``backend("ncbi:linked")``: that taxonomy of the fixture file on this backend."""
    app = create_app(ncbi_file) if request.param == "remote" else None
    opened: list[Taxonomy] = []

    def get(label: str) -> Taxonomy:
        if request.param == "sqlite":
            tax = omnitax.open(ncbi_file, label)
        elif request.param == "remote":
            tax = api._wrap(RemoteStore(client_for_app(app), label))
        else:  # the same data, parsed into memory
            kind, _, version = label.partition(":")
            tax = Taxonomy.from_rows(omnitax.open(ncbi_file, label).store.rows(), kind, version or None)
        opened.append(tax)
        return tax

    yield get
    for tax in opened:
        tax.close()


@pytest.fixture(scope="session")
def tarball(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("dump") / "new_taxdump.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        for f in (DATA / "ncbi").iterdir():
            tar.add(f, arcname=f.name)
    return path
