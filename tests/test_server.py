"""The endpoints, the standalone app, the limits, and RemoteStore against them."""

from __future__ import annotations

import json

import pytest
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient

import omnitax
from conftest import client_for_app
from omnitax import api, server
from omnitax.limits import load_token_digests, parse_rate_limit
from omnitax.remote import RemoteStore
from omnitax.server import Catalog, create_app, taxonomy_routes


@pytest.fixture(scope="module")
def client(ncbi_file):
    with TestClient(create_app(ncbi_file)) as client:
        yield client


class TestEndpoints:
    def test_root_health_and_taxonomies(self, client) -> None:
        assert client.get("/").json()["service"] == "omnitax" and client.get("/health").json()["status"] == "ok"
        answer = client.get("/taxonomies").json()
        assert answer["max_batch"] == 1000
        assert [e["label"] for e in answer["taxonomies"]] == ["custom:unit", "custom:t", "dst:t", "gtdb:mt", "gtdb:v1", "gtdb:v2", "gtdb:232", "ncbi:mt", "ncbi:current", "ncbi:linked", "plain:t", "src:t"]

    def test_calls(self, client) -> None:
        post = lambda path, body: client.post(f"/ncbi:current/{path}", json=body).json()  # noqa: E731
        nodes = post("nodes", {"ids": ["562", "12", "nope"]})["nodes"]
        assert nodes["562"][:4] == ["562", "561", "species", "Escherichia coli"] and nodes["562"][4]["genetic_code"] == 11
        assert nodes["12"][0] == "562" and "nope" not in nodes  # merged: the current node, under the id asked
        lineage = post("ancestors", {"ids": ["562", "564"]})
        assert lineage["lineages"]["562"] == ["1", "2", "561", "562"] and set(lineage["nodes"]) == {"1", "2", "561", "562", "564"}
        assert lineage["nodes"]["562"][4]["genetic_code"] == 11
        bare = post("ancestors", {"ids": ["562"], "attrs": False})
        assert bare["lineages"] == {"562": ["1", "2", "561", "562"]} and all(r[4] is None for r in bare["nodes"].values())
        assert sorted(r[0] for r in post("children", {"ids": ["561"]})["children"]["561"]) == ["562", "564", "999"]
        assert post("names", {"ids": [562]})["names"]["562"][1] == ["E. coli", "common name"]
        hits = post("search", {"text": "escherichia colli", "match": "fuzzy", "limit": 2})["hits"]
        assert hits[0][0] == "562" and len(hits) <= 2
        assert post("search", {"text": "escherichia", "rank": "genus"})["hits"][0][0] == "561"
        linked = client.post("/ncbi:linked/genomes_under", json={"id": "561"}).json()
        assert sorted(linked["genomes"]) == ["000000001", "000000002", "000000003", "000000005", "000005845"]
        assert linked["genomes"]["000005845"] == "83333"
        assert client.post("/ncbi:linked/genomes", json={"keys": ["000005845", "x"]}).json() == {"genomes": {"000005845": "83333"}}

    def test_organisms_meta_and_ranks(self, client) -> None:
        organisms = client.post("/ncbi:linked/organisms", json={"keys": ["000005845", "nope"]}).json()
        assert organisms == {"organisms": {"000005845": "Escherichia coli str. K-12 substr. MG1655"}}
        meta = client.get("/ncbi:current/meta").json()
        assert meta["divisions"]["5"]["code"] == "PRI" and meta["genetic_codes"]["1"]["name"] == "Standard"
        assert client.get("/gtdb:232/meta").json() == {}
        lines = client.get("/ncbi:current/rank/genus").text.splitlines()
        assert sorted(json.loads(line)[0] for line in lines) == ["2242", "561", "9605"]
        assert client.get("/ncbi:current/rank/no%20rank").text.count("\n") == 3  # a rank with a space
        assert client.get("/ncbi:current/rank/nope").text == ""
        rows = client.get("/ncbi:linked/rows/genomes").text.splitlines()
        assert ["000005845", "83333", "Escherichia coli str. K-12 substr. MG1655"] in [json.loads(r) for r in rows]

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
            ("genomes", {"keys": "x"}, 400),
            ("ancestors", {"ids": ["1"], "attrs": "no"}, 400),
            ("genomes_under", {}, 400),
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

    def test_genomes_under_is_capped(self, client, monkeypatch) -> None:
        monkeypatch.setattr(server, "MAX_GENOMES", 2)
        answer = client.post("/ncbi:linked/genomes_under", json={"id": "1"}).json()
        assert len(answer["genomes"]) == 2 and answer["truncated"] is True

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
    """A host app mounts the routes under any prefix and keeps a Catalog in ``app.state.catalog``."""
    app = Starlette(routes=[Mount("/taxonomy", routes=taxonomy_routes())])
    app.state.catalog = Catalog(ncbi_file)
    with TestClient(app) as client:
        assert len(client.get("/taxonomy/taxonomies").json()["taxonomies"]) == 12
        assert client.post("/taxonomy/ncbi:current/nodes", json={"ids": ["562"]}).json()["nodes"]["562"][3] == "Escherichia coli"
        assert client.post("/taxonomy/ncbi:current/nodes", json={}).status_code == 400


