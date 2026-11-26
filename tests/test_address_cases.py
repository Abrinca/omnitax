"""Address resolution of ``omnitax lookup``: a table of cases.

``tests/data/address_cases.json`` is the source of truth for the precedence
documented in ``docs/commands/lookup.md``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from omnitax import api
from omnitax import client as client_module

CASES_FILE = Path(__file__).parent / "data" / "address_cases.json"
_TABLE = json.loads(CASES_FILE.read_text())
CASES = _TABLE["cases"]
TOKEN_CASES = _TABLE["token_cases"]
ENV_NAMES = ("OMNITAX_DB", "OMNITAX_URL", "OMNITAX_SOCKET", "OMNITAX_TOKEN", "XDG_RUNTIME_DIR")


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
            assert client.base_url == expected["value"]
            assert client.socket_path is None
        else:
            assert client.socket_path == Path(expected["value"])
            assert client.base_url is None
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


@pytest.mark.parametrize("case", TOKEN_CASES, ids=[case["name"] for case in TOKEN_CASES])
def test_token_policy(case: dict) -> None:
    if not case["allowed"]:
        with pytest.raises(ValueError, match="refusing to send a token"):
            client_module.connect(url=case["url"], token="secret")
        return
    client_module.connect(url=case["url"], token="secret").close()
