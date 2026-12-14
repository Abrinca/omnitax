"""The endpoints, the standalone app, and RemoteStore against them."""

from __future__ import annotations

import json

import pytest
from conftest import client_for_app
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient

import omnitax
from omnitax import Taxonomy, server
from omnitax.remote import RemoteStore
from omnitax.server import Catalog, create_app, taxonomy_routes
from omnitax.store import API_VERSION


@pytest.fixture(scope="module")
def client(ncbi_file):
    with TestClient(create_app(ncbi_file)) as client:
        yield client


class TestEndpoints:
    def test_root_health_and_taxonomies(self, client) -> None:
        assert client.get("/").json()["service"] == "omnitax" and client.get("/health").json()["status"] == "ok"
        assert client.get("/").json()["api_version"] == API_VERSION
        answer = client.get("/taxonomies").json()
        assert answer["max_batch"] == 1000 and answer["api_version"] == API_VERSION
        assert {"ncbi:current", "gtdb:232"} <= {e["label"] for e in answer["taxonomies"]}

    @staticmethod
    def _post(client, path, body, taxonomy="ncbi:current"):
        return client.post(f"/{taxonomy}/{path}", json=body).json()

    def test_nodes_follow_aliases(self, client) -> None:
        nodes = self._post(client, "nodes", {"ids": ["562", "12", "nope"]})["nodes"]
        assert nodes["562"][:4] == ["562", "561", "species", "Escherichia coli"] and nodes["562"][4]["genetic_code"] == 11
        assert nodes["12"][0] == "562" and "nope" not in nodes  # merged: the current node, under the id asked

    def test_ancestors_share_nodes_and_may_leave_attrs_out(self, client) -> None:
        lineage = self._post(client, "ancestors", {"ids": ["562", "564"]})
        assert lineage["lineages"]["562"] == ["1", "2", "561", "562"] and set(lineage["nodes"]) == {"1", "2", "561", "562", "564"}
        assert lineage["nodes"]["562"][4]["genetic_code"] == 11
        bare = self._post(client, "ancestors", {"ids": ["562"], "attrs": False})
        assert bare["lineages"] == {"562": ["1", "2", "561", "562"]} and all(r[4] is None for r in bare["nodes"].values())

    def test_search(self, client) -> None:
        hits = self._post(client, "search", {"text": "escherichia colli", "match": "fuzzy", "limit": 2})["hits"]
        assert hits[0][0] == "562" and len(hits) <= 2
        assert self._post(client, "search", {"text": "escherichia", "rank": "genus"})["hits"][0][0] == "561"

    def test_subtree_streams_in_pre_order_and_search_takes_within(self, client) -> None:
        lines = [json.loads(line) for line in client.get("/ncbi:current/subtree", params={"id": "561"}).text.splitlines()]
        assert [(w[0], w[5]) for w in lines] == [("561", False), ("562", False), ("83333", True), ("564", True), ("999", True)] and lines[1][:4] == ["562", "561", "species", "Escherichia coli"]
        assert client.get("/ncbi:current/subtree", params={"id": "nope"}).text == "" and client.get("/ncbi:current/subtree").status_code == 400
        assert client.get("/ncbi:linked/links_under").status_code == 400  # an id is needed
        hits = self._post(client, "search", {"text": "e", "within": "12", "limit": 50})["hits"]  # 12: merged into 562, the answer is its subtree
        assert sorted(h[0] for h in hits) == ["562", "83333"] and self._post(client, "search", {"text": "e", "within": "nope"}) == {"error": "no node 'nope' to search within"}
        multi = self._post(client, "search", {"text": "h", "within": ["2157", 9605], "limit": 50})["hits"]  # string + integer ids across two subtrees
        assert {h[0] for h in multi} == {"2242", "9605", "9606"}
        assert self._post(client, "search", {"text": "e", "within": []}) == self._post(client, "search", {"text": "e"})
        by_name = self._post(client, "by_name", {"texts": ["Morus", "Homo sapiens"], "within": ["9", 3]}, taxonomy="names:t")
        assert {k: [w[0] for w in v] for k, v in by_name["hits"].items()} == {"Morus": ["9"]} and by_name["within"] == ["9", "3"]

    def test_taxonomies_tell_where_they_came_from(self, client) -> None:
        entry = next(e for e in client.get("/taxonomies").json()["taxonomies"] if e["label"] == "ncbi:current")
        assert entry["provenance"]["omnitax"] == omnitax.__version__ and entry["provenance"]["files"][0]["sha256"]

    def test_meta_and_ranks(self, client) -> None:
        meta = client.get("/ncbi:current/meta").json()
        assert meta["divisions"]["5"]["code"] == "PRI" and meta["genetic_codes"]["1"]["name"] == "Standard"
        assert client.get("/gtdb:232/meta").json() == {}
        lines = client.get("/ncbi:current/rank/genus").text.splitlines()
        assert sorted(json.loads(line)[0] for line in lines) == ["2242", "561", "9605"]
        assert client.get("/ncbi:current/rank/no%20rank").text.count("\n") == 3  # a rank with a space
        assert client.get("/ncbi:current/rank/nope").text == ""
        rows = client.get("/ncbi:linked/rows/links").text.splitlines()
        assert ["GCF_000005845.2", "83333", "Escherichia coli str. K-12 substr. MG1655", "gtdb:232", "genome", None] in [json.loads(r) for r in rows]

    def test_a_bare_kind_is_its_newest_taxonomy(self, client) -> None:
        assert client.post("/gtdb/nodes", json={"ids": ["g__Escherichia"]}).json()["nodes"]["g__Escherichia"][3] == "Escherichia"
        assert client.post("/nope/nodes", json={"ids": ["1"]}).status_code == 404
        assert client.post("/ncbi/nodes", json={"ids": ["1"]}).status_code == 200  # the newest of two

    @pytest.mark.parametrize(
        ("path", "body", "status"),
        [
            ("nodes", {}, 400),
            ("nodes", {"ids": []}, 400),
            ("nodes", {"ids": [["x"]]}, 400),
            ("nodes", {"ids": [str(i) for i in range(1001)]}, 400),
            ("search", {"text": "x" * 201}, 400),
            ("search", {"text": 5}, 400),
            ("search", {"text": "a", "limit": 0}, 400),
            ("search", {"text": "a", "limit": 101}, 400),
            ("search", {"text": "a", "limit": "10"}, 400),
            ("search", {"text": "a", "rank": "no such rank"}, 400),
            ("search", {"text": "a", "classes": ["no such class"]}, 400),
            ("search", {"text": "a", "within": "no such node"}, 400),
            ("search", {"text": "a", "within": ["561", "no such node"]}, 400),
            ("search", {"text": "a", "within": True}, 400),
            ("search", {"text": "a", "within": [True]}, 400),
            ("search", {"text": "a", "within": [str(i) for i in range(1001)]}, 400),
            ("by_name", {"texts": ["a"], "within": "no such node"}, 400),
            ("by_name", {"texts": ["a"], "within": ["561", "no such node"]}, 400),
            ("by_name", {"texts": ["a"], "within": True}, 400),
            ("search", {"text": "a", "classes": "synonym"}, 400),
            ("search", {"text": "a", "match": 5}, 400),
            ("search", {"text": "a", "match": "regex"}, 400),
            ("links", {"kind": "genome", "bases": "x"}, 400),
            ("links", {"bases": ["x"]}, 400),
            ("ancestors", {"ids": ["1"], "attrs": "no"}, 400),
        ],
    )
    def test_bad_requests(self, client, path, body, status) -> None:
        response = client.post(f"/ncbi:current/{path}", json=body)
        assert response.status_code == status and "error" in response.json()

    def test_body_must_be_json_and_small(self, client) -> None:
        assert client.post("/ncbi/nodes", content=b"{nope").status_code == 400
        assert client.post("/ncbi/nodes", content=b"[1]").status_code == 400
        assert client.post("/ncbi/nodes", content=b" " * (1 << 21)).status_code == 413

    def test_a_hundred_hits_are_the_most_and_an_empty_list_of_classes_is_none(self, client) -> None:
        assert 1 < len(client.post("/ncbi:current/search", json={"text": "e", "limit": 100}).json()["hits"]) <= 100
        asked = {"text": "e", "classes": []}
        assert client.post("/ncbi:current/search", json=asked).json() == client.post("/ncbi:current/search", json={"text": "e"}).json()

    def test_a_long_id_is_an_id_that_is_not_there(self, client) -> None:
        assert client.post("/ncbi:current/nodes", json={"ids": ["x" * 500]}).json() == {"nodes": {}}

    def test_unknown_path_and_wrong_method_are_json_errors(self, client) -> None:
        assert client.get("/nope").status_code == 404 and "error" in client.get("/nope").json()
        assert client.get("/ncbi/nodes").status_code == 405

    def test_rows_stream_as_ndjson(self, client) -> None:
        lines = client.get("/ncbi:current/rows/nodes").text.splitlines()
        assert len(lines) == 13 and any(line.startswith('["562","561","species","Escherichia coli",') for line in lines)
        assert client.get("/ncbi:current/rows/aliases").text.splitlines() == ['["12","562"]', '["777",null]']
        assert client.get("/ncbi:current/rows/nope").status_code == 404

    def test_export_can_be_refused(self, ncbi_file) -> None:
        with TestClient(create_app(Catalog(ncbi_file, export=False))) as client:
            assert client.get("/ncbi:current/rows/nodes").status_code == 403
            assert client.get("/ncbi:current/rank/genus").status_code == 403
            assert client.get("/ncbi:current/meta").status_code == 200
            assert client.post("/ncbi:current/nodes", json={"ids": ["1"]}).status_code == 200


