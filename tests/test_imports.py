"""The light-weight promise: reading a file or talking to a server needs no server packages."""

from __future__ import annotations

import subprocess
import sys
import textwrap


def _run(code: str) -> str:
    result = subprocess.run(
        [sys.executable, "-I", "-c", textwrap.dedent(code)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_import_omnitax_loads_no_third_party_package() -> None:
    out = _run(
        """
        import sys
        import omnitax
        loaded = [m for m in ("starlette", "uvicorn", "anyio", "httpx") if m in sys.modules]
        print(omnitax.__version__, loaded)
        """
    )
    assert out.endswith(" []")


def test_the_client_side_needs_no_server_packages() -> None:
    """A machine that only reads taxonomy needs neither starlette nor uvicorn."""
    out = _run(
        """
        import sys
        for name in ("starlette", "uvicorn", "anyio"):
            sys.modules[name] = None
        import omnitax, omnitax.client, omnitax.cli, omnitax.remote
        print("ok")
        """
    )
    assert out == "ok"


def test_a_file_needs_no_httpx_either() -> None:
    out = _run(
        """
        import sys
        sys.modules["httpx"] = None
        import omnitax
        import omnitax.sqlite, omnitax.dbwrite, omnitax.api
        print("ok")
        """
    )
    assert out == "ok"
