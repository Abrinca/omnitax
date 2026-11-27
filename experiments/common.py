"""Code that more than one experiment uses (run the scripts from the repository root as modules, see experiments/README.md)."""
from __future__ import annotations

import datetime
from pathlib import Path


def dated(files: list[dict]) -> list[dict]:
    """The provenance records of a taxonomy (source, size, sha256, as the built file has them) with the modification date of the local copy."""
    out = []
    for f in files:
        local = Path(f["path"]) if f.get("path") else None
        date = datetime.datetime.fromtimestamp(local.stat().st_mtime, datetime.UTC).date().isoformat() if local and local.exists() else None
        out.append({**{k: v for k, v in f.items() if k != "path"}, "modified": date})  # the local path says nothing to a reader
    return out