def test_routes_mount_into_another_starlette_app(ncbi_file) -> None:
    """A host app mounts the routes of a catalog under any prefix; they share no state with it."""
    app = Starlette(routes=[Mount("/taxonomy", routes=taxonomy_routes(Catalog(ncbi_file)))])
    with TestClient(app) as client:
        assert len(client.get("/taxonomy/taxonomies").json()["taxonomies"]) == 22
        assert client.post("/taxonomy/ncbi:current/nodes", json={"ids": ["562"]}).json()["nodes"]["562"][3] == "Escherichia coli"
        assert client.post("/taxonomy/ncbi:current/nodes", json={}).status_code == 400
        assert not hasattr(app.state, "catalog")


def test_a_missing_or_foreign_file_fails_at_startup(tmp_path) -> None:
    with pytest.raises(FileNotFoundError, match="not found"):
        create_app(tmp_path / "missing.sqlite")
    junk = tmp_path / "junk"
    junk.write_bytes(b"x" * 100)
    with pytest.raises(ValueError, match="not an omnitax file"):
        create_app(junk)


def test_a_server_of_another_api_version_is_refused(ncbi_file, monkeypatch) -> None:
    monkeypatch.setattr(server, "API_VERSION", API_VERSION + 1)
    with pytest.raises(ValueError, match="API version"):
        RemoteStore(client_for_app(create_app(ncbi_file)), "ncbi:current")


