"""The ``omnitax`` command line: ``build``, ``lookup`` and ``serve``."""

from __future__ import annotations

import argparse
import logging
import os
import sqlite3
import sys
import warnings
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import __version__
from .client import ClientError, TokenWarning, connect
from .limits import load_token_digests, parse_rate_limit
from .paths import check_socket_path, default_socket_path, parse_tcp
from .taxdb import TaxDbError, build_taxdb
from .taxonomy import Taxonomy

PROG = "omnitax"

# ---------------------------------------------------------------------------
# the parser
# ---------------------------------------------------------------------------


def _rate_limit(text: str) -> tuple[int, float]:
    try:
        return parse_rate_limit(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="NCBI taxonomy as one SQLite file, a small server and a Python library.",
    )
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)
    add_build_parser(subparsers)
    add_lookup_parser(subparsers)
    add_serve_parser(subparsers)
    return parser


def add_build_parser(subparsers: argparse._SubParsersAction) -> None:
    build = subparsers.add_parser(
        "build",
        help="build the taxonomy SQLite file from NCBI's new_taxdump.tar.gz",
    )
    build.add_argument(
        "-o", "--output", required=True, metavar="FILE", help="SQLite file to write (atomic)"
    )
    build.add_argument(
        "--taxdump",
        metavar="FILE",
        help="a local new_taxdump.tar.gz [default: download the current one]",
    )
    build.add_argument(
        "--cache-dir",
        metavar="DIR",
        help="where the download is unpacked, deleted afterwards [default: next to --output]",
    )
    build.add_argument(
        "--no-fuzzy",
        action="store_true",
        help="skip the fuzzy-search index (saves about 15%% of the file)",
    )
    build.add_argument("--force", action="store_true", help="replace the output file")
    build.add_argument("-q", "--quiet", action="store_true", help="no progress output")


def _add_client_options(parser: argparse.ArgumentParser) -> None:
    address = parser.add_mutually_exclusive_group()
    address.add_argument(
        "--socket",
        metavar="PATH",
        help="Unix socket of the server [default: $OMNITAX_SOCKET or "
        "$XDG_RUNTIME_DIR/omnitax.sock]",
    )
    address.add_argument(
        "--tcp", metavar="HOST:PORT", help="server address [default: $OMNITAX_URL]"
    )
    address.add_argument(
        "--url",
        metavar="URL",
        help=(
            "server base URL, http:// or https://, optionally with a path "
            "prefix (e.g. https://api.example.org/omnitax) "
            "[default: $OMNITAX_URL]"
        ),
    )
    parser.add_argument(
        "--token-file",
        metavar="PATH",
        default=None,
        help=(
            "file holding a privileged bearer token, sent as Authorization "
            "[default: $OMNITAX_TOKEN, the token itself]"
        ),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="read timeout in seconds [default: no timeout]",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=0,
        metavar="N",
        help="retry up to N times when the server answers 429 or 503, waiting "
        "for its Retry-After (at most 30 s) [default: 0]",
    )


def add_lookup_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "lookup",
        help="look up NCBI taxa by taxid or name, on a server or in a taxonomy file",
        description=(
            "Each QUERY is a taxid (digits) or a name. Prints one tab-separated line per "
            "taxon: taxid, name, rank, parent, genetic code, mitochondrial genetic code."
        ),
    )
    parser.add_argument("queries", nargs="+", metavar="QUERY", help="taxid or exact name")
    parser.add_argument(
        "--db",
        metavar="FILE",
        help="read this taxonomy file instead of asking a server [default: $OMNITAX_DB]",
    )
    parser.add_argument(
        "--search",
        action="store_true",
        help="treat each QUERY as the start of a name (with --fuzzy: a similar name), "
        "or of a taxid when it is digits",
    )
    parser.add_argument("--fuzzy", action="store_true", help="with --search: tolerate typos")
    parser.add_argument("--rank", metavar="RANK", help="with --search: only this rank")
    parser.add_argument(
        "--limit", type=int, default=10, metavar="N", help="with --search: hits per query [10]"
    )
    parser.add_argument(
        "--lineage", action="store_true", help="print the lineage (root first) instead"
    )
    _add_client_options(parser)


