"""The ``omnitax`` command: ``build`` and ``lookup`` in process, ``serve`` as a real subprocess."""

from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from omnitax import Taxonomy, cli
from omnitax.client import ClientError
from omnitax.taxdb import TaxDb


def _run(*argv: str, env: dict | None = None, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        [sys.executable, "-m", "omnitax", *argv],
        capture_output=True,
        text=True,
        env=env,
    )
    if check:
        assert result.returncode == 0, result.stderr
    return result


class TestBuild:
    def test_build_writes_the_file(self, tarball, tmp_path, capsys) -> None:
        out = tmp_path / "t.sqlite"
        assert cli.main(["build", "-o", str(out), "--taxdump", str(tarball)]) == 0
        assert "wrote" in capsys.readouterr().err
        assert TaxDb(out).info()["taxa"] == 9

    def test_build_is_quiet_on_request_and_refuses_to_overwrite(self, tarball, tmp_path, capsys) -> None:
        out = tmp_path / "t.sqlite"
        assert cli.main(["build", "-q", "-o", str(out), "--taxdump", str(tarball)]) == 0
        assert capsys.readouterr().err == ""
        assert cli.main(["build", "-q", "-o", str(out), "--taxdump", str(tarball)]) == 1
        assert "exists" in capsys.readouterr().err
        assert cli.main(["build", "-q", "--force", "--no-fuzzy", "-o", str(out), "--taxdump", str(tarball)]) == 0
        assert TaxDb(out).info()["fuzzy"] is False

    def test_a_bad_taxdump_is_an_error_not_a_traceback(self, tmp_path, capsys) -> None:
        bad = tmp_path / "bad.tar.gz"
        bad.write_bytes(b"nope")
        assert cli.main(["build", "-q", "-o", str(tmp_path / "x.sqlite"), "--taxdump", str(bad)]) == 1
        assert "omnitax: error:" in capsys.readouterr().err


class TestLookup:
    def test_taxid_and_name(self, taxdb_path, capsys) -> None:
        assert cli.main(["lookup", "--db", str(taxdb_path), "562", "Homo sapiens"]) == 0
        lines = capsys.readouterr().out.splitlines()
        assert lines[0] == "taxid\tname\trank\tparent\tgenetic_code\tmito_genetic_code"
        assert lines[1] == "562\tEscherichia coli\tspecies\t561\t11\t0"
        assert lines[2] == "9606\tHomo sapiens\tspecies\t9605\t1\t2"

    def test_lineage(self, taxdb_path, capsys) -> None:
        assert cli.main(["lookup", "--db", str(taxdb_path), "--lineage", "562"]) == 0
        ids = [line.split("\t")[0] for line in capsys.readouterr().out.splitlines()[1:]]
        assert ids == ["1", "2", "561", "562"]

    def test_search_and_fuzzy(self, taxdb_path, capsys) -> None:
        argv = ["lookup", "--db", str(taxdb_path), "--search", "--fuzzy", "--rank", "species"]
        assert cli.main([*argv, "escherichia colli"]) == 0
        assert capsys.readouterr().out.splitlines()[1].startswith("562\t")
        assert cli.main(["lookup", "--db", str(taxdb_path), "--search", "56", "--limit", "1"]) == 0
        assert len(capsys.readouterr().out.splitlines()) == 2

    def test_not_found_is_reported_and_exits_1(self, taxdb_path, capsys) -> None:
        assert cli.main(["lookup", "--db", str(taxdb_path), "562", "424242", "nobody"]) == 1
        captured = capsys.readouterr()
        assert "562\tEscherichia coli" in captured.out
        assert "not found: 424242" in captured.err and "not found: nobody" in captured.err

    def test_db_from_the_environment(self, taxdb_path, capsys, monkeypatch) -> None:
        monkeypatch.setenv("OMNITAX_DB", str(taxdb_path))
        assert cli.main(["lookup", "562"]) == 0
        assert "562\tEscherichia coli" in capsys.readouterr().out

    def test_db_cannot_be_combined_with_an_address(self, taxdb_path, capsys) -> None:
        assert cli.main(["lookup", "--db", str(taxdb_path), "--url", "http://localhost:1", "562"]) == 2
        assert "cannot be combined" in capsys.readouterr().err

    def test_an_unreachable_server_is_an_error(self, tmp_path, capsys) -> None:
        assert cli.main(["lookup", "--socket", str(tmp_path / "none.sock"), "562"]) == 1
        assert "cannot talk to omnitax" in capsys.readouterr().err


