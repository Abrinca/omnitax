"""omnitax: biological taxonomies (NCBI, GTDB, SILVA, Greengenes, Open Tree, custom) as Python
objects, parsed into a SQLite file, read from one or from a server.

::

    import omnitax

    tax = omnitax.load("gtdb", "232")                    # parse into a temporary SQLite file
    tax = omnitax.open("taxonomy.sqlite", "ncbi")        # a file (see `omnitax build`)
    tax = omnitax.connect(url="https://...", taxonomy="ncbi")   # a server
    tax["562"].lineage()
    tax.consensus({"562": 6, "564": 4})

Importing this package needs only the standard library; ``httpx`` is imported when something is
downloaded or a server is used, ``starlette`` only by :mod:`omnitax.server`.
"""

__version__ = "0.3.0"  # first: modules imported below read it

from . import loaders, overlay
from .api import connect, open, taxonomies
from .core import GTDB_RANKS, Status, Taxon, Taxonomy
from .diff import Change
from .loaders import load
from .sqlite import LayoutError
from .store import Unsupported

__all__ = ["GTDB_RANKS", "Change", "LayoutError", "Status", "Taxon", "Taxonomy", "Unsupported", "__version__", "connect", "load", "loaders", "open", "overlay", "taxonomies"]
