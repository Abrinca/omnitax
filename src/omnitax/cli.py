"""The ``omnitax`` command line: ``build``, ``list``, ``lookup``, ``lineage``, ``search``, ``translate``, ``link``,
``annotate``, ``export-taxdump`` and ``serve``.  Output is tab-separated with a header line."""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import sqlite3
import sys
from collections import defaultdict
from collections.abc import Sequence
from itertools import chain
from typing import Literal

from . import GTDB_RANKS, Taxon, Taxonomy, __version__, api
from .annotate import BY, COLUMNS, column_names
from .client import ClientError
from .core import WEIGHTS
from .paths import check_socket_path, default_socket_path, parse_tcp
from .store import GENOME, MATCHES

PROG = "omnitax"
LOG_LEVELS = ["critical", "error", "warning", "info", "debug"]


def _header(text: str) -> tuple[str, str]:
    name, colon, value = text.partition(":")
    if not colon or not name.strip() or not name.strip().isascii() or not all(c.isalnum() or c in "!#$%&'*+-.^_`|~" for c in name.strip()):
        raise argparse.ArgumentTypeError("a header is given as 'Name: value'")  # the text is not echoed: it may hold a secret
    return name.strip(), value.strip()


def _share(text: str) -> float | Literal[False]:
    """A share, or ``off`` (``False``)."""
    return False if text.lower() in ("off", "none") else float(text)