def add_serve_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "serve",
        help="serve a taxonomy file as /taxonomy/* (needs the 'server' extra)",
        description=(
            "Serve a taxonomy file built by `omnitax build`. Listens on a Unix socket "
            "(the default, or --socket), on --tcp HOST:PORT, or on both."
        ),
    )
    parser.add_argument("--db", required=True, metavar="FILE", help="taxonomy file to serve")
    parser.add_argument(
        "--socket",
        metavar="PATH",
        help="Unix socket to listen on [default, without --tcp: $XDG_RUNTIME_DIR/omnitax.sock]",
    )
    parser.add_argument("--tcp", metavar="HOST:PORT", help="also (or only) listen on TCP")
    parser.add_argument(
        "--rate-limit",
        type=_rate_limit,
        default=None,
        metavar="N/min",
        help="per-client rate limit of the /taxonomy/* endpoints, e.g. 120/min (off by default)",
    )
    parser.add_argument(
        "--privileged-token-file",
        metavar="PATH",
        default=None,
        help=(
            "file of bearer tokens (one per line) whose holders skip --rate-limit; "
            "keep it 0600"
        ),
    )
    parser.add_argument(
        "--trusted-proxy",
        action="append",
        metavar="IP",
        help="a reverse proxy whose X-Forwarded-For is believed for --rate-limit; repeatable",
    )
    parser.add_argument(
        "--log-level",
        default="info",
        choices=["critical", "error", "warning", "info", "debug"],
        help="[default: info]",
    )


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------


def _print_error(message: str) -> None:
    print(f"{PROG}: error: {message}", file=sys.stderr)


def cmd_build(args: argparse.Namespace) -> int:
    """``omnitax build``: write the taxonomy file."""
    from ._download import ProgressPrinter

    log = None if args.quiet else (lambda message: print(f"{PROG}: {message}", file=sys.stderr))
    info = build_taxdb(
        args.output,
        taxdump=args.taxdump,
        force=args.force,
        fuzzy=not args.no_fuzzy,
        cache_dir=args.cache_dir,
        log=log,
        progress=None if args.quiet else ProgressPrinter(sys.stderr),
    )
    if log is not None:
        log(
            f"wrote {args.output}: {info['taxa']:,} taxa, {info['names']:,} names, "
            f"taxdump of {info['source_date']}"
        )
    return 0


def _client_token(args: argparse.Namespace) -> str | None:
    """The privileged bearer token: ``--token-file``, else ``$OMNITAX_TOKEN``."""
    path = getattr(args, "token_file", None)
    if path is not None:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise SystemExit(f"{PROG}: error: cannot read token file {path}: {error}")
        lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
        if not lines:
            raise SystemExit(f"{PROG}: error: token file {path} is empty")
        return lines[0]
    return os.environ.get("OMNITAX_TOKEN", "").strip() or None


def _client_from_args(args: argparse.Namespace):
    options = {
        "timeout": args.timeout,
        "retries": args.retries,
        "token": _client_token(args),
    }
    if getattr(args, "url", None) is not None:
        return connect(url=args.url, **options)
    if getattr(args, "tcp", None) is not None:
        return connect(url=args.tcp, **options)
    if getattr(args, "socket", None) is not None:
        return connect(socket_path=args.socket, **options)
    env_url = os.environ.get("OMNITAX_URL")
    if env_url:
        return connect(url=env_url, **options)
    env_socket = os.environ.get("OMNITAX_SOCKET")
    if env_socket:
        return connect(socket_path=env_socket, **options)
    return connect(socket_path=default_socket_path(), **options)


_TAXON_HEADER = ("taxid", "name", "rank", "parent", "genetic_code", "mito_genetic_code")


def _taxon_line(taxon: Any) -> str:
    fields = (
        taxon.taxid,
        taxon.name,
        taxon.rank,
        taxon.parent_taxid,
        taxon.genetic_code_id,
        taxon.mito_genetic_code_id,
    )
    return "\t".join("" if value is None else str(value) for value in fields)


