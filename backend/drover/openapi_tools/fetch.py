"""Fetch an OpenAPI document through the outbound guard. Redirects off this origin are refused."""

from __future__ import annotations

from urllib.parse import urljoin, urlsplit

import aiohttp

from drover.openapi_tools.parser import DocumentProblem
from drover.providers.transport import OutboundBlockedError, SecureTransport, outbound_host

_SECONDS = 20


async def fetch_document(url: str, *, limit: int, private: bool) -> str:
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.query
    ):
        raise DocumentProblem("Give the description an http or https address.")
    try:
        outbound_host(url, allow_private_network=private)
    except (ValueError, OutboundBlockedError) as failure:
        raise DocumentProblem("This address is not one this server will use.") from failure
    origin = parsed._replace(path="", query="", fragment="").geturl()
    current = url
    try:
        for _ in range(4):
            here = urlsplit(current)
            if here._replace(path="", query="", fragment="").geturl() != origin:
                raise DocumentProblem("The description redirected to another host.")
            path = (here.path or "/") + ("?" + here.query if here.query else "")
            try:
                async with (
                    SecureTransport(
                        origin, allow_private_network=private, timeout_seconds=_SECONDS
                    ) as transport,
                    transport.stream("GET", path) as response,
                ):
                    target = response.headers.get("Location")
                    if response.status in {301, 302, 303, 307, 308} and target:
                        current = urljoin(current, target)
                        continue
                    if response.status != 200:
                        raise DocumentProblem(
                            "The description could not be read from that address."
                        )
                    body = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        body += chunk
                        if len(body) > limit:
                            raise DocumentProblem(f"This description is larger than {limit} bytes.")
                    return body.decode()
            except ValueError as failure:
                raise DocumentProblem("This address is not one this server will use.") from failure
    except DocumentProblem:
        raise
    except (aiohttp.ClientError, OutboundBlockedError, OSError, UnicodeDecodeError) as failure:
        raise DocumentProblem("The description could not be read from that address.") from failure
    raise DocumentProblem("The description redirected too many times.")
