"""omnitax: a taxonomy library with a small server, a file format and a command line.

::

    import omnitax

    tax = omnitax.connect(db="taxdump.sqlite")      # a file (see `omnitax build`)
    tax.taxid(562).lineage()

Importing this package needs only the standard library; ``httpx`` is imported when a
server is used and ``starlette`` only by :mod:`omnitax.server`.
"""

from . import loaders
from .core import STANDARD_RANKS
from .loaders import load
from .taxonomy import Match, Taxon, TaxonNotFound, Taxonomy

__version__ = "0.1.0"

#: ``omnitax.connect(...)`` is :meth:`Taxonomy.connect`.
connect = Taxonomy.connect

__all__ = ["Match", "STANDARD_RANKS", "Taxon", "TaxonNotFound", "Taxonomy", "__version__", "connect", "load"]
