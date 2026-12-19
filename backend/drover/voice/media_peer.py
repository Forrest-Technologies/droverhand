"""Receive-only WebRTC peer for live avatar video.

ICE (aioice), DTLS (pyOpenSSL), SRTP (pylibsrtp) and the RTP, RTCP, SDP and H.264
reassembly needed to receive one video stream. These libraries are named in this module
only. Decoding and picture work run in the `media_worker` child process, so nothing here
blocks the event loop and no native decoder shares this process.
"""

from __future__ import annotations

import asyncio
import datetime
import hmac
import ipaddress
import secrets
import socket
import struct
import sys
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import aioice
import pylibsrtp
from aioice import ice as aioice_ice
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from OpenSSL import SSL

from drover.providers.transport import address_literal, is_refused_address
from drover.voice import media_worker
from drover.voice.avatar_signaling import AvatarFrame, IceServer
from drover.voice.media_worker import DEFAULT_LIMITS, VideoLimits

_START: Final = b"\x00\x00\x00\x01"
_MAX_SDP: Final = 96 * 1024
_MAX_CANDIDATES: Final = 32
_MAX_ICE_SERVERS: Final = 7
_RESOLVE_SECONDS: Final = 1.0
_SERVER_SECONDS: Final = 2.0
_DTLS_SECONDS: Final = 10.0
_DTLS_MTU: Final = 1200
_DTLS_1_2: Final = 0xFEFD
_REORDER_SECONDS: Final = 0.1
_REORDER_PACKETS: Final = 256
_NACK_SPAN: Final = 64
_WORKER_BACKLOG: Final = 2 << 20
_WORKER_START_SECONDS: Final = 10.0
_REPORT_SECONDS: Final = 1.0
_CIPHERS: Final = (
    b"ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-ECDSA-CHACHA20-POLY1305:"
    b"ECDHE-RSA-AES128-GCM-SHA256:ECDHE-RSA-AES256-GCM-SHA384:ECDHE-RSA-CHACHA20-POLY1305"
)
# OpenSSL name, libsrtp profile, key length, salt length.
_SRTP_PROFILES: Final = (
    (b"SRTP_AEAD_AES_256_GCM", pylibsrtp.Policy.SRTP_PROFILE_AEAD_AES_256_GCM, 32, 12),
    (b"SRTP_AEAD_AES_128_GCM", pylibsrtp.Policy.SRTP_PROFILE_AEAD_AES_128_GCM, 16, 12),
    (b"SRTP_AES128_CM_SHA1_80", pylibsrtp.Policy.SRTP_PROFILE_AES128_CM_SHA1_80, 16, 14),
)
_FINGERPRINTS: Final[dict[str, type[hashes.HashAlgorithm]]] = {
    "sha-256": hashes.SHA256,
    "sha-384": hashes.SHA384,
    "sha-512": hashes.SHA512,
}


class MediaPeerError(RuntimeError):
    pass


# ---------------------------------------------------------------------------------------------
# Addresses


def allowed_address(value: str, allow_private_network: bool) -> bool:
    """Say whether media may be exchanged with this literal address."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return allow_private_network or not is_refused_address(address)


def allowed_candidate(value: str, allow_private_network: bool) -> aioice.Candidate | None:
    """Read a remote `candidate:` value. None for mDNS names, TCP and refused addresses."""
    if len(value) > 512:
        return None
    try:
        candidate = aioice.Candidate.from_sdp(value.removeprefix("candidate:"))
    except (ValueError, IndexError):
        return None
    if (
        candidate.transport.casefold() != "udp"
        or candidate.component != 1
        or not 0 < candidate.port < 65536
        or not allowed_address(candidate.host, allow_private_network)
    ):
        return None
    return candidate


def default_route_address() -> str:
    """The local IPv4 address packets to the internet leave from. Sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("1.1.1.1", 53))
        return str(probe.getsockname()[0])


@dataclass(frozen=True, slots=True)
class _Server:
    relay: bool
    host: str
    port: int
    transport: str


def _ice_server(url: str) -> _Server | None:
    scheme, _, rest = url.partition(":")
    scheme = scheme.casefold()
    # TURN over TLS would need the certificate checked against a name we only hold as an address.
    if scheme not in {"stun", "turn"} or not rest:
        return None
    address, _, query = rest.partition("?")
    transport = "udp"
    for item in query.split("&"):
        name, _, found = item.partition("=")
        if name == "transport":
            transport = found.casefold()
    if transport not in {"udp", "tcp"} or (scheme == "stun" and transport != "udp"):
        return None
    if address.startswith("["):
        host, _, tail = address[1:].partition("]")
        port_text = tail.removeprefix(":")
    else:
        host, _, port_text = address.partition(":")
    try:
        port = int(port_text) if port_text else 3478
    except ValueError:
        return None
    if not host or not 0 < port < 65536:
        return None
    return _Server(scheme == "turn", host, port, transport)


async def _resolve(host: str, port: int, allow_private_network: bool) -> str | None:
    """Resolve an ICE server to one IPv4 address the address rule allows, or None."""
    try:
        literal = address_literal(host)
    except ValueError:
        return None
    if literal is not None:
        found = [str(literal)] if literal.version == 4 else []
    else:
        try:
            async with asyncio.timeout(_RESOLVE_SECONDS):
                answers = await asyncio.get_running_loop().getaddrinfo(
                    host, port, family=socket.AF_INET, type=socket.SOCK_DGRAM
                )
        except (OSError, TimeoutError, UnicodeError):
            return None
        found = [str(answer[4][0]) for answer in answers]
    # One refused answer refuses the name: a server must not be reachable at a private address.
    if not found or not all(allowed_address(item, allow_private_network) for item in found):
        return None
    return found[0]