def _address_options(parser: argparse.ArgumentParser) -> None:
    where = parser.add_argument_group("where the taxonomies are [default: $OMNITAX_DB, $OMNITAX_URL, $OMNITAX_SOCKET, the default socket]")
    one = where.add_mutually_exclusive_group()
    one.add_argument("--db", metavar="FILE", help="a taxonomy file on this machine, as made by `omnitax build`: read directly, no server needed")
    one.add_argument("--socket", metavar="PATH", help="Unix socket of a server")
    one.add_argument("--tcp", metavar="HOST:PORT", help="address of a server")
    one.add_argument("--url", metavar="URL", help="base URL of a server, http:// or https://, with an optional path prefix")
    where.add_argument("-t", "--taxonomy", metavar="NAME", help="kind or kind:version, e.g. ncbi or gtdb:232 [default: $OMNITAX_TAXONOMY, or the only one]")
    where.add_argument("--overlay", metavar="FILE", help="mount an overlay SQLite or JSON file live over --db (the base file is untouched)")
    where.add_argument("--timeout", type=float, metavar="SECONDS", help="read timeout [default: none]")
    where.add_argument("--path-prefix", default="", metavar="PATH", help="the path the server's routes are mounted under, e.g. /taxonomy (after the path of --url)")
    where.add_argument("--header", action="append", type=_header, default=[], metavar="'NAME: VALUE'", help="send this header with every request to a server (repeatable)")
    where.add_argument("--retries", type=int, default=0, metavar="N", help="retry up to N times on 429 or 503, after Retry-After (at most 30 s) [0]")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=PROG, description="Taxonomies (NCBI, GTDB, SILVA, ...) in one SQLite file, a small server and a Python library.")
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="add taxonomies to a SQLite file", description="Each SPEC is kind[:version][+assemblies][+gtdb:VERSION][+aliases:VERSION]: ncbi, gtdb:232, silva:ssu_138.2, greengenes, ott, custom:NAME. "
        "'ncbi+assemblies' adds NCBI's assembly summaries as genomes, 'ncbi+gtdb:232' the NCBI taxids of GTDB 232's genomes, so the two translate; 'gtdb:214.1+representatives' keeps only the species-representative genomes; 'gtdb:232+aliases:226' (repeatable) adds aliases for the names of GTDB 226 that 232 no longer has, derived from the genomes both classify. A taxonomy already in the file is replaced.")
    build.add_argument("specs", nargs="+", metavar="SPEC")
    build.add_argument("-o", "--output", required=True, metavar="FILE", help="the SQLite file (created if it does not exist)")
    build.add_argument("--file", action="append", default=[], metavar="KIND=PATH", help="use a local file instead of downloading (repeatable; KIND is a kind, or gtdb-links for the GTDB metadata)")
    build.add_argument("--source-url", action="append", default=[], metavar="KIND=URL", help="download from this URL instead of the default (repeatable; KIND is a kind, or gtdb-links for the GTDB metadata)")
    build.add_argument("--cache-dir", metavar="DIR", help="keep downloads here and reuse them [default: temporary]")
    build.add_argument("--overlay", action="append", default=[], metavar="FILE", help="apply an overlay (an overlay SQLite or JSON file) to every SPEC, in the order given (repeatable); checked before anything is written")
    build.add_argument("--no-fuzzy", action="store_true", help="skip the trigram index: fuzzy and substring search (about 5%% of an NCBI file)")
    build.add_argument("--columns", default="id,parent,rank,name", help="custom: the columns of the file [id,parent,rank,name]")
    build.add_argument("--sep", default="\t", help="custom: the column separator [tab]")
    build.add_argument("--custom-header", action="store_true", help="custom: the file has a header line")
    build.add_argument("-q", "--quiet", action="store_true", help="no progress, only warnings")
    build.add_argument("--log-level", default="info", choices=LOG_LEVELS, help="[info]; debug names examples of links the sources disagree on")

    for name, text in (("list", "list the taxonomies"), ("lookup", "taxa by id or exact name"), ("lineage", "lineages of taxa"), ("search", "taxa by the start of a name"), ("translate", "a taxon in another taxonomy, through shared genomes"), ("link", "a taxon by link: a genome accession (default), a sequence accession, or an id of another taxonomy")):
        command = sub.add_parser(name, help=text, description=text[0].upper() + text[1:] + ".")
        _address_options(command)  # first, so that --db FILE leads the usage
        if name == "list":
            command.add_argument("--json", action="store_true", help="the full entries as JSON, with the provenance of every source file (URL or path, size, sha256, whether it matched the publisher's checksum)")
        if name in ("lookup", "lineage", "translate", "link"):
            command.add_argument("queries", nargs="+", metavar={"lookup": "ID_OR_NAME", "link": "KEY"}.get(name, "ID"))
        if name == "lookup":
            command.add_argument("--within", action="append", metavar="ID,...", help="look only at these nodes and below (comma separated, repeatable)")
        if name == "link":
            command.add_argument("--kind", default=GENOME, metavar="KIND", help="what the keys are: genome (assembly accessions), seq (sequence accessions, with or without a region ACC.start.stop), or the kind of a taxonomy (ncbi: its ids) [genome]")
        if name == "search":
            command.add_argument("text", metavar="TEXT")
            command.add_argument("--match", choices=MATCHES, default="prefix", help="exact: the whole name; prefix: names that start with TEXT, or a word of them does; substring: that contain it; fuzzy: that resemble it [prefix]")
            command.add_argument("--rank", metavar="RANK")
            command.add_argument("--within", action="append", metavar="ID,...", help="look only at these nodes and below (comma separated, repeatable)")
            command.add_argument("--class", dest="name_class", action="append", metavar="CLASS", help="look only in names of this class (name is the scientific one; repeatable) [all, authorities only for exact]")
            command.add_argument("--limit", type=int, default=10, metavar="N")
        if name == "lineage":
            command.add_argument("--standard", action="store_true", help="one line per standard rank (domain ... species) instead")
        if name == "translate":
            command.add_argument("--to", required=True, metavar="NAME", help="the taxonomy to translate into, in the same file or server")
            command.add_argument("--weight", choices=WEIGHTS, default="leaf", help="leaf: every leaf of the source votes once, splitting its vote among its genomes; genome: every genome votes [leaf]")
            command.add_argument("--details", action="store_true", help="add the weight behind the answer (support) and the weight that voted (total)")
            command.add_argument("--cap", action=argparse.BooleanOptionalAction, default=None, help="never answer finer than the source node (compared on standard ranks); --no-cap: turn it off [the conversion's default]")
            command.add_argument("--ranks", type=_ranks, metavar="RANK,...|gtdb|none", help="lift the answer to the closest of these ranks (and, with abstention, lift the votes to them); gtdb: domain,phylum,...,species; none: no lift [the conversion's default]")
            command.add_argument("--exclude", action="append", metavar="ID,...|uninformative|none", help="ids of the taxonomy translated into whose members do not vote (comma separated, repeatable); uninformative: that taxonomy's own list (NCBI: unclassified, other, environmental samples); none: exclude nothing [the conversion's default]")
            command.add_argument("--formal", action="store_true", help="skip informally named species when lifting the answer")
            command.add_argument("--threshold", type=float, default=None, help="the deepest node holding more than this share of the genomes [the conversion's default]")
            command.add_argument("--top", type=float, metavar="SHARE", help="instead: the LCA of the most common nodes covering this share")
            command.add_argument("--min-informative", type=_share, default=None, metavar="SHARE|off", help="votes above a node abstain there (informal species count as their family, ...) if at least this share of the weight does not abstain; off: every vote counts [the conversion's default]")
        if name in ("translate", "link"):
            command.add_argument("--gca-gcf", action="store_true", help="GCA_ and GCF_ accessions of one number are one genome [two]")
            command.add_argument("--source", action="append", metavar="LABEL", help="use only the links of this source; repeat for several, best first [all; they must agree]")
        if name == "translate":
            command.add_argument("--via", action="append", metavar="KIND", help="go through links of this kind only (genome, seq, ncbi, ...); repeat for several [every kind the two taxonomies share]")
            command.add_argument("--to-source", action="append", metavar="LABEL", help="as --source, for the taxonomy translated into")
            command.add_argument("--to-overlay", metavar="FILE", help="as --overlay, for the taxonomy translated into")

    diff = sub.add_parser("diff", help="what changed between two versions of a taxonomy", description="Compares two versions of one taxonomy (-t OLD, and NEW) and writes one line per change: new, deleted, merged and reused ids, renamed nodes, rank and parent changes.")
    _address_options(diff)
    diff.add_argument("new", metavar="NEW", help="the newer version, e.g. ncbi:2026-11-26 (-t is the older)")
    diff.add_argument("--new-db", metavar="FILE", help="the file of NEW, when it is not where -t is")
    diff.add_argument("--summary", action="store_true", help="only how many of each change")

    export = sub.add_parser("export-taxdump", help="write a taxonomy as NCBI-style taxdump files", description="Writes nodes.dmp, names.dmp, merged.dmp, delnodes.dmp and taxid.map (link key to taxid) of one taxonomy into DIRECTORY, for Kraken2, KMCP, ganon or TaxonKit. Ids that are numbers (NCBI) stay; others are made as TaxonKit's create-taxdump makes them (the ids of gtdb-taxdump).")
    _address_options(export)
    export.add_argument("directory", metavar="DIRECTORY")
    export.add_argument("--ids", choices=("auto", "keep", "hash"), default="auto", help="auto: keep ids that are all numbers, else hash them as TaxonKit does [auto]")
    export.add_argument("--genome-nodes", action=argparse.BooleanOptionalAction, default=None, help="make the genomes no-rank nodes under their species, named by assembly number, as gtdb-taxdump does [for GTDB]")
    export.add_argument("--kind", default=GENOME, metavar="KIND", help="the kind of link keys in taxid.map: genome, seq, ... [genome]")
    export.add_argument("--source", action="append", metavar="LABEL", help="only the links of this source in taxid.map; repeat for several [all of the kind]")
    export.add_argument("--rank", action="append", default=[], metavar="FROM=TO", help="write a rank under another name, e.g. domain=superkingdom (hashed ids write that one anyway); repeatable")

    annotate = sub.add_parser("annotate", help="add taxa to the rows of a table", description="Reads a delimited table (FILE or standard input), takes the taxa named by one of its columns, appends columns about them (the lineage, a rank, ...) and writes the table (standard output, or -o).")
    _address_options(annotate)
    annotate.add_argument("file", nargs="?", metavar="FILE", help="the table [default: standard input]")
    annotate.add_argument("--column", default="1", metavar="NAME|N", help="the column with the taxa: its header name, or its number from 1 [1]")
    annotate.add_argument("--by", choices=BY, default="id", help="what the column holds: id (merged ids work), name (exact; homonyms are ambiguous), link (keys of --kind: genome accessions, ...) [id]")
    annotate.add_argument("--add", default="id,name,rank", metavar="COLUMNS", help=f"columns to append, comma separated: {', '.join(COLUMNS)}, or a rank of the taxonomy such as genus or species [id,name,rank]")
    annotate.add_argument("--fill", action="store_true", help="in lineage_string, fill an empty rank before the last named one with unclassified NAME RANK (NAME of the nearest named rank above), as TaxonKit reformat -F -T; ranks after the last named one stay empty")
    annotate.add_argument("--sep", metavar="CHAR", help="the delimiter of the table (also of the output) [a tab if the first line has one, else a comma]; tab spelled \\t works")
    annotate.add_argument("--prefix", metavar="TEXT", help="put TEXT before the added column names [none; but omnitax_ before a name the table already has]")
    annotate.add_argument("--no-header", action="store_true", help="the first line is data")
    annotate.add_argument("--ambiguous", choices=("empty", "first"), default="empty", help="a name of several taxa, or a key of several links: leave empty, or take the best [empty]")
    annotate.add_argument("--within", action="append", metavar="ID,...", help="for --by name: look only at these nodes and below (comma separated, repeatable)")
    annotate.add_argument("--kind", default=GENOME, metavar="KIND", help="for --by link: what the keys are (genome, seq, ncbi, ...) [genome]")
    annotate.add_argument("--gca-gcf", action="store_true", help="for --by link, genomes: GCA_ and GCF_ accessions of one number are one genome")
    annotate.add_argument("--source", action="append", metavar="LABEL", help="for --by link: use only this link source; repeat for several, best first")
    annotate.add_argument("-o", "--output", metavar="FILE", help="[default: standard output]")

    serve = sub.add_parser("serve", help="serve a taxonomy file over HTTP (needs the 'server' extra)", description="Serve every taxonomy of FILE on a Unix socket (the default, or --socket), on --tcp HOST:PORT, or on both.")
    serve.add_argument("file", nargs="?", metavar="FILE", help="[default: $OMNITAX_DB]")
    serve.add_argument("--socket", metavar="PATH", help="[default, without --tcp: $XDG_RUNTIME_DIR/omnitax.sock]")
    serve.add_argument("--tcp", metavar="HOST:PORT", help="also (or only) listen on TCP")
    serve.add_argument("--overlay", action="append", default=[], metavar="TAXONOMY=FILE", help="mount an overlay SQLite file live over TAXONOMY (kind or kind:version; repeatable)")
    serve.add_argument("--no-export", action="store_true", help="refuse to stream whole taxonomies (the rows endpoints)")
    serve.add_argument("--log-level", default="info", choices=LOG_LEVELS)

    ov = sub.add_parser("overlay", help="export, import, check or materialise an overlay SQLite database", description="Manage overlay SQLite files: export only the overlay to JSON, import JSON into an overlay SQLite file, validate an overlay against a base taxonomy, or materialise an overlay into a flat taxonomy file.")
    ov_sub = ov.add_subparsers(dest="overlay_command", required=True)

    ov_export = ov_sub.add_parser("export", help="export only the overlay to JSON")
    ov_export.add_argument("source", metavar="OVERLAY", help="an overlay SQLite file")
    ov_export.add_argument("-o", "--output", metavar="FILE", help="write JSON to FILE [default: standard output]")

    ov_import = ov_sub.add_parser("import", help="import a JSON overlay file into an overlay SQLite file")
    ov_import.add_argument("source", metavar="JSON_FILE", help="the JSON overlay file to import")
    ov_import.add_argument("-o", "--output", required=True, metavar="OVERLAY_DB", help="the overlay SQLite file to write")
    ov_import.add_argument("--db", metavar="FILE", help="validate the overlay against this base taxonomy file before writing")
    ov_import.add_argument("-t", "--taxonomy", metavar="NAME", help="taxonomy inside --db (kind or kind:version)")

    ov_check = ov_sub.add_parser("check", help="validate an overlay against a base taxonomy file")
    ov_check.add_argument("source", metavar="OVERLAY", help="an overlay SQLite or JSON file")
    ov_check.add_argument("--db", required=True, metavar="FILE", help="the base taxonomy SQLite file")
    ov_check.add_argument("-t", "--taxonomy", metavar="NAME", help="taxonomy inside --db (kind or kind:version)")

    ov_mat = ov_sub.add_parser("materialize", help="materialise an overlay onto a base taxonomy and atomically hot-swap the output file")
    ov_mat.add_argument("source", metavar="OVERLAY", help="an overlay SQLite or JSON file")
    ov_mat.add_argument("--db", required=True, metavar="FILE", help="the base taxonomy SQLite file (untouched unless equal to -o)")
    ov_mat.add_argument("-t", "--taxonomy", metavar="NAME", help="taxonomy inside --db (kind or kind:version)")
    ov_mat.add_argument("-o", "--output", required=True, metavar="FILE", help="the output SQLite file to write and atomically replace")
    ov_mat.add_argument("--no-fuzzy", action="store_true", help="skip the trigram index (no fuzzy or substring search)")
    ov_mat.add_argument("-q", "--quiet", action="store_true", help="no progress, only warnings")
    ov_mat.add_argument("--log-level", default="info", choices=LOG_LEVELS)
    return parser