def test_a_file_that_changes_is_followed(tmp_path) -> None:
    path = tmp_path / "t.sqlite"
    tax = omnitax.load("custom", "t", files=["tests/data/custom.tsv"])
    tax.save(path)
    with TestClient(create_app(path)) as client:
        assert client.post("/custom:t/nodes", json={"ids": ["new"]}).json()["nodes"] == {}
        tax.apply(nodes=[{"id": "new", "parent": "A"}]).save(path)  # replaced while the server runs: a new taxonomy row
        assert "new" in client.post("/custom:t/nodes", json={"ids": ["new"]}).json()["nodes"]


class TestRemoteStore:
    def test_big_batches_are_split_to_the_servers_limit(self, ncbi_file, monkeypatch) -> None:
        monkeypatch.setattr(server, "MAX_BATCH", 2)
        app = create_app(ncbi_file)
        client = client_for_app(app)
        posts: list[int] = []
        send = client._client.send

        def counting(request, **kw):
            if request.method == "POST":
                posts.append(len(request.content))
            return send(request, **kw)

        client._client.send = counting
        tax = Taxonomy(RemoteStore(client, "ncbi:current"))
        found = tax.many(["562", "561", "2", "1", "9606", "nope"])
        assert [t.id if t else None for t in found] == ["562", "561", "2", "1", "9606", None]
        assert len(posts) == 3  # six ids, two per request
        assert tax.lca(["562", "564", "999"]).id == "561"
        assert len(posts) == 3 + 3  # the lineages of three ids in two requests, then the node found
        tax.close()

    def test_search_and_lookup_with_within_send_one_request(self, ncbi_file) -> None:
        client = client_for_app(create_app(ncbi_file))
        paths: list[str] = []
        send = client._client.send

        def spy(request, **kw):
            paths.append(request.url.path)
            return send(request, **kw)

        client._client.send = spy
        with Taxonomy(RemoteStore(client, "ncbi:current")) as tax:
            paths.clear()
            assert [t.id for t in tax.search("escherichia", within="2")] == ["561", "562", "999", "564", "83333"]
            assert paths == ["/ncbi:current/search"]
            paths.clear()
            assert [t.id for t in tax.lookup(["Escherichia coli"], within=["2", "2157"])["Escherichia coli"]] == ["562"]
            assert paths == ["/ncbi:current/by_name"]
            paths.clear()
            with pytest.raises(KeyError) as err:
                tax.search("escherichia", within=["2", "nope"])
            assert err.value.args == ("nope",) and paths == ["/ncbi:current/search"]
            paths.clear()
            with pytest.raises(KeyError) as err:
                tax.search("   ", within="nope")
            assert err.value.args == ("nope",) and paths == ["/ncbi:current/search"]
            paths.clear()
            with pytest.raises(KeyError) as err:
                tax.lookup([], within="nope")
            assert err.value.args == ("nope",) and paths == ["/ncbi:current/nodes"]

    def test_consensus_asks_for_no_attrs_but_lineages_keep_them(self, ncbi_file) -> None:
        client = client_for_app(create_app(ncbi_file))
        bodies: list[dict] = []
        send = client._client.send

        def spy(request, **kw):
            if request.url.path.endswith("/ancestors"):
                bodies.append(json.loads(request.content))
            return send(request, **kw)

        client._client.send = spy
        tax = Taxonomy(RemoteStore(client, "ncbi:current"))
        tax.consensus(["562", "564"], min_informative=False)
        assert bodies[-1]["attrs"] is False
        assert tax["562"].lineage()[-1].attrs["genetic_code"] == 11 and bodies[-1]["attrs"] is True
        assert tax.consensus(["999"], formal=True).id == "561"  # the lift reads attrs

    def test_links_under_streams_without_a_cap_and_translate_works_remotely(self, ncbi_file) -> None:
        linked = Taxonomy(RemoteStore(client_for_app(create_app(ncbi_file)), "ncbi:linked"))
        local = omnitax.open(ncbi_file, "ncbi:linked")
        assert sorted(linked.store.links_under("1")) == sorted(local.store.links_under("1")) and len(list(local.store.links_under("1"))) > 1
        remote, here = linked.translate("1", linked, details=True), local.translate("1", local, details=True)
        assert (remote.taxon.id, remote.support, remote.total, [(t.id, w) for t, w in remote.votes]) == (here.taxon.id, here.support, here.total, [(t.id, w) for t, w in here.votes])

    def test_a_server_error_is_a_client_error(self, ncbi_file) -> None:
        from omnitax.client import ClientError

        store = RemoteStore(client_for_app(create_app(ncbi_file)), "ncbi:current")
        with pytest.raises(ClientError, match="404") as gone:
            store.client.post("ncbi:current/nope", {})
        assert isinstance(gone.value, KeyError) and str(gone.value).startswith("server error (404)")  # as a store at hand says it, and without a KeyError's quotes
        with pytest.raises(ClientError, match="400") as bad:
            store.client.post(f"{store._path}/nodes", {})
        assert isinstance(bad.value, ValueError) and bad.value.status_code == 400
        with pytest.raises(ValueError, match="limit is a number from 1 to 100"):
            store.search("e", None, "prefix", 101, None, None)
        with pytest.raises(KeyError, match="no taxonomy 'silva'"):
            RemoteStore(store.client, "silva")
        assert store.kind == "ncbi" and store.version == "current"


    def test_older_server_within_compatibility(self, ncbi_file) -> None:
        """Against a 0.3.0-style server (string-only ``within`` on ``/search``, ``within`` ignored on ``/by_name``):
        single-id ``search(within=...)`` works, multi-id ``search`` raises ``OlderServer``, and ``by_name(within=...)`` filters client-side."""
        from omnitax.remote import OlderServer
        from omnitax.store import Unsupported

        client = client_for_app(create_app(ncbi_file))
        send = client._client.send

        def legacy_server(request, **kw):
            if request.method == "POST" and request.url.path.endswith("/search"):
                body = json.loads(request.content)
                if isinstance(body.get("within"), list):
                    import httpx

                    return httpx.Response(400, json={"error": "'within' must be a string"}, request=request)
            if request.method == "POST" and request.url.path.endswith("/by_name"):
                body = json.loads(request.content)
                stripped = json.dumps({"texts": body["texts"]}).encode()
                request = client._client.build_request(request.method, request.url, content=stripped, headers={"content-type": "application/json"})
            return send(request, **kw)

        client._client.send = legacy_server
        store = RemoteStore(client, "names:t")
        # Single-id within (as str or 1-element list) sends a string over the wire and succeeds
        assert [h.rec.id for h in store.search("morus", None, "prefix", 10, None, "9")] == ["9"]
        assert [h.rec.id for h in store.search("morus", None, "prefix", 10, None, ["9"])] == ["9"]
        # Multi-id within on search raises OlderServer (an Unsupported)
        with pytest.raises(OlderServer, match="takes only one 'within' id") as err:
            store.search("morus", None, "prefix", 10, None, ["9", "10"])
        assert isinstance(err.value, Unsupported)
        # by_name with within falls back to ancestors filtering when the server omits "within" in the response
        found = store.by_name(["Morus", "Homo sapiens", "Escherichia coli K-12"], ["9", "13"])
        assert {k: [h.rec.id for h in v] for k, v in found.items()} == {"Morus": ["9"], "Escherichia coli K-12": ["14"]}
        with pytest.raises(ValueError, match="no node 'nope' to search within"):
            store.by_name(["Morus"], ["9", "nope"])
        store.close()

    def test_within_over_max_batch_splits_and_matches_sqlite(self, ncbi_file, monkeypatch) -> None:
        from omnitax.sqlite import SqliteStore

        monkeypatch.setattr(server, "MAX_BATCH", 2)
        remote = RemoteStore(client_for_app(create_app(ncbi_file)), "names:t")
        local = SqliteStore(ncbi_file, "names:t")
        within = ["2", "7", "10", "13"]  # 4 > max_batch (2)
        for match, q in (("exact", "morus"), ("prefix", "c"), ("substring", "cherichia"), ("fuzzy", "escherchia")):
            assert remote.search(q, None, match, 10, None, within) == local.search(q, None, match, 10, None, within), (match, q)
        assert remote.by_name(["Morus", "Homo sapiens", "baker's yeast"], within) == local.by_name(["Morus", "Homo sapiens", "baker's yeast"], within)
        with pytest.raises(ValueError, match="no node 'nope' to search within"):
            remote.search("c", None, "prefix", 10, None, ["2", "7", "10", "nope"])
        with pytest.raises(ValueError, match="no node 'nope' to search within"):
            remote.by_name(["Morus"], ["2", "7", "10", "nope"])
        remote.close()
        local.close()


