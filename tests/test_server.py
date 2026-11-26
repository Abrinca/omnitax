"""The ``/taxonomy/*`` endpoints and the standalone app, on the synthetic taxdump."""

from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from omnitax.client import Client
from omnitax.limits import load_token_digests, parse_rate_limit
from omnitax.server import create_app, taxonomy_routes
from omnitax.taxdb import TaxDb
from omnitax.taxonomy import Taxonomy, TaxonNotFound


@pytest.fixture(scope="module")
def client(taxdb_path):
    with TestClient(create_app(taxdb_path)) as client:
        yield client


class TestEndpoints:
    def test_root_and_health(self, client) -> None:
        root = client.get("/").json()
        assert root["service"] == "omnitax" and "/taxonomy/search" in root["endpoints"]
        assert client.get("/health").json()["status"] == "ok"

    def test_info(self, client) -> None:
        info = client.get("/taxonomy/info").json()
        assert info["taxa"] == 9 and info["fuzzy"] is True
        assert info["genetic_codes"][0]["id"] == 1

    def test_calls(self, client) -> None:
        nodes = client.post("/taxonomy/nodes", json={"taxids": [562, 12, 424242]}).json()["nodes"]
        assert nodes[0]["genetic_code_id"] == 11 and nodes[1]["merged_from"] == 12 and nodes[2] is None
        lineage = client.post("/taxonomy/lineage", json={"taxids": [562]}).json()["lineages"][0]
        assert [s["taxid"] for s in lineage] == [1, 2, 561, 562]
        children = client.post("/taxonomy/children", json={"taxid": 561}).json()
        assert [t["taxid"] for t in children["taxa"]] == [550, 562]
        lookup = client.post("/taxonomy/lookup", json={"names": ["E. coli"]}).json()["results"]
        assert lookup[0]["matches"][0]["taxid"] == 562
        hits = client.post(
            "/taxonomy/search", json={"query": "escherichia colli", "fuzzy": True, "limit": 2}
        ).json()["hits"]
        assert hits[0]["taxid"] == 562 and len(hits) <= 2
        names = client.post("/taxonomy/names", json={"taxids": [562]}).json()["names"][0]
        assert len(names) == 4

    @pytest.mark.parametrize(
        ("path", "body", "status"),
        [
            ("nodes", {}, 400),
            ("nodes", {"taxids": []}, 400),
            ("nodes", {"taxids": ["x"]}, 400),
            ("nodes", {"taxids": [True]}, 400),
            ("nodes", {"taxids": list(range(1, 1002))}, 400),
            ("children", {"taxid": 0}, 400),
            ("children", {"taxid": 1, "descendants": "yes"}, 400),
            ("lookup", {"names": [""]}, 400),
            ("lookup", {"names": "E. coli"}, 400),
            ("search", {"query": " "}, 400),
            ("search", {"query": "a", "limit": 0}, 400),
        ],
    )
    def test_bad_requests(self, client, path, body, status) -> None:
        response = client.post(f"/taxonomy/{path}", json=body)
        assert response.status_code == status and "error" in response.json()

    def test_body_must_be_json_and_small(self, client) -> None:
        assert client.post("/taxonomy/nodes", content=b"{nope").status_code == 400
        assert client.post("/taxonomy/nodes", content=b"[1]").status_code == 400
        assert client.post("/taxonomy/nodes", content=b" " * (1 << 21)).status_code == 413

    def test_limit_is_capped(self, client) -> None:
        hits = client.post("/taxonomy/search", json={"query": "e", "limit": 10_000}).json()["hits"]
        assert len(hits) <= 100

    def test_unknown_path_and_wrong_method_are_json_errors(self, client) -> None:
        assert client.get("/nope").status_code == 404
        assert "error" in client.get("/nope").json()
        assert client.get("/taxonomy/nodes").status_code == 405