# -- commands -----------------------------------------------------------------


def _say(message: str) -> None:
    print(f"{PROG}: {message}", file=sys.stderr)


def _log_to_stderr(level: str) -> logging.Logger:
    """Where the library's ``omnitax`` logger goes when the command line runs it."""
    logger = logging.getLogger("omnitax")
    for old in [h for h in logger.handlers if getattr(h, "from_cli", False)]:  # ours from an earlier run in this process: its stderr may be gone
        logger.removeHandler(old)
    handler = logging.StreamHandler(sys.stderr)
    handler.from_cli = True  # type: ignore[attr-defined]
    handler.setFormatter(logging.Formatter(f"{PROG}: %(message)s"))
    logger.addHandler(handler)
    logger.propagate = False
    logger.setLevel(level.upper())
    return logger


def _row(*fields: object) -> None:
    print("\t".join("" if f is None else str(f) for f in fields))


def _kind_values(entries: Sequence[str], option: str, kinds: set[str]) -> dict[str, list[str]]:
    """``KIND=VALUE`` of ``--file`` or ``--source-url`` by kind; one without a kind, or of a kind that is not among the specs built, is an error
    (it would be ignored and the default downloaded instead)."""
    found: dict[str, list[str]] = defaultdict(list)
    for entry in entries:
        kind, equals, value = entry.partition("=")
        if not equals or not value or " " in kind or "/" in kind:
            raise ValueError(f"{option} {entry!r}: give KIND=VALUE, KIND being one of {', '.join(sorted(kinds))}")
        if kind not in kinds:
            raise ValueError(f"{option} {entry!r}: no spec of kind {kind!r} is built (the kinds of the specs: {', '.join(sorted(kinds))})")
        found[kind].append(value)
    return found


