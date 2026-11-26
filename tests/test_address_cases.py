"""Address resolution of ``omnitax lookup``: a table of cases.

``tests/data/address_cases.json`` is the source of truth for the precedence
documented in ``docs/commands/query.md``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from omnitax import api

CASES_FILE = Path(__file__).parent / "data" / "address_cases.json"
_TABLE = json.loads(CASES_FILE.read_text())
CASES = _TABLE["cases"]
ENV_NAMES = ("OMNITAX_DB", "OMNITAX_URL", "OMNITAX_SOCKET", "XDG_RUNTIME_DIR")


def _client(case: dict):
    """What ``omnitax --url/--tcp/--socket`` and the environment resolve to (``--tcp`` is a URL)."""
    args = case["args"]
    kind, where = api.resolve_address(args["url"] if args["url"] is not None else args["tcp"], args["socket"], None)
    assert kind != "db"
    return api.client_for(kind, where)


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_address_precedence(case: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    for name, value in case.get("env", {}).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(os, "getuid", lambda: case["uid"])

    expected = case["expect"]
    if expected["kind"] == "error":
        with pytest.raises(ValueError, match=expected["contains"]):
            _client(case)
        return

    client = _client(case)
    try:
        if expected["kind"] == "url":
            assert client.url == expected["value"]
            assert client.socket is None
        else:
            assert client.socket == Path(expected["value"])
            assert client.url is None
    finally:
        client.close()


def test_db_comes_first_in_the_environment_and_explicit_arguments_exclude_each_other(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OMNITAX_DB", "/data/t.sqlite")
    monkeypatch.setenv("OMNITAX_URL", "http://env.example.org")
    assert api.resolve_address() == ("db", "/data/t.sqlite")
    assert api.resolve_address(url="http://x.example") == ("url", "http://x.example")
    with pytest.raises(ValueError, match="at most one"):
        api.resolve_address(url="http://x.example", db="/t.sqlite")
    monkeypatch.setenv("OMNITAX_DB", "")
    assert api.resolve_address() == ("url", "http://env.example.org")