class TestTheFile:
    """What the server does when its file is gone, replaced or not what it was."""

    @pytest.fixture
    def served(self, tmp_path):
        path = tmp_path / "t.sqlite"
        omnitax.load("custom", "t", files=["tests/data/custom.tsv"]).save(path)
        return path

    def test_a_half_read_stream_does_not_delay_a_build_and_finishes_with_the_old_file(self, served) -> None:
        with TestClient(create_app(served)) as client, client.stream("GET", "/custom:t/rows/nodes") as stream:
            lines = stream.iter_lines()
            next(lines)  # one line read, the response is open
            omnitax.load("custom", "u", files=["tests/data/custom.tsv"]).save(served)  # the build does not wait for it: a file is replaced, never locked
            assert {e["label"] for e in client.get("/taxonomies").json()["taxonomies"]} == {"custom:t", "custom:u"}  # new requests read the new file
            assert len(list(lines)) > 0  # and the stream ends on the file it began on
        assert sorted(p.name for p in served.parent.iterdir()) == ["t.sqlite"]

    def test_a_file_that_is_gone_or_foreign_is_a_503_and_a_file_that_comes_back_is_served(self, served) -> None:
        with TestClient(create_app(served)) as client:
            aside = served.with_name("aside")
            served.rename(aside)
            for request in (lambda: client.post("/custom:t/nodes", json={"ids": ["A"]}), lambda: client.get("/taxonomies"), lambda: client.get("/custom:t/rows/nodes"), lambda: client.get("/custom:t/meta")):
                response = request()
                assert response.status_code == 503 and "not found" in response.json()["error"]
            assert client.get("/health").status_code == 200
            served.write_bytes(b"not a database" * 100)
            response = client.post("/custom:t/nodes", json={"ids": ["A"]})
            assert response.status_code == 503 and "not an omnitax file" in response.json()["error"]
            aside.rename(served)
            assert client.post("/custom:t/nodes", json={"ids": ["A"]}).status_code == 200

    def test_a_file_renamed_over_is_followed_and_a_taxonomy_that_is_gone_is_a_404(self, served, tmp_path) -> None:
        with TestClient(create_app(served)) as client:
            assert "A" in client.post("/custom:t/nodes", json={"ids": ["A"]}).json()["nodes"]
            other = tmp_path / "other.sqlite"
            omnitax.load("custom", "t", files=["tests/data/custom.tsv"]).apply(nodes=[{"id": "fresh", "parent": "A"}]).save(other)  # the same label, other content
            other.replace(served)
            assert "fresh" in client.post("/custom:t/nodes", json={"ids": ["fresh"]}).json()["nodes"]
            assert client.get("/custom:t/subtree?id=A").text.count('["fresh"') == 1
            omnitax.load("custom", "v", files=["tests/data/custom.tsv"]).save(other)
            other.replace(served)  # a file that has no custom:t
            assert client.post("/custom:t/nodes", json={"ids": ["A"]}).status_code == 404
            assert client.post("/custom:v/nodes", json={"ids": ["A"]}).status_code == 200

    def test_the_catalog_forgets_the_stores_of_taxonomies_that_are_gone(self, served, tmp_path) -> None:
        catalog = Catalog(served)
        catalog.store("custom:t")
        assert list(catalog._stores) == ["custom:t"]
        other = tmp_path / "other.sqlite"
        omnitax.load("custom", "v", files=["tests/data/custom.tsv"]).save(other)
        other.replace(served)
        catalog.store("custom:v")
        assert list(catalog._stores) == ["custom:v"]