def cmd_build(args: argparse.Namespace) -> int:
    from . import loaders
    from ._download import ProgressPrinter

    parsed = [loaders.parse_spec(spec) for spec in args.specs]
    kinds = {kind for kind, _, _ in parsed}
    linked = any("gtdb_links" in options for _, _, options in parsed)
    files = _kind_values(args.file, "--file", kinds | ({"gtdb-links"} if linked else set()))
    urls = _kind_values(args.source_url, "--source-url", kinds | ({"gtdb-links"} if linked else set()))
    if both := sorted(files.keys() & urls.keys()):
        raise ValueError(f"{', '.join(both)}: give --file or --source-url, not both")
    log = _log_to_stderr("warning" if args.quiet else args.log_level)
    loaders.check_specs(args.specs, own=files.keys() | urls.keys())  # before anything is downloaded
    progress = None if args.quiet else ProgressPrinter(sys.stderr)
    for spec in args.specs:
        kind, version, options = loaders.parse_spec(spec)
        if kind == "custom":
            options |= {"columns": args.columns.split(","), "sep": args.sep, "header": args.custom_header}
        log.info(spec)
        loaders.load(kind, version, files.get(kind), urls=urls.get(kind), cache_dir=args.cache_dir, progress=progress, link_files=files.get("gtdb-links", ()), link_urls=urls.get("gtdb-links", ()), overlay=args.overlay or None, path=args.output, fuzzy=not args.no_fuzzy, **options).close()
    return 0


