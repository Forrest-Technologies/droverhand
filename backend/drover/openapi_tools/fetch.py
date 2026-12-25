"""Fetch an OpenAPI document through the outbound guard. Redirects off this origin are refused."""

from __future__ import annotations

from urllib.parse import urljoin, urlsplit

import aiohttp

from drover.openapi_tools.parser import DocumentProblem
from drover.providers.transport import OutboundBlockedError, guarded_connector, outbound_host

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
    origin = f"{parsed.scheme}://{parsed.netloc}"
    current = url
    try:
        async with aiohttp.ClientSession(
            connector=guarded_connector(private),
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=_SECONDS),
            trust_env=False,
        ) as session:
            for _ in range(4):
                try:
                    outbound_host(current, allow_private_network=private)
                except (ValueError, OutboundBlockedError) as failure:
                    raise DocumentProblem(
                        "This address is not one this server will use."
                    ) from failure
                async with session.get(current, allow_redirects=False) as response:
                    target = response.headers.get("Location")
                    if response.status in {301, 302, 303, 307, 308} and target:
                        nxt = urljoin(current, target)
                        next_parsed = urlsplit(nxt)
                        if f"{next_parsed.scheme}://{next_parsed.netloc}" != origin:
                            raise DocumentProblem("The description redirected to another host.")
                        current = nxt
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
    except DocumentProblem:
        raise
    except (aiohttp.ClientError, OSError, UnicodeDecodeError) as failure:
        raise DocumentProblem("The description could not be read from that address.") from failure
    raise DocumentProblem("The description redirected too many times.")