class _GuardedConnection(aioice.Connection):
    """ICE that hands datagrams over without a queue and never pairs with a refused address."""

    def __init__(self, allow_private_network: bool, receive: Callable[[bytes], None]) -> None:
        super().__init__(ice_controlling=True, use_ipv6=False)
        self._allow_private_network = allow_private_network
        self._receive = receive

    def data_received(self, data: bytes, component: int) -> None:
        self._receive(data)

    def check_incoming(
        self,
        message: aioice.stun.Message,
        addr: tuple[str, int],
        protocol: aioice_ice.StunProtocol,
    ) -> None:
        # A peer-reflexive candidate is learned from a check's source address. Refuse it here
        # as a signalled candidate is refused, so a private address can never be nominated.
        if allowed_address(addr[0], self._allow_private_network):
            super().check_incoming(message, addr, protocol)

    def selected_remote(self) -> str | None:
        for pair in self.get_statistics():
            if pair.selected:
                return str(pair.remote_candidate.host)
        return None

    def set_gathered(self, candidates: list[aioice.Candidate]) -> None:
        self._local_candidates = candidates
        self._local_candidates_start = self._local_candidates_end = True

    def base_protocol(self) -> aioice_ice.StunProtocol | None:
        return self._protocols[0] if self._protocols else None

    def add_relay(self, protocol: aioice_ice.StunProtocol) -> None:
        self._protocols.append(protocol)


# ---------------------------------------------------------------------------------------------
# Session descriptions


@dataclass(slots=True)
class _Media:
    kind: str
    port: int
    protocol: str
    payloads: list[str]
    attributes: list[str] = field(default_factory=list)

    def value(self, name: str) -> str | None:
        prefix = name + ":"
        for attribute in self.attributes:
            if attribute.startswith(prefix):
                return attribute[len(prefix) :]
        return None

    def has(self, name: str) -> bool:
        return name in self.attributes

    def codec(self, payload: str) -> str | None:
        for attribute in self.attributes:
            if attribute.startswith(f"rtpmap:{payload} "):
                return attribute.partition(" ")[2]
        return None

    def format(self, payload: str) -> dict[str, str]:
        for attribute in self.attributes:
            if attribute.startswith(f"fmtp:{payload} "):
                pairs = (
                    item.strip().partition("=") for item in attribute.partition(" ")[2].split(";")
                )
                return {name.casefold(): found for name, _, found in pairs if name}
        return {}

    def feedback(self, payload: str, kind: str) -> bool:
        return (
            f"rtcp-fb:{payload} {kind}" in self.attributes or f"rtcp-fb:* {kind}" in self.attributes
        )

    @property
    def sends(self) -> bool:
        return not (self.has("recvonly") or self.has("inactive"))


@dataclass(slots=True)
class _Description:
    session: _Media
    media: list[_Media]

    def first(self, name: str) -> str | None:
        for section in (*self.media, self.session):
            found = section.value(name)
            if found is not None:
                return found
        return None

    def candidates(self) -> list[str]:
        found: list[str] = []
        for section in (self.session, *self.media):
            for attribute in section.attributes:
                if attribute.startswith("candidate:") and attribute not in found:
                    found.append(attribute)
        return found


def _parse(sdp: str) -> _Description:
    if not sdp or len(sdp.encode()) > _MAX_SDP or "\x00" in sdp:
        raise MediaPeerError("The avatar provider returned invalid SDP.")
    session = _Media("session", 0, "", [])
    media: list[_Media] = []
    current = session
    for line in sdp.replace("\r\n", "\n").split("\n"):
        if line.startswith("m="):
            parts = line[2:].split()
            if len(parts) < 4 or len(media) >= 8:
                raise MediaPeerError("The avatar provider returned invalid SDP.")
            try:
                port = int(parts[1].partition("/")[0])
            except ValueError as error:
                raise MediaPeerError("The avatar provider returned invalid SDP.") from error
            current = _Media(parts[0], port, parts[2], parts[3:])
            media.append(current)
        elif line.startswith("a=") and len(current.attributes) < 512:
            current.attributes.append(line[2:].strip())
    return _Description(session, media)


def _h264_payload(media: _Media) -> str | None:
    """Pick the offered H.264 format: baseline before others, fragmenting mode before single."""
    ranked: list[tuple[int, str]] = []
    for payload in media.payloads:
        if (media.codec(payload) or "").casefold() != "h264/90000":
            continue
        form = media.format(payload)
        baseline = form.get("profile-level-id", "42e01f")[:2].casefold() == "42"
        fragmenting = form.get("packetization-mode", "0") == "1"
        ranked.append((2 * (not baseline) + (not fragmenting), payload))
    return min(ranked)[1] if ranked else None


# ---------------------------------------------------------------------------------------------
# RTP