def _connect(args: argparse.Namespace, taxonomy: str | None = None, *, overlay: str | None = None) -> Taxonomy:
    return api.connect(
        url=args.url or args.tcp, socket=args.socket, db=args.db,
        taxonomy=taxonomy or args.taxonomy,
        overlay=args.overlay if overlay is None and taxonomy is None else overlay,
        timeout=args.timeout, retries=args.retries, headers=dict(args.header), prefix=args.path_prefix,
    )


def cmd_list(args: argparse.Namespace) -> int:
    kind, where = api.resolve_address(args.url or args.tcp, args.socket, args.db)
    if kind == "db":
        if args.overlay:
            with api.open(where, args.taxonomy, overlay=args.overlay) as tax:
                label = f"{tax.kind}:{tax.version}" if tax.version else tax.kind
                base_entries = api.taxonomies(where)
                entries = []
                for e in base_entries:
                    if e["label"] == label:
                        ranks = dict(tax.store.ranks)
                        name_classes = dict(tax.store.name_classes)
                        sources = {lbl: {"kind": s.kind, "links": s.links, "provenance": dict(s.provenance)} for lbl, s in tax.link_sources.items()}
                        entries.append({
                            **e,
                            "nodes": sum(ranks.values()),
                            "names": sum(name_classes.values()),
                            "links": sum(s["links"] for s in sources.values()),
                            "ranks": ranks,
                            "name_classes": name_classes,
                            "link_sources": sources,
                            "provenance": tax.provenance,
                        })
                    else:
                        entries.append(e)
        else:
            entries = api.taxonomies(where)
    else:
        if args.overlay:
            raise ValueError("--overlay is only supported with --db")
        client = api.client_for(kind, where, timeout=args.timeout, retries=args.retries, headers=dict(args.header), prefix=args.path_prefix)
        with client:
            entries = client.get("taxonomies")["taxonomies"]
    if args.json:
        print(json.dumps(entries, indent=2))
        return 0
    _row("taxonomy", "nodes", "names", "aliases", "links", "link_sources", "fuzzy", "built", "omnitax", "files")
    for e in entries:
        sources = ",".join(f"{label}={g['links']}" for label, g in e["link_sources"].items())
        files = e["provenance"].get("files", ())
        _row(e["label"], e["nodes"], e["names"], e["aliases"], e["links"], sources, str(e["fuzzy"]).lower(), e["built"], e["provenance"].get("omnitax"), len(files))
    return 0