def test_a_missing_or_foreign_file_fails_at_startup(tmp_path) -> None:
    with pytest.raises(FileNotFoundError, match="not found"):
        create_app(tmp_path / "missing.sqlite")
    junk = tmp_path / "junk"
    junk.write_bytes(b"x" * 100)
    with pytest.raises(ValueError, match="not an omnitax file"):
        create_app(junk)


def test_a_file_that_changes_is_followed(tmp_path) -> None:
    path = tmp_path / "t.sqlite"
    tax = omnitax.load("custom", "t", files=["tests/data/custom.tsv"])
    tax.save(path)
    with TestClient(create_app(path)) as client:
        assert client.post("/custom:t/nodes", json={"ids": ["new"]}).json()["nodes"] == {}
        tax.add("new", "A").save(path)  # replaced while the server runs: a new taxonomy row
        assert "new" in client.post("/custom:t/nodes", json={"ids": ["new"]}).json()["nodes"]


class TestRateLimit:
    def test_limit_applies_to_taxonomy_paths_and_a_token_lifts_it(self, ncbi_file, tmp_path) -> None:
        token = tmp_path / "token"
        token.write_text("tax-token-" + "x" * 20)
        app = create_app(ncbi_file, rate_limit=(2, 60.0), privileged_tokens=load_token_digests(token))
        with TestClient(app) as client:
            body = {"ids": ["562"]}
            codes = [client.post("/ncbi:current/nodes", json=body).status_code for _ in range(3)]
            assert codes == [200, 200, 429]
            limited = client.post("/ncbi:current/nodes", json=body)
            assert int(limited.headers["retry-after"]) >= 1 and "rate limit" in limited.json()["error"]
            assert client.get("/taxonomies").status_code == 429  # every taxonomy endpoint counts
            auth = {"authorization": "Bearer " + token.read_text()}
            assert all(client.post("/ncbi:current/nodes", json=body, headers=auth).status_code == 200 for _ in range(5))
            assert client.get("/health").status_code == 200 and client.get("/").status_code == 200

    def test_token_verdict_header(self, ncbi_file, tmp_path) -> None:
        token = tmp_path / "token"
        token.write_text("tax-token-" + "x" * 20)
        with TestClient(create_app(ncbi_file, privileged_tokens=load_token_digests(token))) as client:
            good = client.get("/health", headers={"authorization": "Bearer " + token.read_text()})
            bad = client.get("/health", headers={"authorization": "Bearer nope-nope-nope-nope"})
            none = client.get("/health")
        assert good.headers["x-token-valid"] == "true" and bad.headers["x-token-valid"] == "false"
        assert "x-token-valid" not in none.headers

    def test_forwarded_for_is_ignored_unless_the_peer_is_trusted(self, ncbi_file) -> None:
        with TestClient(create_app(ncbi_file, rate_limit=(1, 60.0))) as client:
            body = {"ids": ["562"]}
            first = client.post("/ncbi:current/nodes", json=body, headers={"x-forwarded-for": "10.0.0.1"})
            second = client.post("/ncbi:current/nodes", json=body, headers={"x-forwarded-for": "10.0.0.2"})
        assert (first.status_code, second.status_code) == (200, 429)

    def test_parse_rate_limit(self) -> None:
        assert parse_rate_limit("120/min") == (120, 60.0) and parse_rate_limit("5/s") == (5, 1.0)
        for bad in ("", "x/min", "0/min", "5/hour", "5"):
            with pytest.raises(ValueError):
                parse_rate_limit(bad)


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
        tax = api._wrap(RemoteStore(client, "ncbi:current"))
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
        tax = api._wrap(RemoteStore(client, "ncbi:current"))
        tax.consensus(["562", "564"])
        assert bodies[-1]["attrs"] is False
        assert tax["562"].lineage()[-1].attrs["genetic_code"] == 11 and bodies[-1]["attrs"] is True
        assert tax.consensus(["999"], formal=True).id == "561"  # the lift reads attrs

    def test_too_many_genomes_for_the_server_to_list(self, ncbi_file, monkeypatch) -> None:
        monkeypatch.setattr(server, "MAX_GENOMES", 1)
        linked = api._wrap(RemoteStore(client_for_app(create_app(ncbi_file)), "ncbi:linked"))
        with pytest.raises(ValueError, match="too many genomes"):
            linked.translate("1", linked)

    def test_a_server_error_is_a_client_error(self, ncbi_file) -> None:
        from omnitax.client import ClientError

        store = RemoteStore(client_for_app(create_app(ncbi_file)), "ncbi:current")
        with pytest.raises(ClientError, match="404"):
            store.client.post("ncbi:current/nope", {})
        with pytest.raises(KeyError, match="no taxonomy 'silva'"):
            RemoteStore(store.client, "silva")
        assert store.kind == "ncbi" and store.version == "current"