class H264Assembler:
    """Rebuild Annex B access units from RTP payloads (single NAL, STAP-A and FU-A)."""

    def __init__(self, emit: Callable[[bytes, int, bool], None]) -> None:
        self._emit = emit
        self._parts: list[bytes] = []
        self._size = 0
        self._timestamp = 0
        self._fragment = False
        self._broken = False
        self._damaged = False

    def lost(self) -> None:
        """Packets are missing: drop the unit in progress and mark the next one damaged."""
        self._parts.clear()
        self._size = 0
        self._fragment = self._broken = False
        self._damaged = True

    # Not a Rust candidate: reordering and reassembly measured 0.8 microseconds a packet, and
    # the whole receive path (SRTP, reorder, reassembly, the write to the decoder) 40 microseconds
    # a datagram, 0.5% of a core for a 720p stream at 25 pictures a second.
    def push(self, payload: bytes, timestamp: int, marker: bool) -> None:
        if self._parts and timestamp != self._timestamp:
            self._flush()
        self._timestamp = timestamp
        kind = payload[0] & 0x1F
        if 0 < kind < 24:
            self._add(_START, payload)
        elif kind == 24:
            offset, end = 1, len(payload)
            while offset + 2 <= end:
                size = (payload[offset] << 8) | payload[offset + 1]
                offset += 2
                if not size or offset + size > end:
                    self._broken = True
                    break
                self._add(_START, payload[offset : offset + size])
                offset += size
        elif kind == 28 and len(payload) > 2:
            header = payload[1]
            if header & 0x80:
                self._fragment = True
                self._add(_START, bytes(((payload[0] & 0xE0) | (header & 0x1F),)), payload[2:])
            elif self._fragment:
                self._add(payload[2:])
            else:
                self._broken = True
            if header & 0x40:
                self._fragment = False
        else:
            self._broken = True
        if marker:
            self._flush()

    def _add(self, *parts: bytes) -> None:
        for part in parts:
            self._size += len(part)
        if self._size > media_worker.MAX_ACCESS_UNIT:
            self._broken = True
            self._parts.clear()
            return
        self._parts.extend(parts)

    def _flush(self) -> None:
        parts, broken = self._parts, self._broken or self._fragment
        self._parts, self._size, self._fragment, self._broken = [], 0, False, False
        if broken or not parts:
            self._damaged = self._damaged or broken
            return
        damaged, self._damaged = self._damaged, False
        self._emit(b"".join(parts), self._timestamp, damaged)


class Reorder:
    """Put video packets back in sequence, ask once for missing ones and give up after 100 ms."""

    def __init__(
        self,
        deliver: Callable[[bytes, int, bool], None],
        lost: Callable[[], None],
        nack: Callable[[list[int]], None],
    ) -> None:
        self._deliver = deliver
        self._lost = lost
        self._nack = nack
        self._next: int | None = None
        self._held: dict[int, tuple[bytes, int, bool]] = {}
        self._since = 0.0
        self._asked = 0

    def reset(self) -> None:
        self._next = None
        self._held.clear()

    def push(self, sequence: int, payload: bytes, timestamp: int, marker: bool, now: float) -> None:
        if self._next is None:
            self._next = sequence
        ahead = (sequence - self._next) & 0xFFFF
        if ahead >= 0x8000:
            return
        if ahead == 0:
            self._deliver(payload, timestamp, marker)
            self._advance((sequence + 1) & 0xFFFF, now)
            return
        if not self._held:
            self._since = now
            self._asked = self._next
        self._held[sequence] = (payload, timestamp, marker)
        if ahead > _NACK_SPAN or len(self._held) > _REORDER_PACKETS:
            self._skip(now)
            return
        missing = []
        # Only sequences beyond the last request are new; a late packet fills an old hole.
        while (sequence - self._asked) & 0xFFFF < 0x8000 and self._asked != sequence:
            if self._asked not in self._held:
                missing.append(self._asked)
            self._asked = (self._asked + 1) & 0xFFFF
        if self._asked == sequence:
            self._asked = (sequence + 1) & 0xFFFF
        if missing:
            self._nack(missing)
        if now - self._since > _REORDER_SECONDS:
            self._skip(now)

    def _advance(self, following: int, now: float) -> None:
        while (held := self._held.pop(following, None)) is not None:
            self._deliver(*held)
            following = (following + 1) & 0xFFFF
        self._next = following
        if self._held:
            self._since = now

    def _skip(self, now: float) -> None:
        base = self._next or 0
        self._lost()
        self._advance(min(self._held, key=lambda item: (item - base) & 0xFFFF), now)