def _taxon_row(taxon: Taxon, *front: object, back: tuple = ()) -> None:
    _row(*front, taxon.id, taxon.name, taxon.rank, taxon.parent_id, *back)


def _within_arg(entries: Sequence[str] | None) -> list[str] | None:
    if not entries:
        return None
    out: list[str] = []
    for item in entries:
        parts = [p.strip() for p in item.split(",") if p.strip()]
        if not parts:
            raise ValueError("--within needs a node id")
        out.extend(parts)
    return out


def cmd_lookup(args: argparse.Namespace) -> int:
    missing = 0
    within = _within_arg(args.within)
    with _connect(args) as tax:
        if within is None:
            by_id, by_name = tax.many(args.queries), tax.lookup(args.queries)
        else:
            combined = tax.many([*within, *args.queries])  # one /nodes batch for within + id queries
            scope_taxa, by_id = combined[: len(within)], combined[len(within) :]
            for raw, resolved in zip(within, scope_taxa, strict=True):
                if resolved is None:
                    raise KeyError(raw)
            allowed = {t.id for t in scope_taxa if t is not None}
            by_name = tax._lookup_scoped(args.queries, list(allowed))
            distinct = list(dict.fromkeys(t.id for t in by_id if t is not None))
            chains = tax.store.ancestors(distinct, attrs=False) if distinct else {}
            by_id = [t if t is not None and any(r.id in allowed for r in chains.get(t.id, ())) else None for t in by_id]
        _row("id", "name", "rank", "parent")
        for query, taxon in zip(args.queries, by_id):
            found = taxon or next(iter(by_name.get(query, ())), None)
            if found is None:
                _say(f"not found: {query}")
                missing += 1
            else:
                if taxon is not None and taxon.id != query:
                    _say(f"merged: {query} is now {taxon.id}")
                _taxon_row(found)
    return 1 if missing else 0


def cmd_lineage(args: argparse.Namespace) -> int:
    missing = 0
    with _connect(args) as tax:
        _row("query", "id", "name", "rank")
        taxa, lineages = tax.many(args.queries), tax.lineages(args.queries, GTDB_RANKS if args.standard else None)  # two batched calls
        for query, taxon, lineage in zip(args.queries, taxa, lineages):
            if taxon is None:
                _say(f"not found: {query}")
                missing += 1
                continue
            if taxon.id != query:
                _say(f"merged: {query} is now {taxon.id}")
            for step in lineage or ():
                _row(query, *((step.id, step.name, step.rank) if step else (None, None, None)))
    return 1 if missing else 0


def cmd_search(args: argparse.Namespace) -> int:
    with _connect(args) as tax:
        hits = tax.search(args.text, rank=args.rank, match=args.match, limit=args.limit, classes=args.name_class, within=_within_arg(args.within), details=True)
        _row("id", "name", "rank", "parent", "matched", "class")
        for hit in hits:
            _taxon_row(hit.taxon, back=(hit.name, hit.name_class))
    return 0 if hits else 1


def cmd_link(args: argparse.Namespace) -> int:
    """``link``: keys of any ``--kind`` (genome accessions by default)."""
    from .core import Linked

    with _connect(args) as tax:
        found = tax.links(args.queries, args.kind, gca_gcf=args.gca_gcf, sources=args.source)
        _row("key", "found", "source", "id", "name", "rank", "link_name")
        for query in args.queries:
            match found.get(query):
                case Linked(key, taxon, name, source):
                    _row(query, key, source, taxon.id, taxon.name, taxon.rank, name)
                case [*links]:
                    _say(f"ambiguous: {query} is " + ", ".join(f"{g.key} [{g.source}] at {g.node}" for g in links))
                case _:
                    _say(f"not found: {query}")
    return 0 if all(isinstance(found.get(q), Linked) for q in args.queries) else 1