def test_version_and_help() -> None:
    assert _run("--version").stdout.startswith("omnitax 0.1.0")
    for command in ("build", "lookup", "serve"):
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
def server(taxdb_path, tmp_path_factory):
    """``omnitax serve`` on a Unix socket and on TCP at once, with a token and a rate limit."""
    directory = tmp_path_factory.mktemp("serve")
    socket_path = directory / "omnitax.sock"
    tokens = directory / "tokens"
    token = "serve-token-" + "z" * 24
    tokens.write_text(token + "\n")
    port = _free_port()
    process = subprocess.Popen(
        [
            sys.executable, "-m", "omnitax", "serve",
            "--db", str(taxdb_path), "--socket", str(socket_path), "--tcp", f"127.0.0.1:{port}",
            "--rate-limit", "6/min", "--privileged-token-file", str(tokens),
            "--log-level", "warning",
        ],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        _wait_for(lambda: _connectable(socket.AF_UNIX, str(socket_path)), process, "the socket")
        _wait_for(lambda: _connectable(socket.AF_INET, ("127.0.0.1", port)), process, "the port")
        yield {"socket": socket_path, "port": port, "tokens": tokens, "token": token, "process": process}
    finally:
        process.terminate()
        process.wait(timeout=20)


class TestServe:
    def test_socket_and_tcp_answer_the_same(self, server) -> None:
        with Taxonomy.connect(socket=server["socket"], token=server["token"]) as by_socket:
            with Taxonomy.connect(url=f"http://127.0.0.1:{server['port']}", token=server["token"]) as by_tcp:
                for tax in (by_socket, by_tcp):
                    taxon = tax.taxid(562)
                    assert taxon.name == "Escherichia coli" and taxon.division_code == "BCT"
                    assert [t.taxid for t in taxon.lineage()] == [1, 2, 561, 562]
                    assert tax.search("escherichia colli", fuzzy=True)[0].taxon.taxid == 562
                assert by_socket.info() == by_tcp.info()

    def test_the_socket_is_private_to_user_and_group(self, server) -> None:
        assert (server["socket"].stat().st_mode & 0o777) == 0o660

    def test_cli_lookup_against_the_server(self, server) -> None:
        result = _run("lookup", "--socket", str(server["socket"]), "--token-file", str(server["tokens"]), "562")
        assert "562\tEscherichia coli\tspecies\t561\t11\t0" in result.stdout

    def test_environment_selects_the_server(self, server) -> None:
        import os

        env = {**os.environ, "OMNITAX_SOCKET": str(server["socket"]), "OMNITAX_TOKEN": server["token"]}
        env.pop("OMNITAX_DB", None)
        env.pop("OMNITAX_URL", None)
        assert "562\t" in _run("lookup", "562", env=env).stdout

    def test_a_wrong_token_warns(self, server, tmp_path) -> None:
        wrong = tmp_path / "wrong"
        wrong.write_text("w" * 30 + "\n")
        result = _run("lookup", "--socket", str(server["socket"]), "--token-file", str(wrong), "562")
        assert "omnitax: warning:" in result.stderr and "does not accept this access token" in result.stderr

    def test_rate_limit_without_a_token_and_retries(self, server) -> None:
        url = f"http://127.0.0.1:{server['port']}"
        with Taxonomy.connect(url=url, cache=False) as tax:
            tax.info()  # counts, too: /taxonomy/info is limited like the rest
            with pytest.raises(ClientError) as raised:
                for _ in range(10):
                    tax.taxids([562])
            assert raised.value.status_code == 429

    def test_sigterm_removes_the_socket(self, taxdb_path, tmp_path) -> None:
        path = tmp_path / "s.sock"
        process = subprocess.Popen(
            [sys.executable, "-m", "omnitax", "serve", "--db", str(taxdb_path), "--socket", str(path), "--log-level", "warning"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            _wait_for(lambda: _connectable(socket.AF_UNIX, str(path)), process, "the socket")
        finally:
            process.terminate()
            process.wait(timeout=20)
        assert not path.exists()

    def test_a_live_socket_is_not_stolen(self, server, taxdb_path) -> None:
        result = _run("serve", "--db", str(taxdb_path), "--socket", str(server["socket"]), check=False)
        assert result.returncode == 1 and "already listening" in result.stderr

    def test_missing_file(self, tmp_path) -> None:
        result = _run("serve", "--db", str(tmp_path / "none.sqlite"), "--socket", str(tmp_path / "s"), check=False)
        assert result.returncode == 1 and "not found" in result.stderr

    def test_a_short_token_file_is_refused(self, taxdb_path, tmp_path) -> None:
        tokens = tmp_path / "t"
        tokens.write_text("short\n")
        result = _run("serve", "--db", str(taxdb_path), "--socket", str(tmp_path / "s"),
                      "--privileged-token-file", str(tokens), check=False)
        assert result.returncode == 1 and "shorter than" in result.stderr