def cmd_lookup(args: argparse.Namespace) -> int:
    """``omnitax lookup``: look taxa up by taxid or name."""
    addressed = any(getattr(args, name, None) for name in ("socket", "tcp", "url"))
    if args.db is not None and addressed:
        _print_error("--db cannot be combined with --socket, --tcp or --url")
        return 2
    db = args.db
    if db is None and not addressed and os.environ.get("OMNITAX_DB"):
        db = os.environ["OMNITAX_DB"]
    tax = (
        Taxonomy.connect(db=db)
        if db is not None
        else Taxonomy.from_client(_client_from_args(args))
    )
    missing = 0
    with tax:
        print("\t".join(_TAXON_HEADER))
        for query in args.queries:
            if args.search:
                matches = tax.search(
                    query, fuzzy=args.fuzzy, rank=args.rank, limit=args.limit
                )
                taxa = [m.taxon for m in matches]
            elif query.isdigit():
                taxon = tax.get(int(query))
                taxa = [taxon] if taxon is not None else []
            else:
                taxa = tax.by_name(query)
            if not taxa:
                print(f"{PROG}: not found: {query}", file=sys.stderr)
                missing += 1
            for taxon in taxa:
                if args.lineage:
                    for step in taxon.lineage():
                        print(_taxon_line(step))
                else:
                    print(_taxon_line(taxon))
    return 1 if missing else 0


def _configure_logging(level: str) -> None:
    logger = logging.getLogger("omnitax")
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter(f"{PROG}: %(message)s"))
        logger.addHandler(handler)
        logger.propagate = False
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))


def cmd_serve(args: argparse.Namespace) -> int:
    """``omnitax serve``: answer ``/taxonomy/*`` from a taxonomy file."""
    # Imported here so that `build` and `lookup` work without the server extra.
    from .server import create_app, serve

    _configure_logging(args.log_level)
    tcp = None
    socket_path = None
    if args.tcp is not None:
        tcp = parse_tcp(args.tcp)
    if args.socket is not None or args.tcp is None:
        socket_path = check_socket_path(args.socket or default_socket_path())
    tokens = ()
    if args.privileged_token_file is not None:
        tokens = load_token_digests(args.privileged_token_file)
    app = create_app(
        args.db,
        rate_limit=args.rate_limit,
        trusted_proxies=tuple(args.trusted_proxy or ()),
        privileged_tokens=tokens,
    )
    info = app.state.taxdb.info()
    where = ", ".join(
        part for part in (f"socket {socket_path}" if socket_path else "", f"tcp {args.tcp}" if tcp else "") if part
    )
    logging.getLogger("omnitax").info(
        "serving %s (%s taxa, taxdump of %s) on %s",
        Path(args.db).name,
        f"{info.get('taxa', 0):,}",
        info.get("source_date"),
        where,
    )
    try:
        serve(app, socket_path=socket_path, tcp=tcp, log_level=args.log_level)
    except KeyboardInterrupt:
        pass
    return 0


def _show_warning(message, category, filename, lineno, file=None, line=None) -> None:
    if issubclass(category, TokenWarning):
        print(f"{PROG}: warning: {message}", file=file or sys.stderr)
    else:
        _original_showwarning(message, category, filename, lineno, file, line)


_original_showwarning = warnings.showwarning


def main(argv: Sequence[str] | None = None) -> int:
    warnings.showwarning = _show_warning
    parser = build_parser()
    args = parser.parse_args(argv)
    commands = {"build": cmd_build, "lookup": cmd_lookup, "serve": cmd_serve}
    try:
        return int(commands[args.command](args))
    except KeyboardInterrupt:
        return 130
    except ImportError as error:
        if args.command == "serve":
            _print_error(f"{error}; install the server extra: pip install 'omnitax[server]'")
            return 1
        raise
    except (
        ClientError,
        TaxDbError,
        OSError,
        ValueError,
        RuntimeError,
        sqlite3.Error,
    ) as error:
        _print_error(str(error))
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