def test_routes_mount_into_another_starlette_app(taxdb_path) -> None:
    """``taxonomy_routes()`` only needs ``app.state.taxdb``: a host app (sylphd) can mount it."""
    app = Starlette(routes=taxonomy_routes())
    app.state.taxdb = TaxDb(taxdb_path)
    with TestClient(app) as client:
        assert client.get("/taxonomy/info").json()["taxa"] == 9
        assert client.post("/taxonomy/nodes", json={"taxids": [562]}).json()["nodes"][0]["name"] == "Escherichia coli"
        assert client.post("/taxonomy/nodes", json={}).status_code == 400


def test_a_missing_file_fails_at_startup(tmp_path) -> None:
    from omnitax.taxdb import TaxDbError

    with pytest.raises(TaxDbError, match="not found"):
        create_app(tmp_path / "missing.sqlite")


class TestRateLimit:
    def test_limit_applies_to_taxonomy_paths_and_a_token_lifts_it(self, taxdb_path, tmp_path) -> None:
        token = tmp_path / "token"
        token.write_text("tax-token-" + "x" * 20)
        app = create_app(
            taxdb_path,
            rate_limit=(2, 60.0),
            privileged_tokens=load_token_digests(token),
        )
        with TestClient(app) as client:
            body = {"taxids": [562]}
            codes = [client.post("/taxonomy/nodes", json=body).status_code for _ in range(3)]
            assert codes == [200, 200, 429]
            limited = client.post("/taxonomy/nodes", json=body)
            assert int(limited.headers["retry-after"]) >= 1 and "rate limit" in limited.json()["error"]
            auth = {"authorization": "Bearer " + token.read_text()}
            assert all(
                client.post("/taxonomy/nodes", json=body, headers=auth).status_code == 200
                for _ in range(5)
            )
            assert client.get("/health").status_code == 200  # other endpoints untouched

    def test_token_verdict_header(self, taxdb_path, tmp_path) -> None:
        token = tmp_path / "token"
        token.write_text("tax-token-" + "x" * 20)
        app = create_app(taxdb_path, privileged_tokens=load_token_digests(token))
        with TestClient(app) as client:
            good = client.get("/health", headers={"authorization": "Bearer " + token.read_text()})
            bad = client.get("/health", headers={"authorization": "Bearer nope-nope-nope-nope"})
            none = client.get("/health")
        assert good.headers["x-token-valid"] == "true"
        assert bad.headers["x-token-valid"] == "false"
        assert "x-token-valid" not in none.headers

    def test_forwarded_for_is_ignored_unless_the_peer_is_trusted(self, taxdb_path) -> None:
        # The TestClient peer is not "unix"; without --trusted-proxy the header changes nothing.
        with TestClient(create_app(taxdb_path, rate_limit=(1, 60.0))) as client:
            body = {"taxids": [562]}
            first = client.post("/taxonomy/nodes", json=body, headers={"x-forwarded-for": "10.0.0.1"})
            second = client.post("/taxonomy/nodes", json=body, headers={"x-forwarded-for": "10.0.0.2"})
        assert (first.status_code, second.status_code) == (200, 429)

    def test_parse_rate_limit(self) -> None:
        assert parse_rate_limit("120/min") == (120, 60.0)
        assert parse_rate_limit("5/s") == (5, 1.0)
        for bad in ("", "x/min", "0/min", "5/hour", "5"):
            with pytest.raises(ValueError):
                parse_rate_limit(bad)


def test_remote_backend_gives_the_same_answers(client, taxdb_path) -> None:
    remote_client = Client(base_url="http://testserver")
    remote_client._client = client  # a TestClient is an httpx.Client
    remote = Taxonomy.from_client(remote_client)
    local = Taxonomy.connect(db=taxdb_path)
    assert remote.taxid(12).to_dict() == local.taxid(12).to_dict()
    assert [t.taxid for t in remote.taxid(1).descendants("species")] == [
        t.taxid for t in local.taxid(1).descendants("species")
    ]
    assert remote.taxid(562).genetic_code()["id"] == 11
    assert [m.taxon.taxid for m in remote.search("escherichia colli", fuzzy=True)][0] == 562
    assert remote.by_name("human")[0].taxid == 9606
    assert remote.taxid(562).division_code == "BCT"
    with pytest.raises(TaxonNotFound):
        remote.taxid(424242)
