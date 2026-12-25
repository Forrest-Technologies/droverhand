"""OpenAPI descriptions become operations a person can pick. Nothing is fetched for a preview of text."""

from __future__ import annotations

from pathlib import Path

import pytest

from drover.openapi_tools.fetch import fetch_document
from drover.openapi_tools.parser import DocumentProblem, parse_document
from drover.openapi_tools.service import _url, call_operation

_PETS = (Path(__file__).parent / "fixtures" / "openapi" / "pets.json").read_text()


def test_openapi_parser_refuses_version_two_and_over_limit() -> None:
    with pytest.raises(DocumentProblem, match="version 2"):
        parse_document('{"swagger":"2.0","paths":{}}', limit=1000)
    with pytest.raises(DocumentProblem, match="larger"):
        parse_document(_PETS, limit=10)


def test_get_and_head_start_as_read_and_external_refs_are_not_supported() -> None:
    parsed = parse_document(_PETS, limit=100_000)
    by_key = {item.key: item for item in parsed.operations}
    assert by_key["GET /pets"].claims_read_only
    assert by_key["GET /pets/{id}"].claims_read_only
    assert not by_key["POST /pets"].claims_read_only
    assert not by_key["GET /external"].supported
    assert parsed.servers == ("https://pets.example.test",)


def test_an_internal_ref_that_points_outside_is_not_supported() -> None:
    parsed = parse_document(
        """
        {
          "openapi": "3.1.0",
          "info": {"title": "Pets"},
          "paths": {
            "/pets": {
              "get": {
                "operationId": "listPets",
                "parameters": [{"$ref": "#/components/parameters/Remote"}]
              }
            }
          },
          "components": {
            "parameters": {
              "Remote": {"$ref": "https://other.example.test/param.json"}
            }
          }
        }
        """,
        limit=10_000,
    )
    assert not parsed.operations[0].supported


def test_yaml_openapi_is_read() -> None:
    parsed = parse_document(
        "openapi: 3.1.0\ninfo:\n  title: Pets\npaths:\n  /pets:\n    get:\n      operationId: listPets\n",
        limit=1000,
    )
    assert parsed.operations[0].name == "listPets"


async def test_call_refuses_authorization_and_host_arguments() -> None:
    with pytest.raises(ValueError, match="header"):
        await call_operation(
            base_url="https://pets.example.test",
            method="GET",
            path="/pets",
            arguments={"headers": {"Authorization": "secret"}},
            headers={},
            private=False,
            limit=1000,
        )


async def test_fetch_refuses_a_private_address_and_a_query() -> None:
    with pytest.raises(DocumentProblem, match="not one this server will use"):
        await fetch_document("http://127.0.0.1/openapi.json", limit=1000, private=False)
    with pytest.raises(DocumentProblem, match="http or https"):
        await fetch_document(
            "https://pets.example.test/openapi.json?key=1", limit=1000, private=False
        )


def test_call_refuses_a_path_that_leaves_the_confirmed_host() -> None:
    with pytest.raises(ValueError, match="confirmed host"):
        _url("https://pets.example.test", "/pets/{id}", {"path": {"id": "../admin"}})
    with pytest.raises(ValueError, match="confirmed host"):
        _url("https://pets.example.test", "https://evil.example.test/pets", {})
    filled = _url("https://pets.example.test/v1", "/pets/{id}", {"path": {"id": "abc"}})
    assert filled == "https://pets.example.test/v1/pets/abc"
