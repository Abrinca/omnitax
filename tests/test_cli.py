"""The ``omnitax`` command: everything in process, ``serve`` as a real subprocess."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

import omnitax
from conftest import DATA
from omnitax import cli
from omnitax.client import ClientError


def _run(*argv: str, env: dict | None = None, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run([sys.executable, "-m", "omnitax", *argv], capture_output=True, text=True, env=env)
    if check:
        assert result.returncode == 0, result.stderr
    return result


def _main(capsys, *argv: str) -> tuple[int, list[list[str]], str]:
    code = cli.main(list(argv))
    captured = capsys.readouterr()
    return code, [line.split("\t") for line in captured.out.splitlines()], captured.err


class TestBuild:
    def test_build_adds_taxonomies_and_replaces_by_label(self, tmp_path, capsys) -> None:
        out = tmp_path / "t.sqlite"
        gtdb = [f"--file=gtdb={DATA / 'gtdb' / n}" for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv")]
        links = [f"--file=gtdb-links={DATA / 'gtdb' / f'{k}_metadata_r232.tsv'}" for k in ("bac120", "ar53")]
        code, _, err = _main(capsys, "build", "-o", str(out), f"--file=ncbi={DATA / 'ncbi'}", *gtdb, *links, "ncbi:current+gtdb:232", "gtdb:232")
        assert code == 0 and "wrote ncbi:current" in err and "wrote gtdb:232" in err
        assert [e["label"] for e in omnitax.taxonomies(out)] == ["gtdb:232", "ncbi:current"]
        assert omnitax.open(out, "ncbi").genome("GCF_000005845.2").id == "83333"  # the links are genomes of NCBI
        assert omnitax.taxonomies(out)[1]["genomes"] == 6  # the metadata lists seven genomes, one has no taxid
        assert cli.main(["build", "-q", "-o", str(out), f"--file=ncbi={DATA / 'ncbi'}", "--no-fuzzy", "ncbi:current"]) == 0
        assert capsys.readouterr().err == "" and omnitax.taxonomies(out)[1]["fuzzy"] is False and omnitax.taxonomies(out)[1]["genomes"] == 0

    def test_representatives_and_urls(self, tmp_path, capsys) -> None:
        out = tmp_path / "t.sqlite"
        files = [f"--file=gtdb={DATA / 'gtdb' / n}" for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv", "bac120_metadata_r232.tsv", "ar53_metadata_r232.tsv")]
        assert cli.main(["build", "-q", "-o", str(out), *files, "gtdb:232+representatives"]) == 0
        assert omnitax.taxonomies(out)[0]["genomes"] == 3
        assert cli.main(["build", "-q", "-o", str(out), "--url", "ncbi=http://127.0.0.1:1/x.tar.gz", "ncbi"]) == 1
        assert "127.0.0.1:1" in capsys.readouterr().err  # the given URL was used, not the default

    def test_custom_trees(self, tmp_path, capsys) -> None:
        out = tmp_path / "t.sqlite"
        assert cli.main(["build", "-q", "-o", str(out), f"--file=custom={DATA / 'custom.tsv'}", "--columns", "id,parent,rank,name", "custom:mine"]) == 0
        assert omnitax.open(out, "custom:mine")["a1"].name == "Alpha one"

    @pytest.mark.parametrize(("spec", "message"), [("ncbi+nope", "unknown modifier"), ("gtdb:232+assemblies", "unknown modifier"), ("nope", "unknown kind"), ("gtdb:1", "version"), ("custom", "needs files")])
    def test_bad_specs_are_errors_not_tracebacks(self, spec, message, tmp_path, capsys) -> None:
        code, _, err = _main(capsys, "build", "-q", "-o", str(tmp_path / "x.sqlite"), spec)
        assert code == 1 and f"omnitax: error:" in err and message in err
        assert not (tmp_path / "x.sqlite").exists()


class TestQueries:
    @pytest.fixture(autouse=True)
    def db(self, ncbi_file, monkeypatch) -> None:
        monkeypatch.setenv("OMNITAX_DB", str(ncbi_file))
        monkeypatch.setenv("OMNITAX_TAXONOMY", "ncbi:current")

    def test_list(self, capsys) -> None:
        code, rows, _ = _main(capsys, "list")
        assert code == 0 and rows[0][:2] == ["taxonomy", "nodes"]
        assert [r[0] for r in rows[1:]] == ["custom:unit", "custom:t", "dst:t", "gtdb:mt", "gtdb:v1", "gtdb:v2", "gtdb:232", "ncbi:mt", "ncbi:current", "ncbi:linked", "plain:t", "src:t"] and rows[10][1] == "13"

    def test_lookup_by_id_alias_and_name(self, capsys) -> None:
        code, rows, _ = _main(capsys, "lookup", "562", "12", "Homo sapiens", "e. coli")
        assert code == 0 and rows[0] == ["id", "name", "rank", "parent"]
        assert rows[1:] == [["562", "Escherichia coli", "species", "561"], ["562", "Escherichia coli", "species", "561"], ["9606", "Homo sapiens", "species", "9605"], ["562", "Escherichia coli", "species", "561"]]

    def test_not_found_is_reported_and_exits_1(self, capsys) -> None:
        code, rows, err = _main(capsys, "lookup", "562", "424242", "nobody")
        assert code == 1 and rows[1][0] == "562" and "not found: 424242" in err and "not found: nobody" in err

    def test_lineage(self, capsys) -> None:
        _, rows, _ = _main(capsys, "lineage", "562")
        assert [r[1] for r in rows[1:]] == ["1", "2", "561", "562"] and rows[-1] == ["562", "562", "Escherichia coli", "species"]
        _, rows, _ = _main(capsys, "lineage", "--standard", "562")
        assert [r[3] for r in rows[1:]] == ["domain", "", "", "", "", "genus", "species"]

    def test_search_and_fuzzy(self, capsys) -> None:
        code, rows, _ = _main(capsys, "search", "escherichia colli", "--match", "fuzzy", "--rank", "species")
        assert code == 0 and rows[1][0] == "562"
        _, rows, _ = _main(capsys, "search", "escherichia", "--limit", "1")
        assert len(rows) == 2
        assert _main(capsys, "search", "zzz")[0] == 1

    def test_translate_through_genomes(self, capsys) -> None:
        code, rows, _ = _main(capsys, "translate", "-t", "ncbi:linked", "--to", "gtdb:232", "562", "561", "9606")
        assert code == 1  # nothing translates 9606
        assert rows[1][:5] == ["562", "Escherichia coli", "s__Escherichia coli", "Escherichia coli", "species"]
        assert rows[2][2] == "g__Escherichia" and rows[3][2:] == ["", "", ""]
        _, rows, _ = _main(capsys, "translate", "-t", "ncbi:linked", "--to", "gtdb:232", "--threshold", "0.4", "561")
        assert rows[1][2] == "s__Escherichia coli"

    def test_translate_weight_and_cap(self, capsys) -> None:
        base = ["translate", "-t", "src:t", "--to", "dst:t", "--threshold", "0.5"]
        assert _main(capsys, *base, "G")[1][1][2] == "G2"  # leaf is the default
        assert _main(capsys, *base, "--weight", "genome", "G")[1][1][2] == "T1"
        assert _main(capsys, *base, "--weight", "genome", "--cap", "G")[1][1][2:] == ["G2", "G2", "genus"]
        assert _main(capsys, *base, "C2")[1][1][2] == "T7" and _main(capsys, *base, "--cap", "C2")[1][1][2] == "F2"

    def test_search_matches(self, capsys) -> None:
        assert [r[0] for r in _main(capsys, "search", "coli", "--match", "substring")[1][1:]] == ["562", "83333"]
        assert _main(capsys, "search", "coli")[0] == 1 and _main(capsys, "search", "e. coli", "--match", "exact")[1][1][0] == "562"

    def test_genome_and_translate_details(self, capsys) -> None:
        code, rows, _ = _main(capsys, "genome", "-t", "ncbi:linked", "GCF_000005845.2", "GCA_000000001", "GCF_999")
        assert code == 1 and rows[1] == ["GCF_000005845.2", "83333", "Escherichia coli K-12", "no rank", "Escherichia coli str. K-12 substr. MG1655"]
        assert rows[2][1:] == ["562", "Escherichia coli", "species", "Escherichia coli"]
        base = ["translate", "-t", "src:t", "--to", "dst:t", "--threshold", "0.5", "--weight", "genome", "--details"]
        code, rows, _ = _main(capsys, *base, "G")
        assert rows[0][-2:] == ["support", "total"] and rows[1] == ["G", "G", "T1", "T1", "species", "8", "11"]

    def test_a_named_taxonomy_that_is_not_there(self, capsys) -> None:
        code, _, err = _main(capsys, "lookup", "-t", "silva", "562")
        assert code == 1 and "no taxonomy 'silva'" in err

    def test_several_taxonomies_need_a_name(self, capsys, monkeypatch) -> None:
        monkeypatch.delenv("OMNITAX_TAXONOMY")
        code, _, err = _main(capsys, "lookup", "562")
        assert code == 1 and "several taxonomies" in err

    def test_db_cannot_be_combined_with_an_address(self, ncbi_file) -> None:
        with pytest.raises(SystemExit) as caught:
            cli.build_parser().parse_args(["lookup", "--db", str(ncbi_file), "--url", "http://localhost:1", "562"])
        assert caught.value.code == 2

    def test_an_unreachable_server_is_an_error(self, tmp_path, capsys) -> None:
        code, _, err = _main(capsys, "lookup", "--socket", str(tmp_path / "none.sock"), "562")
        assert code == 1 and "cannot talk to omnitax" in err


def test_version_and_help() -> None:
    assert _run("--version").stdout.startswith("omnitax 0.2.0")
    for command in ("build", "list", "lookup", "lineage", "search", "translate", "serve"):
        assert "usage: omnitax " + command in _run(command, "--help").stdout


def _wait_for(ready, process: subprocess.Popen, what: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(f"omnitax serve exited early: {process.stderr.read()}")
        if ready():
            return
        time.sleep(0.05)
    raise AssertionError(f"{what} did not come up")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _connectable(family: int, address) -> bool:
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        try:
            probe.connect(address)
        except OSError:
            return False
        return True


@pytest.fixture(scope="module")
def server(ncbi_file, tmp_path_factory):
    """``omnitax serve`` on a Unix socket and on TCP at once, with a token and a rate limit."""
    directory = tmp_path_factory.mktemp("serve")
    socket_path, tokens, token, port = directory / "omnitax.sock", directory / "tokens", "serve-token-" + "z" * 24, _free_port()
    tokens.write_text(token + "\n")
    process = subprocess.Popen(
        [sys.executable, "-m", "omnitax", "serve", str(ncbi_file), "--socket", str(socket_path), "--tcp", f"127.0.0.1:{port}",
         "--rate-limit", "30/min", "--privileged-token-file", str(tokens), "--log-level", "warning"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        _wait_for(lambda: _connectable(socket.AF_UNIX, str(socket_path)), process, "the socket")
        _wait_for(lambda: _connectable(socket.AF_INET, ("127.0.0.1", port)), process, "the port")
        yield {"socket": socket_path, "port": port, "tokens": tokens, "token": token}
    finally:
        process.terminate()
        process.wait(timeout=20)


class TestServe:
    def test_socket_and_tcp_answer_like_the_file(self, server, ncbi_file) -> None:
        url = f"http://127.0.0.1:{server['port']}"
        with omnitax.open(ncbi_file, "ncbi:current") as local:
            for tax in (omnitax.connect(socket=server["socket"], taxonomy="ncbi:current", token=server["token"]), omnitax.connect(url=url, taxonomy="ncbi:current", token=server["token"])):
                with tax:
                    assert (tax.kind, tax.version) == ("ncbi", "current")
                    assert [t.id for t in tax["562"].lineage()] == [t.id for t in local["562"].lineage()] == ["1", "2", "561", "562"]
                    assert tax.search("escherichia colli", match="fuzzy")[0].id == "562"
                    assert tax.consensus({"562": 6, "564": 4}, 0.5).id == "562" and tax["562"].names == local["562"].names
                    assert tax.subset(["562"]).stats()["nodes"] == 4  # rows() over the wire

    def test_translate_between_two_taxonomies_of_one_server(self, server) -> None:
        with omnitax.connect(socket=server["socket"], taxonomy="gtdb", token=server["token"]) as gtdb, omnitax.connect(socket=server["socket"], taxonomy="ncbi:linked", token=server["token"]) as ncbi:
            assert gtdb.translate("g__Escherichia", ncbi).id == "561"
            assert ncbi.translate("562", gtdb).id == "s__Escherichia coli"

    def test_the_socket_is_private_to_user_and_group(self, server) -> None:
        assert (server["socket"].stat().st_mode & 0o777) == 0o660

    def test_cli_against_the_server(self, server) -> None:
        result = _run("lookup", "--socket", str(server["socket"]), "--token-file", str(server["tokens"]), "-t", "ncbi:current", "562")
        assert "562\tEscherichia coli\tspecies\t561" in result.stdout
        assert "gtdb:232\t" in _run("list", "--socket", str(server["socket"]), "--token-file", str(server["tokens"])).stdout

    def test_environment_selects_the_server(self, server) -> None:
        env = {**os.environ, "OMNITAX_SOCKET": str(server["socket"]), "OMNITAX_TOKEN": server["token"], "OMNITAX_TAXONOMY": "ncbi:current"}
        env.pop("OMNITAX_DB", None)
        env.pop("OMNITAX_URL", None)
        assert "562\t" in _run("lookup", "562", env=env).stdout

    def test_a_wrong_token_warns(self, server, tmp_path) -> None:
        wrong = tmp_path / "wrong"
        wrong.write_text("w" * 30 + "\n")
        result = _run("lookup", "--socket", str(server["socket"]), "--token-file", str(wrong), "-t", "ncbi:current", "562")
        assert "omnitax: warning:" in result.stderr and "does not accept this access token" in result.stderr

    def test_rate_limit_without_a_token(self, server) -> None:
        with omnitax.connect(url=f"http://127.0.0.1:{server['port']}", taxonomy="ncbi:current") as tax:
            with pytest.raises(ClientError) as raised:
                for _ in range(40):
                    tax.many(["562"])
            assert raised.value.status_code == 429

    def test_sigterm_removes_the_socket(self, ncbi_file, tmp_path) -> None:
        path = tmp_path / "s.sock"
        process = subprocess.Popen([sys.executable, "-m", "omnitax", "serve", str(ncbi_file), "--socket", str(path), "--log-level", "warning"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            _wait_for(lambda: _connectable(socket.AF_UNIX, str(path)), process, "the socket")
        finally:
            process.terminate()
            process.wait(timeout=20)
        assert not path.exists()

    def test_a_live_socket_is_not_stolen(self, server, ncbi_file) -> None:
        result = _run("serve", str(ncbi_file), "--socket", str(server["socket"]), check=False)
        assert result.returncode == 1 and "already listening" in result.stderr

    def test_missing_file_and_no_file(self, tmp_path) -> None:
        result = _run("serve", str(tmp_path / "none.sqlite"), "--socket", str(tmp_path / "s"), check=False)
        assert result.returncode == 1 and "not found" in result.stderr
        env = {k: v for k, v in os.environ.items() if k != "OMNITAX_DB"}
        assert "no taxonomy file" in _run("serve", "--socket", str(tmp_path / "s"), check=False, env=env).stderr

    def test_a_short_token_file_is_refused(self, ncbi_file, tmp_path) -> None:
        tokens = tmp_path / "t"
        tokens.write_text("short\n")
        result = _run("serve", str(ncbi_file), "--socket", str(tmp_path / "s"), "--privileged-token-file", str(tokens), check=False)
        assert result.returncode == 1 and "shorter than" in result.stderr
