"""``connect(prefix=)`` against routes mounted under a path on a real Unix socket, and ``LayoutError``."""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.routing import Mount

import omnitax
from omnitax import LayoutError
from omnitax.client import Client, ClientError
from omnitax.dbwrite import write_taxonomy
from omnitax.schema import LAYOUT
from omnitax.server import Catalog, taxonomy_routes
from omnitax.store import Rows


@pytest.fixture(scope="module")
def mounted(ncbi_file, tmp_path_factory):
    """The routes of a file under ``/taxonomy`` of an app on a Unix socket."""
    import uvicorn

    path = tmp_path_factory.mktemp("mounted") / "app.sock"
    app = Starlette(routes=[Mount("/taxonomy", routes=taxonomy_routes(Catalog(ncbi_file)))])
    server = uvicorn.Server(uvicorn.Config(app, uds=str(path), log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    yield path
    server.should_exit = True
    thread.join(timeout=20)


def test_a_socket_client_reaches_routes_under_a_prefix(mounted, ncbi_file) -> None:
    with omnitax.open(ncbi_file, "ncbi:current") as local, omnitax.connect(socket=mounted, prefix="/taxonomy", taxonomy="ncbi:current") as tax:
        assert [t.id for t in tax["562"].lineage()] == [t.id for t in local["562"].lineage()]  # lookups
        assert tax.subset(["562"]).stats()["nodes"] == 4 and len(tax["561"].descendants()) == len(local["561"].descendants())  # streams
    with omnitax.connect(socket=mounted, prefix="taxonomy/", taxonomy="gtdb") as gtdb, omnitax.connect(socket=mounted, prefix="/taxonomy", taxonomy="ncbi:linked") as ncbi:
        assert gtdb.translate("g__Escherichia", ncbi).id == "561"  # links_under streams too


def test_without_the_prefix_the_routes_are_not_found(mounted) -> None:
    with pytest.raises(ClientError):
        omnitax.connect(socket=mounted)


@pytest.mark.parametrize(
    ("url", "prefix", "base"),
    [("http://h/api", "/taxonomy", "http://h/api/taxonomy/"), ("http://h/api/", "taxonomy/", "http://h/api/taxonomy/"), ("http://h", "", "http://h/"), ("http://h/api", "", "http://h/api/")],
)
def test_the_prefix_comes_after_the_path_of_the_url(url, prefix, base) -> None:
    assert str(Client(url, prefix=prefix)._client.base_url) == base


def test_a_prefix_is_a_path() -> None:
    assert str(Client(socket="/tmp/x.sock", prefix="/a/b")._client.base_url) == "http://omnitax.local/a/b/"
    for bad in ("http://x/y", "/a?b=1", "/a#b"):
        with pytest.raises(ValueError, match="a prefix is a path"):
            Client(socket="/tmp/x.sock", prefix=bad)


class TestLayoutError:
    @pytest.fixture
    def other(self, tmp_path) -> Path:
        path = tmp_path / "other.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE x (a)")
        return path

    @pytest.fixture
    def old(self, tmp_path) -> Path:
        path = tmp_path / "old.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE taxonomy (id)")
            db.execute("PRAGMA user_version = 3")
        return path

    def test_open_list_and_write_raise_it_with_the_facts(self, other, old) -> None:
        rows = Rows([])
        for path, layout in ((other, None), (old, 3)):
            for call in (lambda p=path: omnitax.open(p), lambda p=path: omnitax.taxonomies(p), lambda p=path: write_taxonomy(p, rows, "custom", "t")):
                with pytest.raises(LayoutError) as raised:
                    call()
                error = raised.value
                assert (error.path, error.layout, error.expected) == (path, layout, LAYOUT)
                assert str(error) == f"{path} is not an omnitax file of this version (layout {layout}, expected {LAYOUT})"
                assert isinstance(error, ValueError)
