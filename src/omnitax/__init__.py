"""omnitax: biological taxonomies (NCBI, GTDB, SILVA, Greengenes, Open Tree, custom) as Python
objects, parsed into memory, read from a SQLite file or from a server.

::

    import omnitax

    tax = omnitax.load("gtdb", "232")                    # parse into memory
    tax = omnitax.open("taxonomy.sqlite", "ncbi")        # a file (see `omnitax build`)
    tax = omnitax.connect(url="https://...", taxonomy="ncbi")   # a server
    tax["562"].lineage()
    tax.consensus({"562": 6, "564": 4})

Importing this package needs only the standard library; ``httpx`` is imported when something is
downloaded or a server is used, ``starlette`` only by :mod:`omnitax.server`.
"""

from . import loaders
from .api import connect, open, taxonomies
from .core import STANDARD_RANKS, Taxon, Taxonomy
from .loaders import load
from .sqlite import LayoutError

__version__ = "0.2.0"

__all__ = ["STANDARD_RANKS", "LayoutError", "Taxon", "Taxonomy", "__version__", "connect", "load", "loaders", "open", "taxonomies"]