def cmd_diff(args: argparse.Namespace) -> int:
    from collections import Counter

    from . import diff

    with contextlib.ExitStack() as stack:
        old = stack.enter_context(_connect(args))
        new = stack.enter_context(api.open(args.new_db, args.new) if args.new_db else _connect(args, args.new))
        changes = old.diff(new)  # refuses (different kinds, an old server) before anything is written
        if args.summary:
            counts = Counter(c.change for c in changes)
            _row("change", "count")
            for change in diff.CHANGES:
                _row(change, counts[change])
        else:
            _row(*diff.COLUMNS)
            for change in changes:
                _row(*change.row())
    return 0


def cmd_export_taxdump(args: argparse.Namespace) -> int:
    _log_to_stderr("info")
    renames = dict(r.split("=", 1) for r in args.rank if "=" in r)
    if len(renames) != len(args.rank):
        raise ValueError("--rank is given as FROM=TO, e.g. domain=superkingdom")
    with _connect(args) as tax:
        tax.write_taxdump(args.directory, ids=args.ids, genome_nodes=args.genome_nodes, kind=args.kind, sources=args.source, rank_names=renames or None)  # logs what it wrote
    return 0


def cmd_annotate(args: argparse.Namespace) -> int:
    import csv

    from .annotate import annotate, check

    _log_to_stderr("info")
    add = [c.strip() for c in args.add.split(",") if c.strip()]
    name = args.file if args.file and args.file != "-" else "standard input"
    with contextlib.ExitStack() as stack:
        source = stack.enter_context(open(args.file, newline="", encoding="utf-8")) if name != "standard input" else sys.stdin
        try:
            lines = iter(source)
            first = next(lines, None)
            if first is None:
                return 0
            sep = args.sep.replace("\\t", "\t") if args.sep else "\t" if "\t" in first else ","
            rows = csv.reader(chain([first], lines), delimiter=sep)
            header = None if args.no_header else next(rows)
            column = _column(args.column, header)
            within = _within_arg(args.within)
            tax = stack.enter_context(_connect(args))
            scope = check(tax, args.by, add, args.ambiguous, within)  # before anything is written
            example = header if header is not None else next(rows, None)  # a column that the table does not have gives nothing but empty cells
            if example is not None and column >= len(example):
                raise ValueError(f"column {column + 1} does not exist: the {'header' if header is not None else 'first row'} of {name} has {len(example)}")
            if header is None and example is not None:
                rows = chain([example], rows)
            out = stack.enter_context(open(args.output, "w", newline="")) if args.output else sys.stdout
            writer = csv.writer(out, delimiter=sep, lineterminator="\n")
            if header is not None:
                writer.writerow([*header, *column_names(header, add, args.prefix)])
            writer.writerows(annotate(tax, rows, column, args.by, add, ambiguous=args.ambiguous, sources=args.source, gca_gcf=args.gca_gcf, kind=args.kind, fill=args.fill, within=within, _checked_scope=(scope,)))
        except UnicodeDecodeError as error:
            raise ValueError(f"{name} is not UTF-8 text: {error}") from error
    return 0


def _column(spec: str, header: list[str] | None) -> int:
    """The index of the column ``spec`` names: a header name, else a number from 1."""
    if header is not None and spec in header:
        return header.index(spec)
    if spec.isascii() and spec.isdigit() and int(spec) >= 1:
        return int(spec) - 1
    raise ValueError(f"no column {spec!r}" + (f" (the header has {', '.join(header)})" if header else " (without a header give its number from 1)"))


def _ranks(text: str) -> tuple[str, ...]:
    """``--ranks``: a comma separated list, ``gtdb`` for the seven ranks domain to species, or ``none`` for no ladder."""
    return GTDB_RANKS if text == "gtdb" else () if text == "none" else tuple(r for r in text.split(",") if r)


