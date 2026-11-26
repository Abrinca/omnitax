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

    def test_children_and_names(self, client) -> None:
        assert sorted(r[0] for r in self._post(client, "children", {"ids": ["561"]})["children"]["561"]) == ["562", "564", "999"]
        assert self._post(client, "names", {"ids": [562]})["names"]["562"][1] == ["E. coli", "common name"]

    def test_search(self, client) -> None:
        hits = self._post(client, "search", {"text": "escherichia colli", "match": "fuzzy", "limit": 2})["hits"]
        assert hits[0][0] == "562" and len(hits) <= 2
        assert self._post(client, "search", {"text": "escherichia", "rank": "genus"})["hits"][0][0] == "561"

    def test_genomes(self, client) -> None:
        linked = [json.loads(line) for line in client.get("/ncbi:linked/links_under", params={"id": "561"}).text.splitlines()]
        assert sorted(linked) == [["GCA_000000001.1", "562", "gtdb:232"], ["GCA_000000003.1", "561", "gtdb:232"], ["GCA_000000005.1", "562", "gtdb:232"], ["GCF_000000002.1", "564", "gtdb:232"], ["GCF_000005845.2", "83333", "gtdb:232"]]
        genomes = self._post(client, "links", {"kind": "genome", "bases": ["GCF_000005845", "x"]}, "ncbi:linked")["links"]
        assert genomes == {"GCF_000005845": [["GCF_000005845.2", "83333", "Escherichia coli str. K-12 substr. MG1655", "gtdb:232", "genome", None]]}  # all versions and sources, with the organism

    def test_subtree_streams_in_pre_order_and_search_takes_within(self, client) -> None:
        lines = [json.loads(line) for line in client.get("/ncbi:current/subtree", params={"id": "561"}).text.splitlines()]
        assert [(w[0], w[5]) for w in lines] == [("561", False), ("562", False), ("83333", True), ("564", True), ("999", True)] and lines[1][:4] == ["562", "561", "species", "Escherichia coli"]
        assert client.get("/ncbi:current/subtree", params={"id": "nope"}).text == "" and client.get("/ncbi:current/subtree").status_code == 400
        hits = self._post(client, "search", {"text": "e", "within": "12", "limit": 50})["hits"]  # 12: merged into 562, the answer is its subtree
        assert sorted(h[0] for h in hits) == ["562", "83333"] and self._post(client, "search", {"text": "e", "within": "nope"}) == {"error": "no node 'nope' to search within"}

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
            ("nodes", {"ids": ["x" * 201]}, 400),
            ("search", {"text": 5}, 400),
            ("search", {"text": "a", "limit": 0}, 400),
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

    def test_limit_is_capped(self, client) -> None:
        assert len(client.post("/ncbi:current/search", json={"text": "e", "limit": 10_000}).json()["hits"]) <= 100

    def test_unknown_path_and_wrong_method_are_json_errors(self, client) -> None:
        assert client.get("/nope").status_code == 404 and "error" in client.get("/nope").json()
        assert client.get("/ncbi/nodes").status_code == 405

    def test_links_under_needs_an_id(self, client) -> None:
        assert client.get("/ncbi:linked/links_under").status_code == 400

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
        tax.add("new", "A").save(path)  # replaced while the server runs: a new taxonomy row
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
        with pytest.raises(ClientError, match="404"):
            store.client.post("ncbi:current/nope", {})
        with pytest.raises(KeyError, match="no taxonomy 'silva'"):
            RemoteStore(store.client, "silva")
        assert store.kind == "ncbi" and store.version == "current"