@dataclass(slots=True)
class _Reception:
    """Receiver report state for one source (RFC 3550, appendix A)."""

    source: int = 0
    base: int = 0
    highest: int = 0
    cycles: int = 0
    received: int = 0
    expected_before: int = 0
    received_before: int = 0
    jitter: float = 0.0
    transit: float | None = None
    sender_report: int = 0
    sender_report_at: float = 0.0

    def start(self, source: int, sequence: int) -> None:
        self.source, self.base, self.highest = source, sequence, sequence
        self.cycles = self.received = self.expected_before = self.received_before = 0
        self.jitter, self.transit = 0.0, None

    def packet(self, sequence: int, timestamp: int, now: float) -> None:
        self.received += 1
        ahead = (sequence - self.highest) & 0xFFFF
        if 0 < ahead < 0x8000:
            if sequence < self.highest:
                self.cycles += 1 << 16
            self.highest = sequence
        transit = now * 90_000 - timestamp
        if self.transit is not None:
            self.jitter += (abs(transit - self.transit) - self.jitter) / 16
        self.transit = transit

    def report(self, sender: int, now: float) -> bytes:
        extended = self.cycles + self.highest
        expected = extended - self.base + 1
        lost = max(0, min(0xFFFFFF, expected - self.received))
        interval = expected - self.expected_before
        missed = interval - (self.received - self.received_before)
        self.expected_before, self.received_before = expected, self.received
        fraction = max(0, min(255, (missed << 8) // interval)) if interval > 0 and missed > 0 else 0
        delay = int((now - self.sender_report_at) * 65536) if self.sender_report else 0
        return struct.pack(
            "!BBHIIIIIII",
            0x81,
            201,
            7,
            sender,
            self.source,
            (fraction << 24) | lost,
            extended & 0xFFFFFFFF,
            int(self.jitter) & 0xFFFFFFFF,
            self.sender_report,
            delay & 0xFFFFFFFF,
        )


def picture_loss(sender: int, source: int) -> bytes:
    return struct.pack("!BBHII", 0x81, 206, 2, sender, source)


def negative_acknowledgement(sender: int, source: int, missing: list[int]) -> bytes:
    items: list[tuple[int, int]] = []
    for sequence in sorted(set(missing), key=lambda item: (item - missing[0]) & 0xFFFF):
        if items and 0 < (ahead := (sequence - items[-1][0]) & 0xFFFF) <= 16:
            items[-1] = (items[-1][0], items[-1][1] | (1 << (ahead - 1)))
        else:
            items.append((sequence, 0))
    items = items[:16]
    body = b"".join(struct.pack("!HH", *item) for item in items)
    return struct.pack("!BBHII", 0x81, 205, 2 + len(items), sender, source) + body


# ---------------------------------------------------------------------------------------------
# DTLS


class _Dtls:
    """One self-signed identity and the DTLS association that keys SRTP."""

    def __init__(self) -> None:
        # P-256 is the one certificate curve every WebRTC peer must accept (RFC 8827). The
        # identity lives for one call and is bound by the fingerprint sent over signaling.
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, secrets.token_hex(8))])
        now = datetime.datetime.now(datetime.UTC)
        certificate = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30))
            .sign(key, hashes.SHA256())
        )
        digest = certificate.fingerprint(hashes.SHA256())
        self.fingerprint = "sha-256 " + ":".join(f"{byte:02X}" for byte in digest)
        context = SSL.Context(SSL.DTLS_METHOD)
        context.set_min_proto_version(_DTLS_1_2)
        context.set_options(SSL.OP_NO_QUERY_MTU | SSL.OP_NO_TICKET)
        # Both sides are self-signed. The SDP fingerprint, checked after the handshake, is the trust.
        context.set_verify(SSL.VERIFY_PEER | SSL.VERIFY_FAIL_IF_NO_PEER_CERT, lambda *_: True)
        context.use_certificate(certificate)
        context.use_privatekey(key)
        context.set_cipher_list(_CIPHERS)
        context.set_tlsext_use_srtp(b":".join(profile[0] for profile in _SRTP_PROFILES))
        self._connection = SSL.Connection(context)
        self._connection.set_ciphertext_mtu(_DTLS_MTU)
        self.incoming: asyncio.Queue[bytes] = asyncio.Queue(64)
        self.closed = False
        self.established = False

    async def handshake(
        self, client: bool, send: Callable[[bytes], None], fingerprint: str
    ) -> tuple[pylibsrtp.Session, pylibsrtp.Session]:
        """Returns the inbound and outbound SRTP sessions once the peer proved its fingerprint."""
        algorithm, _, expected = fingerprint.strip().partition(" ")
        digest_kind = _FINGERPRINTS.get(algorithm.casefold())
        if digest_kind is None:
            raise MediaPeerError("The avatar provider sent an invalid fingerprint.")
        digest = digest_kind()
        try:
            wanted = bytes.fromhex(expected.strip().replace(":", ""))
        except ValueError as error:
            raise MediaPeerError("The avatar provider sent an invalid fingerprint.") from error
        if len(wanted) != digest.digest_size:
            raise MediaPeerError("The avatar provider sent an invalid fingerprint.")
        connection = self._connection
        if client:
            connection.set_connect_state()
        else:
            connection.set_accept_state()
        try:
            while True:
                try:
                    connection.do_handshake()
                    break
                except SSL.WantReadError:
                    pass
                self.flush(send)
                wait = connection.DTLSv1_get_timeout()
                try:
                    async with asyncio.timeout(1.0 if wait is None else max(wait, 0.01)):
                        connection.bio_write(await self.incoming.get())
                except TimeoutError:
                    connection.DTLSv1_handle_timeout()
            self.flush(send)
            certificate = connection.get_peer_certificate(as_cryptography=True)
            if certificate is None or not hmac.compare_digest(
                certificate.fingerprint(digest), wanted
            ):
                raise MediaPeerError("The avatar media peer is not the one that was signalled.")
            selected = connection.get_selected_srtp_profile()
            chosen = next((item for item in _SRTP_PROFILES if item[0] == selected), None)
            if chosen is None:
                raise MediaPeerError("The avatar media peer offered no supported SRTP profile.")
            _, profile, key_size, salt_size = chosen
            material = connection.export_keying_material(
                b"EXTRACTOR-dtls_srtp", 2 * (key_size + salt_size)
            )
        except SSL.Error as error:
            raise MediaPeerError("The avatar media handshake failed.") from error

        def session(index: int, kind: int) -> pylibsrtp.Session:
            salt = 2 * key_size + index * salt_size
            key = material[index * key_size : (index + 1) * key_size]
            policy = pylibsrtp.Policy(
                key=key + material[salt : salt + salt_size], ssrc_type=kind, srtp_profile=profile
            )
            policy.allow_repeat_tx = True
            policy.window_size = 1024
            return pylibsrtp.Session(policy)

        # The client's keys come first in the exported block.
        self.established = True
        return (
            session(0 if not client else 1, pylibsrtp.Policy.SSRC_ANY_INBOUND),
            session(0 if client else 1, pylibsrtp.Policy.SSRC_ANY_OUTBOUND),
        )

    def received(self, data: bytes, send: Callable[[bytes], None]) -> None:
        """A record after the handshake: a retransmitted flight or the peer's closing alert."""
        try:
            self._connection.bio_write(data)
            self._connection.recv(1500)
        except SSL.ZeroReturnError:
            self.closed = True
        except SSL.WantReadError:
            pass
        except SSL.Error:
            return
        self.flush(send)

    def flush(self, send: Callable[[bytes], None]) -> None:
        pending = bytearray()
        with suppress(SSL.WantReadError):
            while True:
                pending += self._connection.bio_read(8192)
        # The memory BIO joins records, so split on record boundaries and never mid-record.
        datagram = bytearray()
        offset = 0
        while offset + 13 <= len(pending):
            end = offset + 13 + int.from_bytes(pending[offset + 11 : offset + 13])
            if datagram and len(datagram) + end - offset > _DTLS_MTU:
                send(bytes(datagram))
                datagram.clear()
            datagram += pending[offset:end]
            offset = end
        if datagram:
            send(bytes(datagram))

    def close(self, send: Callable[[bytes], None]) -> None:
        if self.established and not self.closed:
            with suppress(SSL.Error):
                self._connection.shutdown()
                self.flush(send)
        self.closed = True