def cmd_translate(args: argparse.Namespace) -> int:
    missing = 0
    with _connect(args) as tax, _connect(args, args.to, overlay=args.to_overlay) as other:
        _row("id", "name", "to_id", "to_name", "to_rank", *(("support", "total") if args.details else ()))
        listed = [i for item in args.exclude or () for i in item.split(",") if i]
        exclude = None if args.exclude is None else [i for i in listed if i not in ("uninformative", "none")] + (list(other.uninformative) if "uninformative" in listed else [])  # None: the conversion's default
        for query, source in zip(args.queries, tax.many(args.queries)):
            if source is None:  # every query is answered, the unknown ones are reported
                _say(f"not found: {query}")
                missing += 1
                continue
            result = tax.translate(query, other, weight=args.weight, cap=args.cap, gca_gcf=args.gca_gcf, via=args.via, sources=args.source, other_sources=args.to_source, threshold=args.threshold, top=args.top, min_informative=args.min_informative, ranks=args.ranks, exclude=exclude, formal=args.formal, details=args.details)
            target = result.taxon if args.details else result
            extra = (f"{result.support:.4g}", f"{result.total:.4g}") if args.details else ()
            _row(query, source.name, *((target.id, target.name, target.rank) if target else (None, None, None)), *extra)
            missing += target is None
    return 1 if missing else 0


def _parse_serve_overlays(entries: Sequence[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for entry in entries:
        label, equals, path = entry.partition("=")
        if not equals or not label.strip() or not path.strip():
            raise ValueError(f"--overlay {entry!r}: give TAXONOMY=FILE (e.g. ncbi=overlay.sqlite)")
        key = label.strip()
        if key in found:
            raise ValueError(f"--overlay given twice for {key!r}")
        found[key] = path.strip()
    return found


def cmd_overlay(args: argparse.Namespace) -> int:
    from . import overlay as ov_mod

    if args.overlay_command == "export":
        text = ov_mod.export_json(args.source, args.output)
        if args.output is None:
            sys.stdout.write(text)
        return 0
    if args.overlay_command == "import":
        if args.db:
            with api.open(args.db, args.taxonomy) as base:
                ov_mod.import_json(args.source, args.output, base=base)
        else:
            ov_mod.import_json(args.source, args.output)
        return 0
    if args.overlay_command == "check":
        ov = ov_mod.read_overlay(args.source)
        with api.open(args.db, args.taxonomy) as base:
            ov_mod._validate_against_base(base, ov)
        return 0
    if args.overlay_command == "materialize":
        _log_to_stderr("warning" if args.quiet else args.log_level)
        ov_mod.materialize(args.db, args.source, args.output, args.taxonomy, fuzzy=not args.no_fuzzy)
        return 0
    raise ValueError(f"unknown overlay command {args.overlay_command!r}")


def cmd_serve(args: argparse.Namespace) -> int:
    from ._serve import serve  # the server extra is only needed here
    from .server import Catalog, create_app

    path = args.file or os.environ.get("OMNITAX_DB")
    if not path:
        raise ValueError("no taxonomy file given (FILE or $OMNITAX_DB)")
    logger = _log_to_stderr(args.log_level)
    tcp = parse_tcp(args.tcp) if args.tcp is not None else None
    socket_path = check_socket_path(args.socket or default_socket_path()) if args.socket is not None or tcp is None else None
    overlays = _parse_serve_overlays(args.overlay)
    catalog = Catalog(path, export=not args.no_export, overlays=overlays or None)
    app = create_app(catalog)
    where = ", ".join(p for p in (f"socket {socket_path}" if socket_path else "", f"tcp {args.tcp}" if tcp else "") if p)
    logger.info("serving %s on %s", ", ".join(e["label"] for e in catalog.list()), where)
    with contextlib.suppress(KeyboardInterrupt):
        serve(app, socket_path=socket_path, tcp=tcp, log_level=args.log_level)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)
    if extra:
        files = [e for e in extra if not e.startswith("-") and os.path.isfile(e)]
        parser.error(f"unrecognized arguments: {' '.join(extra)}" + (f" (did you mean --db {files[0]}? A taxonomy file is given with --db, not as an argument)" if files else ""))
    commands = {"build": cmd_build, "list": cmd_list, "lookup": cmd_lookup, "lineage": cmd_lineage, "search": cmd_search, "translate": cmd_translate, "link": cmd_link, "annotate": cmd_annotate, "diff": cmd_diff, "export-taxdump": cmd_export_taxdump, "overlay": cmd_overlay, "serve": cmd_serve}
    try:
        return int(commands[args.command](args))
    except KeyboardInterrupt:
        return 130
    except KeyError as error:  # a bare key is an id or a name that was not found; some KeyErrors are sentences
        text = str(error.args[0])
        _say(f"error: {text if ' ' in text else f'not found: {text}'}")
        return 1
    except ImportError as error:
        if args.command == "serve":
            _say(f"error: {error}; install the server extra: pip install 'omnitax[server]'")
            return 1
        raise
    except (ClientError, OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        _say(f"error: {error}")
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
