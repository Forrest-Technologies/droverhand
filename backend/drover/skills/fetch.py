"""Fetch a skill from a link. The address and every redirect pass the server's address rule."""

import ssl
from dataclasses import dataclass
from urllib.parse import quote, unquote, urljoin, urlsplit

import aiohttp

from drover.providers.transport import OutboundBlockedError, guarded_connector, outbound_host
from drover.skills.document import FILE_NAME, SkillProblem
from drover.skills.folders import NOT_A_SKILL, ImportLimits

# The certificates a host is checked against: the system's own.
TLS: ssl.SSLContext | bool = True

_NOT_HTTPS = "Use a link that starts with https://."
_PERSONAL = "Use a link without a user name or password in it."
_NOT_VALID = "This link is not a valid address."
_UNREACHABLE = "This address could not be reached."
_NOT_FOUND = "Nothing public was found at this address."
_NO_ARCHIVE = (
    "This host offers no archive of a repository that can be read here. "
    "Use a link to a .zip or .tar.gz of the skill instead."
)
_MAX_LINK = 2000
_MAX_REDIRECTS = 5
_SECONDS = 60
_CHUNK = 64 * 1024
# How many parts of its path name a repository on each host that is known by name.
_HOSTS = {"github.com": 2, "codeberg.org": 2, "gitlab.com": None}


@dataclass(frozen=True, slots=True)
class Link:
    """What a link means: the address to fetch, and for a repository the folder inside it."""

    url: str
    origin: str
    below: str = ""
    repository: bool = False


def _repository(host: str, parts: list[str]) -> tuple[str, str, list[str]] | None:
    """The archive's path, the version and the folder, when these parts name a repository."""
    if "-" in parts[1:] and parts[(at := parts.index("-", 1)) + 1 : at + 2] in (["tree"], ["blob"]):
        project, version, folder = parts[:at], parts[at + 2 : at + 3], parts[at + 3 :]
    elif parts[2:3] == ["src"] and parts[3:4] in (["branch"], ["tag"], ["commit"]):
        project, version, folder = parts[:2], parts[4:5], parts[5:]
    elif parts[2:3] in (["tree"], ["blob"]):
        project, version, folder = parts[:2], parts[3:4], parts[4:]
    elif host in _HOSTS and len(parts) >= 2 and _HOSTS[host] in {None, len(parts)}:
        project, version, folder = parts, ["HEAD"], []
    else:
        return None
    if not version:
        return None
    project = [*project[:-1], project[-1].removesuffix(".git")]
    by_dash = host == "gitlab.com" or "-" in parts
    name = f"-/archive/{quote(version[0], safe='')}/{quote(project[-1], safe='')}.zip"
    archive = name if by_dash else f"archive/{quote(version[0], safe='')}.zip"
    if folder[-1:] == [FILE_NAME]:
        folder = folder[:-1]
    return "/".join([*(quote(part, safe="") for part in project), archive]), version[0], folder


def read_link(text: str) -> Link:
    text = text.strip()
    if not text.startswith("https://"):
        raise SkillProblem(_NOT_HTTPS)
    if len(text) > _MAX_LINK or "\\" in text or any(c.isspace() or ord(c) < 32 for c in text):
        raise SkillProblem(_NOT_VALID)
    try:
        address = urlsplit(text)
        host, _ = address.hostname or "", address.port
    except ValueError as error:
        raise SkillProblem(_NOT_VALID) from error
    if not host:
        raise SkillProblem(_NOT_VALID)
    if address.username is not None or address.password is not None:
        raise SkillProblem(_PERSONAL)
    parts = [unquote(part) for part in address.path.split("/") if part]
    where = "/".join([address.netloc, *parts])
    found = _repository(host, parts)
    if found is None:
        if parts and parts[-1].endswith(".git"):
            raise SkillProblem(_NO_ARCHIVE)
        return Link(text, where)
    path, _, folder = found
    return Link(f"https://{address.netloc}/{path}", where, "/".join(folder), repository=True)


def _check(url: str, *, private: bool) -> None:
    if not url.startswith("https://"):
        raise SkillProblem("This address leads to one that does not use https.")
    try:
        outbound_host(url, allow_private_network=private)
    except OutboundBlockedError as blocked:
        raise SkillProblem(str(blocked)) from blocked
    except ValueError as error:
        raise SkillProblem(_NOT_VALID) from error


def _blocked(error: BaseException | None) -> OutboundBlockedError | None:
    while error is not None:
        for found in (error, getattr(error, "os_error", None)):
            if isinstance(found, OutboundBlockedError):
                return found
        error = error.__cause__ or error.__context__
    return None


async def _body(response: aiohttp.ClientResponse, limits: ImportLimits) -> bytes:
    found = bytearray()
    async for chunk in response.content.iter_chunked(_CHUNK):
        found += chunk
        if len(found) > limits.bytes:
            raise limits.too_large("This is larger")
    return bytes(found)


async def fetch(link: Link, limits: ImportLimits, *, private: bool) -> bytes:
    """The bytes behind a link, at most as many as an import may have."""
    url = link.url
    try:
        async with aiohttp.ClientSession(
            connector=guarded_connector(private),
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=_SECONDS),
            auto_decompress=False,
            trust_env=False,
            headers={"User-Agent": "DroverHand", "Accept-Encoding": "identity"},
        ) as session:
            for _ in range(_MAX_REDIRECTS + 1):
                _check(url, private=private)
                async with session.get(url, allow_redirects=False, ssl=TLS) as response:
                    target = response.headers.get("Location")
                    if response.status in {301, 302, 303, 307, 308} and target:
                        url = urljoin(url, target)
                        continue
                    if response.status in {404, 410}:
                        raise SkillProblem(_NOT_FOUND)
                    if response.status != 200:
                        raise SkillProblem(
                            f"This address answered with an error ({response.status})."
                        )
                    return _checked(link, await _body(response, limits))
    except SkillProblem:
        raise
    except (aiohttp.ClientError, OSError, ValueError) as error:
        blocked = _blocked(error)
        raise SkillProblem(str(blocked) if blocked else _UNREACHABLE) from error
    raise SkillProblem("This address redirects too many times.")


def _checked(link: Link, content: bytes) -> bytes:
    if link.repository and not content.startswith(b"PK\x03\x04"):
        raise SkillProblem(_NO_ARCHIVE)
    archive = content.startswith((b"PK\x03\x04", b"\x1f\x8b"))
    if not archive and not content.removeprefix(b"\xef\xbb\xbf").startswith(b"---"):
        raise SkillProblem(NOT_A_SKILL)
    return content
