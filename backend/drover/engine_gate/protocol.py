"""Strict HTTP/1 request head parsing for the engine gate."""

from dataclasses import dataclass

_CONNECTION_HEADERS = {
    "connection",
    "keep-alive",
    "te",
    "trailer",
    "expect",
}


def _token(name: str) -> bool:
    return bool(name) and all(
        character.isascii() and (character.isalnum() or character in "-_.") for character in name
    )


@dataclass(frozen=True, slots=True)
class GateHead:
    """A request head with unambiguous framing."""

    max_bytes = 16 * 1024
    max_headers = 64

    method: str
    target: str
    headers: tuple[tuple[str, str], ...]
    content_length: int

    @property
    def path(self) -> str:
        return self.target.partition("?")[0]

    @property
    def query(self) -> str:
        return self.target.partition("?")[2]

    @property
    def has_transfer_encoding(self) -> bool:
        return self.header("Transfer-Encoding") is not None

    def header(self, name: str) -> str | None:
        wanted = name.casefold()
        return next((value for key, value in self.headers if key.casefold() == wanted), None)

    @classmethod
    def parse(cls, raw: bytes) -> "GateHead | None":
        if len(raw) > cls.max_bytes or b"\x00" in raw or b"\x7f" in raw:
            return None
        try:
            text = raw.decode("latin-1")
        except UnicodeDecodeError:
            return None
        if not text.endswith("\r\n\r\n"):
            return None
        if "\r" in text[:-4].replace("\r\n", "") or "\n" in text[:-4].replace("\r\n", ""):
            return None
        lines = text[:-4].split("\r\n")
        request = lines[0].split(" ")
        if (
            len(request) != 3
            or not request[0]
            or not request[0].isascii()
            or not request[0].isalpha()
            or request[0] != request[0].upper()
            or not request[1].startswith("/")
            or any(ord(character) <= 32 for character in request[1])
            or request[2] not in {"HTTP/1.1", "HTTP/1.0"}
            or len(lines) - 1 > cls.max_headers
        ):
            return None
        headers: list[tuple[str, str]] = []
        for line in lines[1:]:
            colon = line.find(":")
            if (
                colon <= 0
                or line[0] in " \t"
                or line[colon - 1] in " \t"
                or not _token(line[:colon])
            ):
                return None
            headers.append((line[:colon], line[colon + 1 :].strip(" \t")))
        lengths = [value for name, value in headers if name.casefold() == "content-length"]
        if len(lengths) > 1 or (
            lengths and any(name.casefold() == "transfer-encoding" for name, _ in headers)
        ):
            return None
        if lengths and (not lengths[0].isascii() or not lengths[0].isdigit()):
            return None
        try:
            length = int(lengths[0], 10) if lengths else 0
        except ValueError:
            return None
        if length < 0:
            return None
        return cls(request[0], request[1], tuple(headers), length)

    def forwarded(self, upgrade: bool) -> bytes:
        lines = [f"{self.method} {self.target} HTTP/1.1"]
        for name, value in self.headers:
            folded = name.casefold()
            if folded in _CONNECTION_HEADERS or folded.startswith("proxy-"):
                continue
            if upgrade and folded == "upgrade":
                continue
            lines.append(f"{name}: {value}")
        lines.extend(("Connection: Upgrade", "Upgrade: tcp") if upgrade else ("Connection: close",))
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