def test_what_the_stores_raise_is_a_status() -> None:
    import sqlite3

    from omnitax.server import _refusal
    from omnitax.sqlite import FileChanged, LayoutError, TaxonomyGone

    assert _refusal(TaxonomyGone("no taxonomy")).status == 404 and _refusal(ValueError("bad")).status == 400
    assert all(_refusal(error).status == 503 for error in (FileChanged("x"), FileNotFoundError("x"), LayoutError("x", None)))
    unreadable = _refusal(sqlite3.OperationalError("/x/t.sqlite: unable to open database file"))
    assert unreadable.status == 503 and "unable to open database file" in str(unreadable)  # what SQLite said, as it said it
    assert _refusal(KeyError("bug")) is None


def test_a_taxonomy_that_goes_between_the_listing_and_the_store_is_a_404(tmp_path, monkeypatch) -> None:
    path = tmp_path / "t.sqlite"
    omnitax.load("custom", "t", files=["tests/data/custom.tsv"]).save(path)

    def gone(*args, **kwargs):
        raise KeyError("no taxonomy 'custom:t' in the file")  # as a store of a file that lost it in the meantime says

    monkeypatch.setattr(server, "SqliteStore", gone)
    with TestClient(create_app(path)) as client:
        response = client.post("/custom:t/nodes", json={"ids": ["A"]})
        assert response.status_code == 404 and "no taxonomy" in response.json()["error"]
