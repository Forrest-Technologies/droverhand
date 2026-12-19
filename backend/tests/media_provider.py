"""A sending WebRTC peer for loopback tests: the provider's side of an avatar call."""

from __future__ import annotations

import asyncio
import struct
from collections.abc import Callable
from contextlib import suppress

import aioice
import pylibsrtp

from drover.voice import media_worker
from drover.voice.media_peer import _Dtls, _parse

START = b"\x00\x00\x00\x01"


def nal_units(access_unit: bytes) -> list[bytes]:
    return [access_unit[start:end] for start, end in media_worker.nal_units(access_unit)]


def annex_b(access_unit: bytes) -> bytes:
    """The unit as the adapter rebuilds it: every NAL behind a four-byte start code."""
    return b"".join(START + unit for unit in nal_units(access_unit))


def payloads(access_unit: bytes, size: int = 1100) -> list[bytes]:
    """RTP payloads for one access unit: parameter sets in a STAP-A, large units as FU-A."""
    units = nal_units(access_unit)
    found: list[bytes] = []
    small = [unit for unit in units if unit[0] & 0x1F in (7, 8)]
    if len(small) > 1:
        found.append(
            bytes((0x78,)) + b"".join(struct.pack("!H", len(unit)) + unit for unit in small)
        )
        units = [unit for unit in units if unit not in small]
    for unit in units:
        if len(unit) <= size:
            found.append(unit)
            continue
        indicator, kind, body = (unit[0] & 0xE0) | 28, unit[0] & 0x1F, unit[1:]
        pieces = [body[index : index + size] for index in range(0, len(body), size)]
        for index, piece in enumerate(pieces):
            flags = (0x80 if index == 0 else 0) | (0x40 if index == len(pieces) - 1 else 0)
            found.append(bytes((indicator, flags | kind)) + piece)
    return found


