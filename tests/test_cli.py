"""The ``omnitax`` command: everything in process, ``serve`` as a real subprocess."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time

import pytest
from conftest import DATA

import omnitax
from omnitax import cli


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
    def test_two_specs_of_one_taxonomy_are_refused_before_anything_happens(self, tmp_path, capsys) -> None:
        out = tmp_path / "t.sqlite"
        for specs, suggestion in ((["ncbi+assemblies", "gtdb:232", "ncbi+gtdb:232"], "ncbi+assemblies+gtdb:232"), (["gtdb", "gtdb:232"], "gtdb"), (["ncbi", "ncbi:current"], "ncbi")):
            code, _, err = _main(capsys, "build", "-o", str(out), "-q", *specs)
            assert code == 1 and "is given 2 times" in err and f"did you mean {suggestion}?" in err and not out.exists()

    def test_replacing_a_taxonomy_says_what_it_had(self, tmp_path, capsys) -> None:
        out = tmp_path / "t.sqlite"
        build = ["build", "-o", str(out), f"--file=ncbi={DATA / 'ncbi'}", "--no-fuzzy"]
        links = ["--file", f"gtdb-links={DATA / 'gtdb' / 'bac120_metadata_r232.tsv'}"]
        assert _main(capsys, *build, *links, "ncbi:current+gtdb:232")[0] == 0
        code, _, err = _main(capsys, *build, "-q", "ncbi:current")  # a second run, without the links
        assert code == 0 and "replacing ncbi:current (it had the links of gtdb:232: " in err
        code, _, err = _main(capsys, *build, "-q", "ncbi:current")
        assert "replacing" not in err  # nothing it had is lost now: an info, not shown with -q

    def test_build_adds_taxonomies_and_replaces_by_label(self, tmp_path, capsys) -> None:
        out = tmp_path / "t.sqlite"
        gtdb = [f"--file=gtdb={DATA / 'gtdb' / n}" for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv")]
        links = [f"--file=gtdb-links={DATA / 'gtdb' / f'{k}_metadata_r232.tsv'}" for k in ("bac120", "ar53")]
        code, _, err = _main(capsys, "build", "-o", str(out), f"--file=ncbi={DATA / 'ncbi'}", *gtdb, *links, "ncbi:current+gtdb:232", "gtdb:232")
        assert code == 0 and "wrote ncbi:current" in err and "wrote gtdb:232" in err
        assert [e["label"] for e in omnitax.taxonomies(out)] == ["gtdb:232", "ncbi:current"]
        assert omnitax.open(out, "ncbi").link("GCF_000005845.2").taxon.id == "83333"  # the links are genomes of NCBI
        assert omnitax.taxonomies(out)[1]["links"] == 6  # the metadata lists seven genomes, one has no taxid
        assert cli.main(["build", "-q", "-o", str(out), f"--file=ncbi={DATA / 'ncbi'}", "--no-fuzzy", "ncbi:current"]) == 0
        assert capsys.readouterr().err.startswith("omnitax: replacing ncbi:current (it had the links of gtdb:232: 6") and omnitax.taxonomies(out)[1]["fuzzy"] is False and omnitax.taxonomies(out)[1]["links"] == 0

    def test_representatives_and_urls(self, tmp_path, capsys) -> None:
        out = tmp_path / "t.sqlite"
        files = [f"--file=gtdb={DATA / 'gtdb' / n}" for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv", "bac120_metadata_r232.tsv", "ar53_metadata_r232.tsv")]
        assert cli.main(["build", "-q", "-o", str(out), *files, "gtdb:232+representatives"]) == 0
        assert omnitax.taxonomies(out)[0]["links"] == 3
        assert cli.main(["build", "-q", "-o", str(out), "--source-url", "ncbi=http://127.0.0.1:1/x.tar.gz", "ncbi"]) == 1
        assert "127.0.0.1:1" in capsys.readouterr().err  # the given URL was used, not the default

    def test_custom_trees(self, tmp_path, capsys) -> None:
        out = tmp_path / "t.sqlite"
        assert cli.main(["build", "-q", "-o", str(out), f"--file=custom={DATA / 'custom.tsv'}", "--columns", "id,parent,rank,name", "custom:mine"]) == 0
        assert omnitax.open(out, "custom:mine")["a1"].name == "Alpha one"

    @pytest.mark.parametrize(("spec", "message"), [("ncbi+nope", "unknown modifier"), ("nope", "unknown kind")])
    def test_bad_specs_are_errors_not_tracebacks(self, spec, message, tmp_path, capsys) -> None:
        code, _, err = _main(capsys, "build", "-q", "-o", str(tmp_path / "x.sqlite"), spec)
        assert code == 1 and "omnitax: error:" in err and message in err
        assert not (tmp_path / "x.sqlite").exists()

    def test_files_and_urls_of_no_spec_are_errors_before_anything_is_downloaded(self, tmp_path, capsys) -> None:
        out = tmp_path / "t.sqlite"
        for option, value, message in (
            ("--file", str(DATA / "ncbi"), "give KIND=VALUE"),  # no kind
            ("--file", "ncbi=", "give KIND=VALUE"),
            ("--file", f"gtdb={DATA / 'gtdb'}", "no spec of kind 'gtdb'"),  # a kind that is not built
            ("--file", f"gtdb-links={DATA / 'gtdb'}", "no spec of kind 'gtdb-links'"),  # the links of a spec that has none
            ("--source-url", "gtdb=http://127.0.0.1:1/x", "no spec of kind 'gtdb'"),
            ("--source-url", "http://127.0.0.1:1/x", "give KIND=VALUE"),
        ):
            code, _, err = _main(capsys, "build", "-q", "-o", str(out), option, value, "ncbi")
            assert code == 1 and "omnitax: error:" in err and message in err and not out.exists(), (option, value, err)

    def test_a_build_that_yields_nothing_is_an_error_and_writes_nothing(self, tmp_path, capsys) -> None:
        out = tmp_path / "t.sqlite"
        table = tmp_path / "t.csv"
        table.write_text("r,,no rank,root\nA,r,genus,Alpha\n")
        code, _, err = _main(capsys, "build", "-q", "-o", str(out), f"--file=custom={table}", "custom:t")  # the default separator is a tab
        assert code == 1 and "t.csv:1 has 1 columns" in err and not out.exists()
        gtdb = [f"--file=gtdb={DATA / 'gtdb' / n}" for n in ("bac120_taxonomy_r232.tsv", "ar53_taxonomy_r232.tsv")]
        code, _, err = _main(capsys, "build", "-q", "-o", str(out), *gtdb, "gtdb:232+representatives")  # no metadata files
        assert code == 1 and "needs the metadata files" in err and not out.exists()
        code, _, err = _main(capsys, "build", "-q", "-o", str(out), "ncbi+gtdb:999")
        assert code == 1 and "gtdb version '999'" in err and not out.exists()  # before NCBI is downloaded: this would take minutes, or fail offline

    def test_a_value_error_of_the_library_is_one_line(self, tmp_path, capsys) -> None:
        table = tmp_path / "t.tsv"
        table.write_text("id\tparent\trank\tname\nr\t\tno rank\troot\n")
        code, _, err = _main(capsys, "build", "-q", "-o", str(tmp_path / "t.sqlite"), f"--file=custom={table}", "--custom-header", "--columns", "id,parent,rank", "custom:t", "--overlay", str(tmp_path / "nope"))
        assert code == 1 and err.count("\n") == 1 and "omnitax: error:" in err


class TestQueries:
    @pytest.fixture(autouse=True)
    def db(self, ncbi_file, monkeypatch) -> None:
        monkeypatch.setenv("OMNITAX_DB", str(ncbi_file))
        monkeypatch.setenv("OMNITAX_TAXONOMY", "ncbi:current")

    def test_list(self, capsys) -> None:
        code, rows, _ = _main(capsys, "list")
        assert code == 0 and rows[0][:2] == ["taxonomy", "nodes"]
        assert {r[0]: r[1] for r in rows[1:]}["ncbi:current"] == "13" and "gtdb:232" in [r[0] for r in rows[1:]]
        assert {r[0]: r[5] for r in rows[1:]}["multi:t"] == "A=3,B=3" and {r[0]: r[5] for r in rows[1:]}["ncbi:current"] == ""
        assert rows[0][-2:] == ["omnitax", "files"] and {r[0]: r[-2:] for r in rows[1:]}["ncbi:current"] == [omnitax.__version__, "6"]

    def test_list_json_has_the_provenance(self, capsys) -> None:
        import json

        assert cli.main(["list", "--json"]) == 0
        entry = next(e for e in json.loads(capsys.readouterr().out) if e["label"] == "ncbi:current")
        assert entry["provenance"]["omnitax"] == omnitax.__version__ and len(entry["provenance"]["files"]) == 6 and entry["link_sources"] == {}

    def test_search_within(self, capsys) -> None:
        assert {r[0] for r in _main(capsys, "search", "e", "--within", "561", "--limit", "50")[1][1:]} == {"561", "562", "564", "999", "83333"}
        assert _main(capsys, "search", "e", "--within", "9606")[1][1:] == []
        # Multi-branch within: comma-separated (whitespace trimmed) and repeated flags
        assert {r[0] for r in _main(capsys, "search", "h", "--within", "2157, 9605", "--limit", "50")[1][1:]} == {"2242", "9605", "9606"}
        assert {r[0] for r in _main(capsys, "search", "h", "--within", "2157", "--within", "9605", "--limit", "50")[1][1:]} == {"2242", "9605", "9606"}
        code, rows, err = _main(capsys, "search", "e", "--within", "561,nope")
        assert code == 1 and rows == [] and "not found: nope" in err
        for blank in ("", ","):
            code, rows, err = _main(capsys, "search", "e", "--within", blank)
            assert code == 1 and rows == [] and "--within needs a node id" in err

    def test_link_sources_on_the_command_line(self, capsys) -> None:
        code, rows, err = _main(capsys, "link", "-t", "multi:t", "GCF_000000002.1", "GCF_000000001.1")
        assert code == 1 and rows[1][:4] == ["GCF_000000001.1", "GCF_000000001.1", "A", "X"] and "ambiguous: GCF_000000002.1 is GCF_000000002.1 [A] at X, GCF_000000002.1 [B] at Y" in err
        assert _main(capsys, "link", "-t", "multi:t", "--source", "B", "--source", "A", "GCF_000000002.1")[1][1][3] == "Y"
        base = ["translate", "-t", "multi:t", "--to", "tgt:t", "--weight", "genome", "--threshold", "0.5", "--details"]
        assert _main(capsys, *base, "--source", "B", "Y")[1][1][2] == "U" and _main(capsys, *base, "Y")[1][1][2] == ""

    def test_lookup_by_id_alias_and_name(self, capsys) -> None:
        code, rows, _ = _main(capsys, "lookup", "562", "12", "Homo sapiens", "e. coli")
        assert code == 0 and rows[0] == ["id", "name", "rank", "parent"]
        assert rows[1:] == [["562", "Escherichia coli", "species", "561"], ["562", "Escherichia coli", "species", "561"], ["9606", "Homo sapiens", "species", "9605"], ["562", "Escherichia coli", "species", "561"]]
        # lookup --within restricts both id and exact-name lookups and disambiguates homonyms
        code, rows, err = _main(capsys, "lookup", "-t", "names:t", "--within", "10,13", "Morus", "14", "2")
        assert code == 1 and [r[0] for r in rows[1:]] == ["10", "14"] and "not found: 2" in err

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

    def test_translate_ranks_exclude_and_formal_are_those_of_python(self, capsys, ncbi_file) -> None:
        gtdb, ncbi = omnitax.open(ncbi_file, "gtdb:232"), omnitax.open(ncbi_file, "ncbi:linked")
        assert ncbi.uninformative  # the shorthand reads the target's own list
        for clade in ("g__Escherichia", "o__Enterobacterales"):
            for options, flags in (
                ({"ranks": omnitax.GTDB_RANKS, "exclude": ncbi.uninformative}, ["--ranks", "gtdb", "--exclude", "uninformative"]),
                ({"ranks": ["genus", "species"], "exclude": ["562", *ncbi.uninformative], "formal": True}, ["--ranks", "genus,species", "--exclude", "562,uninformative", "--formal"]),
                ({"ranks": (), "exclude": ()}, ["--ranks", "none", "--exclude", "none"]),  # the measured default's ladder and exclusion, turned off
                ({}, []),  # the conversion's default, which for gtdb to ncbi is the ladder and the exclusion above
            ):
                _, rows, _ = _main(capsys, "translate", "-t", "gtdb:232", "--to", "ncbi:linked", *flags, clade)
                expected = gtdb.translate(clade, ncbi, **options)
                assert rows[1][2:5] == ([expected.id, expected.name, expected.rank] if expected else ["", "", ""]), (clade, flags)

    def test_translate_answers_every_query_and_reports_the_unknown(self, capsys) -> None:
        code, rows, err = _main(capsys, "translate", "-t", "ncbi:linked", "--to", "gtdb:232", "doesnotexist", "562", "424242", "561")
        assert code == 1 and [r[0] for r in rows[1:]] == ["562", "561"] and rows[1][2] == "s__Escherichia coli"  # the ones after an unknown one are answered
        assert "not found: doesnotexist" in err and "not found: 424242" in err
        assert _main(capsys, "translate", "-t", "ncbi:linked", "--to", "gtdb:232", "562")[0] == 0

    def test_a_key_error_says_what_was_not_found(self, capsys, monkeypatch) -> None:
        def missing(args):
            raise KeyError("999")

        monkeypatch.setattr(cli, "cmd_list", missing)
        code, _, err = _main(capsys, "list")
        assert code == 1 and err == "omnitax: error: not found: 999\n"
        code, _, err = _main(capsys, "lookup", "-t", "nope", "562")  # sentences stay as they are
        assert code == 1 and "no taxonomy 'nope'" in err

    def test_translate_weight_and_cap(self, capsys) -> None:
        base = ["translate", "-t", "src:t", "--to", "dst:t", "--threshold", "0.5"]
        assert _main(capsys, *base, "G")[1][1][2] == "G2"  # leaf is the default
        assert _main(capsys, *base, "--weight", "genome", "G")[1][1][2] == "T1"
        assert _main(capsys, *base, "--weight", "genome", "--cap", "G")[1][1][2:] == ["G2", "G2", "genus"]
        assert _main(capsys, *base, "C2")[1][1][2] == "T7" and _main(capsys, *base, "--cap", "C2")[1][1][2] == "F2"
        assert _main(capsys, *base, "--cap", "--no-cap", "C2")[1][1][2] == "T7"  # --no-cap is off even where the conversion's default is on (here it is off anyway)

    def test_translate_min_informative(self, capsys) -> None:
        base = ["translate", "-t", "absrc:t", "--to", "abdst:t"]
        assert _main(capsys, *base, "Sg1")[1][1][2] == "XF"  # this pair is not measured: plain voting
        assert _main(capsys, *base, "--min-informative", "0.2", "--ranks", "gtdb", "Sg1")[1][1][2] == "AG"
        assert _main(capsys, *base, "--min-informative", "0.31", "--ranks", "gtdb", "Sg1")[1][1][2] == "XF"  # 3 of 10 are informative at the genus
        assert _main(capsys, *base, "--top", "0.9", "Sg1")[0] == 0 and _main(capsys, *base, "--top", "0.9", "--min-informative", "off", "Sg1")[0] == 0
        assert _main(capsys, *base, "--top", "0.9", "--min-informative", "0.2", "Sg1")[0] != 0  # top= has no abstention: an error, not ignored

    def test_search_matches(self, capsys) -> None:
        assert [r[0] for r in _main(capsys, "search", "coli", "--match", "substring")[1][1:]] == ["562", "83333"]
        assert _main(capsys, "search", "zzz")[0] == 1 and _main(capsys, "search", "e. coli", "--match", "exact")[1][1][0] == "562"
        _, rows, _ = _main(capsys, "search", "eubacteria", "--class", "genbank common name")
        assert rows[0][-2:] == ["matched", "class"] and rows[1] == ["2", "Bacteria", "domain", "1", "eubacteria", "genbank common name"]
        assert _main(capsys, "search", "eubacteria", "--class", "name")[0] == 1 and _main(capsys, "search", "x", "--class", "nope")[0] == 1

    def test_genome_and_translate_details(self, capsys) -> None:
        code, rows, _ = _main(capsys, "link", "-t", "ncbi:linked", "GCF_000005845.2", "GCA_000000001", "GCF_999")
        assert code == 1 and rows[1] == ["GCF_000005845.2", "GCF_000005845.2", "gtdb:232", "83333", "Escherichia coli K-12", "no rank", "Escherichia coli str. K-12 substr. MG1655"]
        assert rows[2][1:] == ["GCA_000000001.1", "gtdb:232", "562", "Escherichia coli", "species", "Escherichia coli"]  # the version was left out
        base = ["translate", "-t", "src:t", "--to", "dst:t", "--threshold", "0.5", "--weight", "genome", "--details"]
        code, rows, _ = _main(capsys, *base, "G")
        assert rows[0][-2:] == ["support", "total"] and rows[1] == ["G", "G", "T1", "T1", "species", "8", "11"]

    def test_genome_versions_ambiguity_and_sources(self, capsys) -> None:
        code, rows, err = _main(capsys, "link", "-t", "gen:t", "GCF_000000002", "GCF_000000001", "GCF_000000004.1")
        assert code == 1 and rows[1][:4] == ["GCF_000000002", "GCF_000000002.1", "taxonomy", "B"]
        assert "ambiguous: GCF_000000001 is GCF_000000001.1 [taxonomy] at B, GCF_000000001.2 [taxonomy] at C" in err and "not found: GCF_000000004.1" in err
        code, rows, _ = _main(capsys, "link", "-t", "gen:t", "--gca-gcf", "GCF_000000004.1")
        assert code == 0 and rows[1][:4] == ["GCF_000000004.1", "GCA_000000004.1", "taxonomy", "B"]
        base = ["translate", "-t", "gen:t", "--to", "gen2:t", "--weight", "genome", "--threshold", "0.9", "B"]
        assert _main(capsys, *base)[1][1][2] == "X" and _main(capsys, *base, "--gca-gcf")[1][1][2] == "R2"

    def test_links_of_any_kind_and_translation_via_a_kind(self, capsys) -> None:
        code, rows, err = _main(capsys, "link", "-t", "slv:t", "--kind", "seq", "AB000278", "nope")
        assert code == 1 and rows[0][:3] == ["key", "found", "source"] and rows[1][:4] == ["AB000278", "AB000278.1.1410", "ena:t", "S2"] and "not found: nope" in err
        code, rows, _ = _main(capsys, "link", "-t", "ncbi:current", "--kind", "ncbi", "12")  # a merged id; the taxonomy's own ids are links without a source
        assert code == 0 and rows[1][:4] == ["12", "12", "identity", "562"]
        assert _main(capsys, "link", "-t", "slv:t", "AB000278")[0] == 1  # genome is the kind of `genome`
        assert _main(capsys, "translate", "-t", "ott:t", "--to", "ncbi:current", "O2")[1][1][2] == "561"
        assert _main(capsys, "translate", "-t", "ott:t", "--to", "ncbi:current", "--via", "ncbi", "O2")[1][1][2] == "561"
        code, _, err = _main(capsys, "translate", "-t", "ott:t", "--to", "ncbi:current", "--via", "genome", "O2")
        assert code == 1 and "share no links of kind genome" in err

    def test_a_named_taxonomy_that_is_not_there(self, capsys) -> None:
        code, _, err = _main(capsys, "lookup", "-t", "silva", "562")
        assert code == 1 and "no taxonomy 'silva'" in err

    def test_several_taxonomies_need_a_name(self, capsys, monkeypatch) -> None:
        monkeypatch.delenv("OMNITAX_TAXONOMY")
        code, _, err = _main(capsys, "lookup", "562")
        assert code == 1 and "several taxonomies" in err

    def test_an_unreachable_server_is_an_error(self, tmp_path, capsys) -> None:
        code, _, err = _main(capsys, "lookup", "--socket", str(tmp_path / "none.sock"), "562")
        assert code == 1 and "cannot talk to omnitax" in err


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
    """``omnitax serve`` on a Unix socket and on TCP at once."""
    directory = tmp_path_factory.mktemp("serve")
    socket_path, port = directory / "omnitax.sock", _free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "omnitax", "serve", str(ncbi_file), "--socket", str(socket_path), "--tcp", f"127.0.0.1:{port}",
         "--log-level", "warning"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        _wait_for(lambda: _connectable(socket.AF_UNIX, str(socket_path)), process, "the socket")
        _wait_for(lambda: _connectable(socket.AF_INET, ("127.0.0.1", port)), process, "the port")
        yield {"socket": socket_path, "port": port}
    finally:
        process.terminate()
        process.wait(timeout=20)


class TestServe:
    def test_socket_and_tcp_answer_like_the_file(self, server, ncbi_file) -> None:
        url = f"http://127.0.0.1:{server['port']}"
        with omnitax.open(ncbi_file, "ncbi:current") as local:
            for tax in (omnitax.connect(socket=server["socket"], taxonomy="ncbi:current"), omnitax.connect(url=url, taxonomy="ncbi:current")):
                with tax:
                    assert (tax.kind, tax.version) == ("ncbi", "current")
                    assert [t.id for t in tax["562"].lineage()] == [t.id for t in local["562"].lineage()] == ["1", "2", "561", "562"]
                    assert tax.search("escherichia colli", match="fuzzy")[0].id == "562"
                    assert tax.consensus({"562": 6, "564": 4}, 0.5).id == "562" and tax["562"].names == local["562"].names
                    assert tax.subset(["562"]).stats()["nodes"] == 4  # rows() over the wire

    def test_the_taxonomy_falls_back_to_the_environment_for_every_backend(self, server, ncbi_file, monkeypatch) -> None:
        monkeypatch.setenv("OMNITAX_TAXONOMY", "ncbi:linked")
        monkeypatch.delenv("OMNITAX_DB", raising=False)
        monkeypatch.delenv("OMNITAX_URL", raising=False)
        monkeypatch.delenv("OMNITAX_SOCKET", raising=False)
        monkeypatch.setattr("omnitax.api.default_socket_path", lambda: server["socket"])
        where = [{"db": ncbi_file}, {"socket": server["socket"]}, {"url": f"http://127.0.0.1:{server['port']}"}, {}]  # {}: the default socket
        for address in where:
            with omnitax.connect(**address) as tax:
                assert (tax.kind, tax.version) == ("ncbi", "linked"), address
            with omnitax.connect(taxonomy="ncbi:current", **address) as tax:  # a name given wins
                assert tax.version == "current", address

    def test_translate_between_two_taxonomies_of_one_server(self, server) -> None:
        with omnitax.connect(socket=server["socket"], taxonomy="gtdb") as gtdb, omnitax.connect(socket=server["socket"], taxonomy="ncbi:linked") as ncbi:
            assert gtdb.translate("g__Escherichia", ncbi).id == "561"
            assert ncbi.translate("562", gtdb).id == "s__Escherichia coli"

    def test_the_socket_is_private_to_user_and_group(self, server) -> None:
        assert (server["socket"].stat().st_mode & 0o777) == 0o660

    def test_tcp_socket_sets_nodelay_for_kept_alive_requests(self, server) -> None:
        from omnitax._serve import _bind

        with _bind(socket.AF_INET, ("127.0.0.1", 0)) as sock:
            assert sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY) == 1
        # Ten kept-alive requests without TCP_NODELAY would pay >= 9 * 40 ms = 360 ms of delayed ACKs
        url = f"http://127.0.0.1:{server['port']}"
        with omnitax.connect(url=url, taxonomy="ncbi:current") as tax:
            tax.search("escherichia", within="2")  # warm up connection
            t0 = time.monotonic()
            for _ in range(10):
                assert tax.search("escherichia", within="2")[0].id == "561"
            assert (time.monotonic() - t0) < 0.32

    def test_cli_against_the_server(self, server, capsys) -> None:
        _, rows, _ = _main(capsys, "lookup", "--socket", str(server["socket"]), "-t", "ncbi:current", "562")
        assert rows[1] == ["562", "Escherichia coli", "species", "561"]
        _, rows, _ = _main(capsys, "list", "--socket", str(server["socket"]))
        assert "gtdb:232" in [r[0] for r in rows]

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


class TestFileErrors:
    def test_a_directory_or_a_file_that_is_not_ours_is_a_clear_error(self, tmp_path, capsys) -> None:
        text = tmp_path / "notes.txt"
        text.write_text("not a database\n")
        code, _, err = _main(capsys, "list", "--db", str(tmp_path))
        assert code == 1 and f"{tmp_path} is not a file" in err and "disk I/O" not in err
        code, _, err = _main(capsys, "list", "--db", str(text))
        assert code == 1 and "is not an omnitax file" in err
        code, _, err = _main(capsys, "lookup", "--db", str(tmp_path / "missing.sqlite"), "562")
        assert code == 1 and "not found" in err
        code, _, err = _main(capsys, "build", "-o", str(tmp_path), "-q", "gtdb:232", "--file", f"gtdb={DATA / 'gtdb' / 'bac120_taxonomy_r232.tsv'}")
        assert code == 1 and "is a directory" in err

    def test_a_file_given_as_an_argument_is_hinted_as_db(self, tmp_path, capsys) -> None:
        out = tmp_path / "t.sqlite"
        assert _main(capsys, "build", "-o", str(out), "-q", f"--file=ncbi={DATA / 'ncbi'}", "ncbi:current")[0] == 0
        with pytest.raises(SystemExit) as raised:
            cli.main(["list", str(out)])
        assert raised.value.code == 2 and f"did you mean --db {out}?" in capsys.readouterr().err
        with pytest.raises(SystemExit):
            cli.main(["list", "nonsense"])
        assert "did you mean" not in capsys.readouterr().err  # only for a file that exists

    def test_translate_help_does_not_hard_code_what_depends_on_the_conversion(self, capsys) -> None:
        with pytest.raises(SystemExit):
            cli.main(["translate", "--help"])
        out = " ".join(capsys.readouterr().out.split())
        for option in ("--threshold", "--min-informative", "--cap", "--ranks", "--exclude"):
            text = out.split("options:", 1)[1].split(f" {option}", 1)[1]
            text = text.split(" --", 1)[0] if option != "--cap" else text.split(" --ranks", 1)[0]  # up to the next option
            assert "the conversion's default" in text and not any(w in text for w in ("0.9", "0.2", "0.8", "gtdb to"))
        with pytest.raises(SystemExit):
            cli.main(["build", "--help"])
        assert "+aliases:VERSION" in " ".join(capsys.readouterr().out.split())

    def test_help_leads_with_db_and_says_it_reads_a_local_file(self, capsys) -> None:
        for command in ("list", "lookup", "translate", "export-taxdump", "annotate"):
            with pytest.raises(SystemExit):
                cli.main([command, "--help"])
            out = capsys.readouterr().out
            usage = out.split("\n\n")[0]
            assert usage.index("--db FILE") < min(usage.index(o) for o in ("--socket", "--url", "-t NAME")) and "no server needed" in out