# ---------------------------------------------------------------------------------------------
# Peer


@dataclass(slots=True)
class PeerCounters:
    packets: int = 0
    access_units: int = 0
    dropped_units: int = 0
    pictures: int = 0
    replaced_pictures: int = 0
    lost: int = 0
    key_frame_requests: int = 0
    retransmit_requests: int = 0


class MediaPeer:
    """One receive-only audio and video connection. Audio is discarded unread."""

    def __init__(
        self,
        limits: VideoLimits = DEFAULT_LIMITS,
        *,
        local_address: str | None = None,
        decoder_library: str | None = None,
    ) -> None:
        self.limits = limits
        self.counters = PeerCounters()
        self._local_address = local_address
        self._library = decoder_library
        self._allow_private = False
        self._ice: _GuardedConnection | None = None
        self._dtls = _Dtls()
        self._dtls_client = True
        self._fingerprint: str | None = None
        self._offered = False
        self._rx: pylibsrtp.Session | None = None
        self._tx: pylibsrtp.Session | None = None
        self._payload = -1
        self._key_frames = False
        self._retransmits = False
        self._source = secrets.randbits(32) or 1
        self._reception = _Reception()
        self._have_source = False
        self._assembler = H264Assembler(self._access_unit)
        self._reorder = Reorder(self._assembler.push, self._reordering_lost, self._missing)
        self._missing_now: list[int] = []
        self._want_key_frame = False
        self._outbox: list[bytes] = []
        self._wake = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []
        self._worker: asyncio.subprocess.Process | None = None
        self._dropping = False
        self._speaking: Callable[[], bool | None] | None = None
        self._picture: AvatarFrame | None = None
        self._pictured = asyncio.Event()
        self._ended = False
        self._closed = False
        self._connected = False

    # -- gathering ----------------------------------------------------------------------------

    async def gather_ice(
        self,
        servers: tuple[IceServer, ...],
        *,
        allow_private_network: bool,
        total_timeout_seconds: float,
        post_success_grace_seconds: float,
    ) -> None:
        """Bind the default-route address and ask every allowed server for a candidate.

        Servers run in parallel. After the first answer the rest get only the grace period:
        one working candidate is enough and the call waits on this before it can show a face.
        """
        if self._ice is not None:
            raise MediaPeerError("ICE candidates were already gathered.")
        self._allow_private = allow_private_network
        local = self._local_address or default_route_address()
        ice = _GuardedConnection(allow_private_network, self._datagram)
        self._ice = ice
        candidates = await ice.get_component_candidates(component=1, addresses=[local])
        base = ice.base_protocol()
        if base is None:
            raise MediaPeerError("No local media address is available.")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + total_timeout_seconds
        pending = {
            asyncio.create_task(self._gather_server(ice, base, found, server))
            for server in servers[:_MAX_ICE_SERVERS]
            if (found := _ice_server(server.url)) is not None
        }
        try:
            while pending:
                done, pending = await asyncio.wait(
                    pending,
                    timeout=max(0.0, deadline - loop.time()),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not done:
                    break
                for task in done:
                    candidate = task.result()
                    if candidate is not None:
                        candidates.append(candidate)
                        deadline = min(deadline, loop.time() + post_success_grace_seconds)
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        ice.set_gathered(candidates)

    async def _gather_server(
        self,
        ice: _GuardedConnection,
        base: aioice_ice.StunProtocol,
        server: _Server,
        named: IceServer,
    ) -> aioice.Candidate | None:
        try:
            address = await _resolve(server.host, server.port, self._allow_private)
            if address is None:
                return None
            async with asyncio.timeout(_SERVER_SECONDS):
                if not server.relay:
                    found, _ = await aioice_ice.server_reflexive_candidate(
                        base, (address, server.port)
                    )
                    return found
                if not named.username or not named.credential:
                    return None
                found, protocol = await aioice_ice.relayed_candidate(
                    component=1,
                    hide_related_address=True,
                    protocol_factory=lambda: aioice_ice.StunProtocol(ice),
                    turn_server=(address, server.port),
                    turn_username=named.username,
                    turn_password=named.credential,
                    turn_ssl=False,
                    turn_transport=server.transport,
                )
                ice.add_relay(protocol)
                return found
        except (OSError, TimeoutError, ValueError, aioice.stun.TransactionError):
            # One unreachable server must not cost the call its face.
            return None

    # -- negotiation --------------------------------------------------------------------------

    def _transport_lines(self, setup: str) -> list[str]:
        ice = self._require_ice()
        lines = [
            f"a=ice-ufrag:{ice.local_username}",
            f"a=ice-pwd:{ice.local_password}",
            f"a=fingerprint:{self._dtls.fingerprint}",
            f"a=setup:{setup}",
        ]
        # A private address is never advertised to the provider.
        lines += [
            "a=candidate:" + candidate.to_sdp()
            for candidate in ice.local_candidates
            if allowed_address(candidate.host, self._allow_private)
        ]
        lines.append("a=end-of-candidates")
        return lines

    async def create_offer(self) -> str:
        """Offer to receive Opus audio and one constrained-baseline H.264 stream."""
        self._require_ice().ice_controlling = True
        self._offered = True
        self._payload = 102
        transport = self._transport_lines("actpass")
        lines = [
            "v=0",
            f"o=- {secrets.randbits(62)} 2 IN IP4 127.0.0.1",
            "s=-",
            "t=0 0",
            "a=group:BUNDLE 0 1",
            "a=msid-semantic: WMS",
            "m=audio 9 UDP/TLS/RTP/SAVPF 111",
            "c=IN IP4 0.0.0.0",
            "a=rtcp:9 IN IP4 0.0.0.0",
            *transport,
            "a=mid:0",
            "a=recvonly",
            "a=rtcp-mux",
            "a=rtpmap:111 opus/48000/2",
            "a=fmtp:111 minptime=10;useinbandfec=1",
            "m=video 9 UDP/TLS/RTP/SAVPF 102",
            "c=IN IP4 0.0.0.0",
            "a=rtcp:9 IN IP4 0.0.0.0",
            *transport,
            "a=mid:1",
            "a=recvonly",
            "a=rtcp-mux",
            "a=rtcp-rsize",
            "a=rtpmap:102 H264/90000",
            "a=rtcp-fb:102 nack",
            "a=rtcp-fb:102 nack pli",
            "a=fmtp:102 level-asymmetry-allowed=1;packetization-mode=1;profile-level-id=42e01f",
        ]
        return "\r\n".join(lines) + "\r\n"

    async def accept_answer(self, sdp: str) -> None:
        if not self._offered or self._fingerprint is not None:
            raise MediaPeerError("No offer is waiting for an answer.")
        remote = _parse(sdp)
        video = next((m for m in remote.media if m.kind == "video" and m.port), None)
        payload = _h264_payload(video) if video else None
        if video is None or payload is None or not video.sends:
            raise MediaPeerError("The avatar provider answered without H.264 video.")
        self._select(video, payload)
        setup = remote.first("setup")
        if setup not in {"active", "passive"}:
            raise MediaPeerError("The avatar provider returned invalid SDP.")
        self._dtls_client = setup == "passive"
        await self._remote(remote)

    async def create_answer(self, sdp: str) -> str:
        """Answer a provider's offer: receive its H.264 and audio, refuse everything else."""
        if self._offered or self._fingerprint is not None:
            raise MediaPeerError("The media peer is already negotiating.")
        ice = self._require_ice()
        remote = _parse(sdp)
        setup = remote.first("setup") or "actpass"
        if setup not in {"actpass", "active", "passive"}:
            raise MediaPeerError("The avatar provider returned invalid SDP.")
        self._dtls_client = setup != "active"
        ice.ice_controlling = remote.session.has("ice-lite")
        ice.remote_is_lite = ice.ice_controlling
        transport = self._transport_lines("active" if self._dtls_client else "passive")
        sections: list[str] = []
        accepted: list[str] = []
        chosen = False
        for index, media in enumerate(remote.media):
            mid = media.value("mid") or str(index)
            payload: str | None = None
            if media.port and media.sends and media.kind == "video" and not chosen:
                payload = _h264_payload(media)
            elif media.port and media.sends and media.kind == "audio":
                payload = next((p for p in media.payloads if media.codec(p)), None)
            if payload is None:
                sections += [
                    f"m={media.kind} 0 {media.protocol} {media.payloads[0]}",
                    "c=IN IP4 0.0.0.0",
                    f"a=mid:{mid}",
                    "a=inactive",
                ]
                continue
            accepted.append(mid)
            sections += [
                f"m={media.kind} 9 {media.protocol} {payload}",
                "c=IN IP4 0.0.0.0",
                "a=rtcp:9 IN IP4 0.0.0.0",
                *transport,
                f"a=mid:{mid}",
                "a=recvonly",
                "a=rtcp-mux",
                f"a=rtpmap:{payload} {media.codec(payload)}",
            ]
            if media.has("rtcp-rsize"):
                sections.append("a=rtcp-rsize")
            form = next((a for a in media.attributes if a.startswith(f"fmtp:{payload} ")), None)
            if form:
                sections.append("a=" + form)
            if media.kind == "video":
                chosen = True
                self._select(media, payload)
                sections += [
                    f"a=rtcp-fb:{payload} {kind}"
                    for kind in ("nack", "nack pli")
                    if media.feedback(payload, kind)
                ]
        if not chosen:
            raise MediaPeerError("Talking Avatar offered an unsupported video format.")
        await self._remote(remote)
        lines = [
            "v=0",
            f"o=- {secrets.randbits(62)} 2 IN IP4 127.0.0.1",
            "s=-",
            "t=0 0",
            "a=group:BUNDLE " + " ".join(accepted),
            "a=msid-semantic: WMS",
            *sections,
        ]
        return "\r\n".join(lines) + "\r\n"

    def _select(self, media: _Media, payload: str) -> None:
        try:
            self._payload = int(payload)
        except ValueError as error:
            raise MediaPeerError("The avatar provider returned invalid SDP.") from error
        if not 0 <= self._payload < 128 or 64 <= self._payload < 96:
            raise MediaPeerError("The avatar provider returned invalid SDP.")
        self._key_frames = media.feedback(payload, "nack pli")
        self._retransmits = media.feedback(payload, "nack")

    async def _remote(self, remote: _Description) -> None:
        ice = self._require_ice()
        username, password = remote.first("ice-ufrag"), remote.first("ice-pwd")
        fingerprint = remote.first("fingerprint")
        if not username or not password or not fingerprint:
            raise MediaPeerError("The avatar provider returned invalid SDP.")
        ice.remote_username, ice.remote_password = username, password
        if remote.session.has("ice-lite"):
            ice.remote_is_lite = True
        self._fingerprint = fingerprint
        for value in remote.candidates()[:_MAX_CANDIDATES]:
            candidate = allowed_candidate(value, self._allow_private)
            if candidate is not None:
                await ice.add_remote_candidate(candidate)
        await ice.add_remote_candidate(None)

    # -- media --------------------------------------------------------------------------------

    async def connect(self) -> None:
        """Establish ICE, prove the peer's identity over DTLS and start receiving."""
        ice = self._require_ice()
        if self._fingerprint is None or self._connected:
            raise MediaPeerError("The media peer has no remote description.")
        starting = asyncio.create_task(self._start_worker())
        try:
            try:
                await ice.connect()
            except ConnectionError as error:
                raise MediaPeerError("The avatar media path could not be established.") from error
            selected = ice.selected_remote()
            if selected is None or not allowed_address(selected, self._allow_private):
                raise MediaPeerError("The avatar media path uses an address that is not allowed.")
            self._tasks.append(asyncio.create_task(self._send_loop(ice)))
            async with asyncio.timeout(_DTLS_SECONDS):
                self._rx, self._tx = await self._dtls.handshake(
                    self._dtls_client, self._send, self._fingerprint
                )
            await starting
        except BaseException:
            starting.cancel()
            await asyncio.gather(starting, return_exceptions=True)
            raise
        self._connected = True
        self._want_key_frame = True
        self._tasks.append(asyncio.create_task(self._watch(ice)))
        self._wake.set()

    async def video(
        self, speaking: Callable[[], bool | None] | None = None
    ) -> AsyncGenerator[AvatarFrame]:
        """Yield the newest picture. A picture nobody took is replaced, never queued."""
        self._speaking = speaking
        while True:
            await self._pictured.wait()
            self._pictured.clear()
            picture, self._picture = self._picture, None
            if picture is not None:
                yield picture
            elif self._ended:
                return

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._finish()
        ice, worker = self._ice, self._worker
        tasks, self._tasks = self._tasks, []
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            if ice is not None:
                with suppress(ConnectionError, OSError):
                    self._dtls.close(self._outbox.append)
                    for data in self._outbox:
                        await ice.sendto(data, 1)
        finally:
            self._outbox.clear()
            self._rx = self._tx = None
            try:
                if worker is not None:
                    await _stop(worker)
            finally:
                if ice is not None:
                    await ice.close()

    def _require_ice(self) -> _GuardedConnection:
        if self._ice is None or self._closed:
            raise MediaPeerError("ICE candidates were not gathered.")
        return self._ice

    def _finish(self) -> None:
        self._ended = True
        self._pictured.set()

    async def _watch(self, ice: _GuardedConnection) -> None:
        # Consent checks close the connection when the peer stops answering.
        try:
            await ice.get_event()
        finally:
            self._finish()

    def _send(self, data: bytes) -> None:
        if len(self._outbox) < 256:
            self._outbox.append(data)
            self._wake.set()

    async def _send_loop(self, ice: _GuardedConnection) -> None:
        """The one place that writes to the network: handshake flights and RTCP feedback."""
        loop = asyncio.get_running_loop()
        reported = loop.time()
        try:
            while True:
                with suppress(TimeoutError):
                    async with asyncio.timeout(_REPORT_SECONDS):
                        await self._wake.wait()
                self._wake.clear()
                outgoing, self._outbox = self._outbox, []
                now = loop.time()
                tx = self._tx
                if tx is not None and self._have_source:
                    missing, self._missing_now = self._missing_now, []
                    key_frame, self._want_key_frame = self._want_key_frame, False
                    if missing or key_frame or now - reported >= _REPORT_SECONDS:
                        reported = now
                        report = self._reception.report(self._source, time.monotonic())
                        if missing and self._retransmits:
                            self.counters.retransmit_requests += 1
                            report += negative_acknowledgement(
                                self._source, self._reception.source, missing
                            )
                        if key_frame and self._key_frames:
                            self.counters.key_frame_requests += 1
                            report += picture_loss(self._source, self._reception.source)
                        outgoing.append(tx.protect_rtcp(report))
                for data in outgoing:
                    await ice.sendto(data, 1)
        except (ConnectionError, OSError, pylibsrtp.Error):
            self._finish()

    def _datagram(self, data: bytes) -> None:
        if len(data) < 12:
            return
        first = data[0]
        if 127 < first < 192:
            rx = self._rx
            if rx is None:
                return
            kind = data[1] & 0x7F
            if 64 <= kind < 96:
                with suppress(pylibsrtp.Error):
                    self._control(rx.unprotect_rtcp(data))
            elif kind == self._payload:
                # Every other payload, audio included, is dropped here without being decrypted.
                try:
                    packet = rx.unprotect(data)
                except pylibsrtp.Error:
                    return
                self._packet(packet)
        elif 19 < first < 64:
            if self._dtls.established:
                self._dtls.received(data, self._send)
                if self._dtls.closed:
                    self._finish()
            else:
                with suppress(asyncio.QueueFull):
                    self._dtls.incoming.put_nowait(data)

    def _packet(self, packet: bytes) -> None:
        first = packet[0]
        offset = 12 + 4 * (first & 0x0F)
        end = len(packet)
        if first & 0x10:
            if offset + 4 > end:
                return
            offset += 4 + 4 * ((packet[offset + 2] << 8) | packet[offset + 3])
        if first & 0x20:
            end -= packet[-1]
        if offset >= end:
            return
        sequence, timestamp, source = struct.unpack_from("!HII", packet, 2)
        now = time.monotonic()
        reception = self._reception
        if not self._have_source or source != reception.source:
            # A new source restarts the sequence space; nothing of the old one can be finished.
            if self._have_source:
                self._reorder.reset()
                self._assembler.lost()
            self._have_source = True
            reception.start(source, sequence)
        reception.packet(sequence, timestamp, now)
        self.counters.packets += 1
        self._reorder.push(sequence, packet[offset:end], timestamp, bool(packet[1] & 0x80), now)

    def _control(self, packet: bytes) -> None:
        offset = 0
        while offset + 8 <= len(packet):
            kind = packet[offset + 1]
            size = 4 * (((packet[offset + 2] << 8) | packet[offset + 3]) + 1)
            if kind == 200 and offset + 16 <= len(packet):
                source, seconds, fraction = struct.unpack_from("!III", packet, offset + 4)
                if source == self._reception.source:
                    self._reception.sender_report = ((seconds & 0xFFFF) << 16) | (fraction >> 16)
                    self._reception.sender_report_at = time.monotonic()
            offset += size

    def _reordering_lost(self) -> None:
        self.counters.lost += 1
        self._assembler.lost()

    def _missing(self, sequences: list[int]) -> None:
        if self._retransmits and len(self._missing_now) < 256:
            self._missing_now += sequences
            self._wake.set()

    def _request_key_frame(self) -> None:
        self._want_key_frame = True
        self._wake.set()

    def _access_unit(self, access_unit: bytes, timestamp: int, damaged: bool) -> None:
        worker = self._worker
        if worker is None or worker.stdin is None or worker.stdin.is_closing():
            return
        self.counters.access_units += 1
        backlog = worker.stdin.transport.get_write_buffer_size()
        if self._dropping or backlog > _WORKER_BACKLOG:
            # The decoder fell behind. Skip to the next keyframe instead of queueing stale video.
            if backlog > _WORKER_BACKLOG // 2 or not media_worker.is_key_frame(access_unit):
                self._dropping = True
                self.counters.dropped_units += 1
                self._request_key_frame()
                return
            self._dropping = False
            damaged = True
        flags = media_worker.FLAG_DAMAGED if damaged else 0
        speaking = self._speaking() if self._speaking else None
        if speaking is not None:
            flags |= media_worker.FLAG_SPEAKING_KNOWN | (
                media_worker.FLAG_SPEAKING if speaking else 0
            )
        worker.stdin.write(
            media_worker.ACCESS_UNIT_HEADER.pack(len(access_unit), timestamp, flags) + access_unit
        )

    # -- decoding worker ----------------------------------------------------------------------

    async def _start_worker(self) -> None:
        """Start the decoder in its own process with no environment and nothing inherited."""
        worker = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-B",
            str(Path(media_worker.__file__)),
            str(self.limits.max_edge),
            str(self.limits.frames_per_second),
            self._library or media_worker.library_path(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={},
            limit=1 << 20,
        )
        try:
            output = worker.stdout
            if output is None:
                raise MediaPeerError("The avatar video decoder did not start.")
            async with asyncio.timeout(_WORKER_START_SECONDS):
                header = await output.readexactly(media_worker.OUTPUT_HEADER.size)
            if media_worker.OUTPUT_HEADER.unpack(header)[0] != media_worker.OUTPUT_READY:
                raise MediaPeerError("The avatar video decoder did not start.")
        except (asyncio.IncompleteReadError, TimeoutError) as error:
            await _stop(worker)
            raise MediaPeerError("The avatar video decoder did not start.") from error
        except BaseException:
            await _stop(worker)
            raise
        if self._closed:
            await _stop(worker)
            return
        self._worker = worker
        self._tasks.append(asyncio.create_task(self._read_worker(output)))

    async def _read_worker(self, output: asyncio.StreamReader) -> None:
        try:
            while True:
                header = await output.readexactly(media_worker.OUTPUT_HEADER.size)
                kind, size, timestamp, flags = media_worker.OUTPUT_HEADER.unpack(header)
                if size > media_worker.MAX_ACCESS_UNIT:
                    return
                body = await output.readexactly(size) if size else b""
                if kind == media_worker.OUTPUT_KEY_FRAME_REQUEST:
                    self._request_key_frame()
                elif kind == media_worker.OUTPUT_PICTURE:
                    self.counters.pictures += 1
                    if self._picture is not None:
                        self.counters.replaced_pictures += 1
                    speaking = (
                        bool(flags & media_worker.FLAG_SPEAKING)
                        if flags & media_worker.FLAG_SPEAKING_KNOWN
                        else None
                    )
                    self._picture = AvatarFrame(body, timestamp, speaking)
                    self._pictured.set()
        except (asyncio.IncompleteReadError, OSError):
            return
        finally:
            self._finish()


async def _stop(worker: asyncio.subprocess.Process) -> None:
    if worker.stdin is not None:
        worker.stdin.close()
    if worker.returncode is None:
        with suppress(ProcessLookupError):
            worker.kill()
    await worker.wait()