class ProviderPeer:
    """Sends H.264 over ICE and DTLS-SRTP on the loopback interface."""

    def __init__(self, *, payload: int = 102, feedback: bool = True) -> None:
        self.payload = payload
        self.feedback = feedback
        self.ice = aioice.Connection(ice_controlling=False, use_ipv6=False)
        self.dtls = _Dtls()
        self.source = 0x1234ABCD
        self.audio_source = 0x0A0D10
        self.sequence = 65_530
        self.control: asyncio.Queue[bytes] = asyncio.Queue()
        self.sent = 0
        self._client = False
        self._fingerprint = ""
        self._rx: pylibsrtp.Session | None = None
        self._tx: pylibsrtp.Session | None = None
        self._reader: asyncio.Task[None] | None = None
        self._outbox: list[bytes] = []
        self.drop: Callable[[int], bool] = lambda sequence: False

    async def _gather(self) -> list[str]:
        candidates = await self.ice.get_component_candidates(component=1, addresses=["127.0.0.1"])
        self.ice._local_candidates = candidates
        self.ice._local_candidates_start = self.ice._local_candidates_end = True
        return ["a=candidate:" + candidate.to_sdp() for candidate in candidates]

    def _section(self, kind: str, mid: str, setup: str, candidates: list[str]) -> list[str]:
        lines = [
            f"m={kind} 9 UDP/TLS/RTP/SAVPF {111 if kind == 'audio' else self.payload}",
            "c=IN IP4 0.0.0.0",
            f"a=ice-ufrag:{self.ice.local_username}",
            f"a=ice-pwd:{self.ice.local_password}",
            f"a=fingerprint:{self.dtls.fingerprint}",
            f"a=setup:{setup}",
            f"a=mid:{mid}",
            "a=sendonly",
            "a=rtcp-mux",
            *candidates,
        ]
        if kind == "audio":
            return [*lines, "a=rtpmap:111 opus/48000/2"]
        lines += [
            f"a=rtpmap:{self.payload} H264/90000",
            (
                f"a=fmtp:{self.payload} level-asymmetry-allowed=1;packetization-mode=1;"
                "profile-level-id=42e01f"
            ),
        ]
        if self.feedback:
            lines += [f"a=rtcp-fb:{self.payload} nack", f"a=rtcp-fb:{self.payload} nack pli"]
        return lines

    def _description(self, setup: str, candidates: list[str], extra: list[str]) -> str:
        return (
            "\r\n".join(
                [
                    "v=0",
                    "o=- 1 2 IN IP4 127.0.0.1",
                    "s=-",
                    "t=0 0",
                    "a=group:BUNDLE 0 1",
                    *self._section("audio", "0", setup, candidates),
                    *self._section("video", "1", setup, candidates),
                    *extra,
                ]
            )
            + "\r\n"
        )

    async def _remote(self, sdp: str) -> str:
        remote = _parse(sdp)
        self.ice.remote_username = remote.first("ice-ufrag")
        self.ice.remote_password = remote.first("ice-pwd")
        self._fingerprint = remote.first("fingerprint") or ""
        for value in remote.candidates():
            await self.ice.add_remote_candidate(
                aioice.Candidate.from_sdp(value.removeprefix("candidate:"))
            )
        await self.ice.add_remote_candidate(None)
        return remote.first("setup") or ""

    async def answer(self, offer: str, *, extra: tuple[str, ...] = ()) -> str:
        """Answer the avatar adapter's offer, as Simli does."""
        candidates = await self._gather()
        await self._remote(offer)
        self._client = True
        return self._description("active", [*candidates, *extra], [])

    async def offer(self, *, extra: tuple[str, ...] = ()) -> str:
        """Offer video to the avatar adapter, as Talking Avatar does."""
        self.ice.ice_controlling = True
        candidates = await self._gather()
        return self._description(
            "actpass",
            candidates,
            ["m=application 9 UDP/DTLS/SCTP webrtc-datachannel", "a=mid:2", *extra],
        )

    async def accept(self, answer: str) -> None:
        self._client = await self._remote(answer) == "passive"

    async def connect(self) -> None:
        await self.ice.connect()
        self._reader = asyncio.create_task(self._read())

        def send(data: bytes) -> None:
            self._outbox.append(data)

        handshake = asyncio.create_task(self.dtls.handshake(self._client, send, self._fingerprint))
        while not handshake.done():
            await asyncio.sleep(0.005)
            outgoing, self._outbox = self._outbox, []
            for data in outgoing:
                await self.ice.sendto(data, 1)
        self._rx, self._tx = handshake.result()
        for data in self._outbox:
            await self.ice.sendto(data, 1)

    async def _read(self) -> None:
        with suppress(ConnectionError):
            while True:
                data = await self.ice.recv()
                if 19 < data[0] < 64:
                    self.dtls.incoming.put_nowait(data)
                elif self._rx is not None and 127 < data[0] < 192:
                    self.control.put_nowait(self._rx.unprotect_rtcp(data))

    async def send_video(self, payload: bytes, timestamp: int, marker: bool) -> None:
        assert self._tx is not None
        self.sequence = (self.sequence + 1) & 0xFFFF
        if self.drop(self.sequence):
            return
        header = struct.pack(
            "!BBHII",
            0x80,
            self.payload | (0x80 if marker else 0),
            self.sequence,
            timestamp & 0xFFFFFFFF,
            self.source,
        )
        self.sent += 1
        await self.ice.sendto(self._tx.protect(header + payload), 1)

    async def send_access_unit(self, access_unit: bytes, timestamp: int) -> None:
        parts = payloads(access_unit)
        for index, part in enumerate(parts):
            await self.send_video(part, timestamp, index == len(parts) - 1)

    async def send_audio(self, timestamp: int) -> None:
        assert self._tx is not None
        header = struct.pack("!BBHII", 0x80, 111, timestamp & 0xFFFF, timestamp, self.audio_source)
        await self.ice.sendto(self._tx.protect(header + bytes(40)), 1)

    async def feedback_kinds(self, seconds: float = 0.5) -> set[tuple[int, int]]:
        """The (packet type, format) pairs of RTCP received within the window."""
        kinds: set[tuple[int, int]] = set()
        with suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                while True:
                    packet = await self.control.get()
                    offset = 0
                    while offset + 4 <= len(packet):
                        kinds.add((packet[offset + 1], packet[offset] & 0x1F))
                        offset += 4 * (struct.unpack_from("!H", packet, offset + 2)[0] + 1)
        return kinds

    async def close(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            await asyncio.gather(self._reader, return_exceptions=True)
        await self.ice.close()
