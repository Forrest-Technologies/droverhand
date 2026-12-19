"""The receiving end of a live face: addresses it may talk to, packets, and a real loopback call."""

from __future__ import annotations

import asyncio
import base64
import io
import itertools
import os
import struct
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress

import pytest
from media_provider import ProviderPeer, annex_b, payloads
from PIL import Image

from drover.voice.avatar_signaling import AvatarFrame, IceServer
from drover.voice.media_peer import (
    H264Assembler,
    MediaPeer,
    MediaPeerError,
    Reorder,
    _ice_server,
    _resolve,
    allowed_address,
    allowed_candidate,
    negative_acknowledgement,
    picture_loss,
)
from drover.voice.media_worker import NARROW_LIMITS, VideoLimits
from drover.voice.providers import voice_providers_from_environment

RED = base64.b64decode(
    "AAAAAWdCwArZCWwEQAAAAwBAAAAHo8SJkgAAAAFoy4PLIAAAAWWIhAS8RigACovHAAEo2OAAL60nXXg="
)
WIDE_RED = base64.b64decode(
    "AAAAAWdCwB7cGf4jARAAAAMAEAAAAwMg8WL4AAAAAWjODyyAAAABZYiEBLxGKAAKi8cAAS"
    "jY4AAvrScnJycnJycnJycnJycnJycnJycnJycnJycnJ4A="
)
# The same red keyframe with its parameter sets, as one STAP-A packet.
STAP_A = base64.b64decode(
    "eAAVZ0LACtkJbARAAAADAEAAAAejxImSAAVoy4PLIAAWZYiEBLxGKAAKi8cAASjY4AAvrSddeA=="
)

REFUSED = [
    "127.0.0.1",
    "10.1.2.3",
    "172.16.0.1",
    "172.31.255.255",
    "192.168.1.1",
    "169.254.169.254",
    "100.64.0.1",
    "0.0.0.0",  # noqa: S104 - an address under test, nothing binds to it
    "224.0.0.1",
    "255.255.255.255",
    "::1",
    "::",
    "fe80::1",
    "fc00::1",
    "fd12:3456::1",
    "::ffff:127.0.0.1",
    "::ffff:10.0.0.1",
    "::ffff:169.254.169.254",
    "64:ff9b:1::1",
    "64:ff9b::a00:1",
    "2002:a00:1::1",
    "ff02::1",
]
PUBLIC = ["93.184.216.34", "8.8.8.8", "172.15.255.255", "172.32.0.1", "100.63.255.255"]


@pytest.mark.parametrize("address", REFUSED)
def test_a_private_loopback_link_local_or_wrapped_private_address_is_refused(address: str) -> None:
    assert not allowed_address(address, False)
    assert allowed_candidate(f"candidate:1 1 udp 2130706431 {address} 5000 typ host", False) is None
    # Only a deployment that allows private networks, as a development one does, may use it.
    assert allowed_address(address, True)


@pytest.mark.parametrize("address", PUBLIC)
def test_a_public_address_is_not_refused(address: str) -> None:
    assert allowed_address(address, False)
    candidate = allowed_candidate(f"candidate:1 1 udp 2130706431 {address} 5000 typ host", False)
    assert candidate is not None and candidate.host == address


@pytest.mark.parametrize(
    "value",
    [
        # A name is never resolved: a local network name would be answered by the server's own network.
        "candidate:1 1 udp 2130706431 4f2a6c1e-8f0c-4c1e-9d0b-6f0d6c1e8f0c.local 5000 typ host",
        "candidate:1 1 udp 2130706431 media.example.com 5000 typ host",
        "candidate:1 1 tcp 2130706431 93.184.216.34 9 typ host tcptype active",
        "candidate:1 2 udp 2130706431 93.184.216.34 5000 typ host",
        "candidate:1 1 udp 2130706431 93.184.216.34 0 typ host",
        "candidate:1 1 udp 2130706431 93.184.216.34 70000 typ host",
        "candidate:1 1 udp",
        "candidate:" + "1" * 600,
        "",
    ],
)
def test_candidates_that_are_names_tcp_another_component_or_malformed_are_dropped(
    value: str,
) -> None:
    assert allowed_candidate(value, False) is None
    assert allowed_candidate(value, True) is None


def test_ice_server_addresses_are_read_strictly() -> None:
    default = _ice_server("stun:stun.example.com")
    assert default is not None and (default.port, default.transport) == (3478, "udp")
    found = _ice_server("stun:stun.example.com:19302")
    assert found is not None and (found.relay, found.host, found.port) == (
        False,
        "stun.example.com",
        19302,
    )
    relay = _ice_server("TURN:turn.example.com:443?transport=tcp")
    assert relay is not None and (relay.relay, relay.port, relay.transport) == (True, 443, "tcp")
    literal = _ice_server("turn:[2001:db8::1]:3478")
    assert literal is not None and literal.host == "2001:db8::1"
    for refused in (
        "turns:turn.example.com:5349",
        "stun:stun.example.com?transport=tcp",
        "turn:turn.example.com?transport=sctp",
        "stun:",
        "stun:host:port",
        "stun:host:0",
        "stun:host:65536",
        "http://stun.example.com",
        "",
    ):
        assert _ice_server(refused) is None


async def test_an_ice_server_at_a_refused_address_is_never_contacted() -> None:
    for host in ("127.0.0.1", "169.254.169.254", "10.0.0.8", "localhost", "::1", "2001:db8::1"):
        assert await _resolve(host, 3478, False) is None
    assert await _resolve("93.184.216.34", 3478, False) == "93.184.216.34"
    assert await _resolve("127.0.0.1", 3478, True) == "127.0.0.1"
    assert await _resolve("bad host name", 3478, True) is None


def _units(packets: list[tuple[bytes, int, bool]]) -> list[tuple[bytes, int, bool]]:
    found: list[tuple[bytes, int, bool]] = []
    assembler = H264Assembler(
        lambda unit, timestamp, damaged: found.append((unit, timestamp, damaged))
    )
    for payload, timestamp, marker in packets:
        assembler.push(payload, timestamp, marker)
    return found


def test_a_stap_a_packet_becomes_the_annex_b_access_unit_it_carries() -> None:
    assert _units([(STAP_A, 3000, True)]) == [(annex_b(RED), 3000, False)]


def test_fragments_are_put_back_together_and_a_unit_ends_at_its_marker_or_a_new_timestamp() -> None:
    parts = payloads(annex_b(RED), size=7)
    assert len(parts) >= 4 and parts[0][0] & 0x1F == 24 and parts[1][0] & 0x1F == 28
    marked = [(part, 9000, index == len(parts) - 1) for index, part in enumerate(parts)]
    assert _units(marked) == [(annex_b(RED), 9000, False)]
    unmarked = [(part, 9000, False) for part in parts] + [(STAP_A, 12_000, True)]
    assert _units(unmarked) == [(annex_b(RED), 9000, False), (annex_b(RED), 12_000, False)]


def test_a_unit_with_a_missing_or_malformed_part_is_dropped_and_the_next_is_marked_damaged() -> (
    None
):
    parts = payloads(annex_b(RED), size=7)
    without_start = [(part, 9000, index == len(parts) - 1) for index, part in enumerate(parts)]
    del without_start[1]
    assert _units([*without_start, (STAP_A, 12_000, True)]) == [(annex_b(RED), 12_000, True)]
    without_end = [(part, 9000, False) for part in parts[:-1]]
    assert _units([*without_end, (STAP_A, 12_000, True)]) == [(annex_b(RED), 12_000, True)]
    for malformed in (
        b"\x78\x00\x09\x67",
        b"\x78\x00\x00",
        b"\x1d\x00\x00",
        b"\x00\x01",
        b"\x7c\x85",
    ):
        assert _units([(malformed, 1, True), (STAP_A, 2, True)]) == [(annex_b(RED), 2, True)]
    assembler_units: list[tuple[bytes, int, bool]] = []
    assembler = H264Assembler(lambda *unit: assembler_units.append(unit))
    assembler.push(parts[0], 1, False)
    assembler.lost()
    assembler.push(STAP_A, 2, True)
    assembler.push(STAP_A, 3, True)
    assert assembler_units == [(annex_b(RED), 2, True), (annex_b(RED), 3, False)]


def test_an_access_unit_larger_than_the_decoder_accepts_is_dropped() -> None:
    start = bytes((0x7C, 0x85)) + bytes(1 << 20)
    middle = bytes((0x7C, 0x05)) + bytes(1 << 20)
    packets = [(start, 1, False)] + [(middle, 1, False)] * 4 + [(bytes((0x7C, 0x45)), 1, True)]
    assert _units([*packets, (STAP_A, 2, True)]) == [(annex_b(RED), 2, True)]


class Sequenced:
    def __init__(self) -> None:
        self.delivered: list[int] = []
        self.lost = 0
        self.asked: list[int] = []
        self.reorder = Reorder(
            lambda payload, timestamp, marker: self.delivered.append(payload[0] << 8 | payload[1]),
            self._lost,
            self.asked.extend,
        )

    def _lost(self) -> None:
        self.lost += 1

    def push(self, *sequences: int, now: float = 0.0) -> None:
        for sequence in sequences:
            self.reorder.push(sequence, struct.pack("!H", sequence), 0, False, now)


def test_packets_are_delivered_in_order_across_the_sequence_wrap_and_duplicates_are_dropped() -> (
    None
):
    stream = Sequenced()
    stream.push(65_534, 0, 65_535, 65_535, 1, 65_534, 3, 2, 2)
    assert stream.delivered == [65_534, 65_535, 0, 1, 2, 3]
    assert stream.lost == 0 and stream.asked == [65_535, 2]


def test_a_missing_packet_is_asked_for_once_and_given_up_after_a_tenth_of_a_second() -> None:
    stream = Sequenced()
    stream.push(10, 12, 13, now=0.0)
    stream.push(15, now=0.05)
    assert stream.delivered == [10] and stream.asked == [11, 14] and stream.lost == 0
    # The retransmission arrives: everything up to the next hole is delivered.
    stream.push(11, now=0.06)
    assert stream.delivered == [10, 11, 12, 13] and stream.asked == [11, 14]
    stream.push(16, now=0.2)
    assert stream.delivered == [10, 11, 12, 13, 15, 16] and stream.lost == 1
    assert stream.asked == [11, 14]


def test_a_gap_too_wide_to_wait_for_is_skipped_at_once() -> None:
    stream = Sequenced()
    stream.push(1, 100)
    assert stream.delivered == [1, 100] and stream.lost == 1 and stream.asked == []
    stream.push(2)
    assert stream.delivered == [1, 100]
    many = Sequenced()
    many.push(0, *range(2, 60, 1))
    assert many.delivered == [0] and many.asked == [1]
    many.reorder.reset()
    many.push(500, 501)
    assert many.delivered == [0, 500, 501]


def test_feedback_packets_name_the_sender_the_source_and_each_missing_packet() -> None:
    assert picture_loss(7, 9) == struct.pack("!BBHII", 0x81, 206, 2, 7, 9)
    lost = negative_acknowledgement(7, 9, [65_534, 65_535, 0, 14, 40])
    kind, packet_type, words, sender, source = struct.unpack_from("!BBHII", lost)
    assert (kind, packet_type, sender, source) == (0x81, 205, 7, 9) and words == 2 + 2
    entries = [struct.unpack_from("!HH", lost, 12 + 4 * index) for index in range(2)]
    # 65534, then a mask naming +1, +2 and +16; 40 is too far and starts its own entry.
    assert entries == [(65_534, 0b1000000000000011), (40, 0)]


# ---------------------------------------------------------------------------------------------
# A real call on the loopback interface: ICE, DTLS, SRTP and the decoding process.


@pytest.fixture(autouse=True)
async def deadline() -> AsyncIterator[None]:
    async with asyncio.timeout(30):
        yield


def _children() -> set[int]:
    with suppress(OSError), open(f"/proc/self/task/{os.getpid()}/children") as listing:
        return {int(item) for item in listing.read().split()}
    return set()


def _sockets() -> int:
    return sum(1 for name in os.listdir("/proc/self/fd") if _link(name).startswith("socket:"))


def _link(name: str) -> str:
    with suppress(OSError):
        return os.readlink(f"/proc/self/fd/{name}")
    return ""


class Loopback:
    def __init__(self, peer: MediaPeer, provider: ProviderPeer) -> None:
        self.peer = peer
        self.provider = provider
        self.timestamp = 90_000
        self._sending: asyncio.Task[None] | None = None

    async def send(self, unit: bytes = RED, *, audio: bool = True) -> None:
        self.timestamp += 3600
        await self.provider.send_access_unit(unit, self.timestamp)
        if audio:
            await self.provider.send_audio(self.timestamp)

    def stream(self, unit: Callable[[], bytes] = lambda: RED) -> None:
        async def run() -> None:
            while True:
                await self.send(unit())
                await asyncio.sleep(0.01)

        self._sending = asyncio.create_task(run())

    async def stop(self) -> None:
        if self._sending:
            self._sending.cancel()
            await asyncio.gather(self._sending, return_exceptions=True)
            self._sending = None


@asynccontextmanager
async def call(
    *, offering: bool = True, limits: VideoLimits | None = None, feedback: bool = True
) -> AsyncIterator[Loopback]:
    peer = (
        MediaPeer(limits, local_address="127.0.0.1")
        if limits
        else MediaPeer(local_address="127.0.0.1")
    )
    provider = ProviderPeer(feedback=feedback)
    loop = Loopback(peer, provider)
    try:
        await peer.gather_ice(
            (), allow_private_network=True, total_timeout_seconds=1, post_success_grace_seconds=0.1
        )
        if offering:
            # As Simli does: the adapter offers and the provider answers.
            await peer.accept_answer(await provider.answer(await peer.create_offer()))
        else:
            # As Talking Avatar does: the provider offers video and a data channel.
            await provider.accept(await peer.create_answer(await provider.offer()))
        await asyncio.gather(peer.connect(), provider.connect())
        yield loop
    finally:
        await loop.stop()
        await peer.close()
        await provider.close()


async def _pictures(
    peer: MediaPeer, count: int, speaking: Callable[[], bool | None] | None = None
) -> list[AvatarFrame]:
    found: list[AvatarFrame] = []
    frames = peer.video(speaking)
    try:
        async for frame in frames:
            found.append(frame)
            if len(found) == count:
                break
    finally:
        await frames.aclose()
    return found


@pytest.mark.parametrize("offering", [True, False])
async def test_a_provider_sends_h264_and_audio_and_the_call_gets_timed_jpeg_pictures(
    offering: bool,
) -> None:
    talking = [True]
    async with call(offering=offering) as loop:
        loop.stream()
        first, second, third = await _pictures(loop.peer, 3, lambda: talking[0])
        image = Image.open(io.BytesIO(first.jpeg)).convert("RGB")
        assert image.size == (32, 32)
        red, green, blue = image.getpixel((16, 16))  # type: ignore[misc]
        assert red > 220 and green < 25 and blue < 25
        stamps = [frame.rtp_timestamp or 0 for frame in (first, second, third)]
        assert all(stamp and stamp % 3600 == 0 for stamp in stamps)
        assert stamps == sorted(stamps) and len(set(stamps)) == 3
        assert first.speaking is True
        # Pictures say whether the provider reported the face talking when they were received.
        talking[0] = False
        while (await _pictures(loop.peer, 1, lambda: talking[0]))[0].speaking is not False:
            pass
        counters = loop.peer.counters
        assert counters.pictures >= 4 and counters.lost == 0 and counters.dropped_units == 0
        # Reception reports go back; audio was dropped at the door and never decrypted as video.
        assert (201, 1) in await loop.provider.feedback_kinds(1.3)
        # The stream is still running, so the unit being received may be partway in: every
        # finished unit took all of its packets, and at most one unit is still arriving.
        parts = len(payloads(RED))
        assert 0 <= counters.packets - counters.access_units * parts < parts


async def test_large_units_arrive_as_fragments_and_a_narrow_client_gets_small_slow_pictures() -> (
    None
):
    async with call(limits=NARROW_LIMITS) as loop:
        assert len(payloads(WIDE_RED, 40)) > 2
        original = loop.provider.send_access_unit

        async def fragmented(unit: bytes, timestamp: int) -> None:
            parts = payloads(unit, 40)
            for index, part in enumerate(parts):
                await loop.provider.send_video(part, timestamp, index == len(parts) - 1)

        loop.provider.send_access_unit = fragmented  # type: ignore[method-assign,assignment]
        loop.stream(lambda: WIDE_RED)
        pictures = await _pictures(loop.peer, 3)
        loop.provider.send_access_unit = original  # type: ignore[method-assign]
        assert Image.open(io.BytesIO(pictures[0].jpeg)).size == (360, 2)
        stamps = [frame.rtp_timestamp or 0 for frame in pictures]
        # 15 pictures a second at most: 6000 ticks of the 90 kHz clock apart.
        assert all(later - earlier >= 6000 for earlier, later in itertools.pairwise(stamps))


async def test_lost_packets_are_asked_for_and_pictures_stay_hidden_until_a_clean_keyframe() -> None:
    async with call() as loop:
        await loop.send()
        assert len(await _pictures(loop.peer, 1)) == 1
        await loop.provider.feedback_kinds(0.05)

        # The slice of one unit is lost and never resent.
        lost: list[int] = []

        def drop(sequence: int) -> bool:
            if not lost:
                lost.append(sequence)
                return True
            return False

        parts = payloads(RED, 7)
        assert len(parts) == 4
        loop.timestamp += 3600
        for index, part in enumerate(parts):
            loop.provider.drop = drop if index == 2 else (lambda sequence: False)
            await loop.provider.send_video(part, loop.timestamp, index == len(parts) - 1)
        loop.provider.drop = lambda sequence: False
        kinds = await loop.provider.feedback_kinds(0.3)
        assert (205, 1) in kinds
        assert loop.peer.counters.retransmit_requests >= 1

        await asyncio.sleep(0.15)
        before = loop.peer.counters.pictures
        await loop.send()
        picture = (await _pictures(loop.peer, 1))[0]
        assert picture.rtp_timestamp == loop.timestamp
        assert loop.peer.counters.lost == 1 and loop.peer.counters.pictures == before + 1
        assert (206, 1) in kinds | await loop.provider.feedback_kinds(0.6)
        assert loop.peer.counters.key_frame_requests >= 1


async def test_a_provider_that_takes_no_feedback_is_sent_reports_only() -> None:
    async with call(feedback=False) as loop:
        loop.stream()
        await _pictures(loop.peer, 2)
        kinds = await loop.provider.feedback_kinds(1.3)
        assert (201, 1) in kinds and not {(205, 1), (206, 1)} & kinds


async def test_a_picture_nobody_took_is_replaced_by_the_newest_one() -> None:
    async with call() as loop:
        for _ in range(12):
            await loop.send()
            await asyncio.sleep(0.02)
        newest = (await _pictures(loop.peer, 1))[0]
        assert loop.peer.counters.replaced_pictures >= 2 and loop.peer.counters.pictures >= 3
        assert newest.rtp_timestamp is not None and newest.rtp_timestamp > 90_000 + 3600


async def test_closing_or_cancelling_a_call_leaves_no_process_task_or_socket_behind() -> None:
    sockets, children, tasks = _sockets(), _children(), len(asyncio.all_tasks())
    async with call() as loop:
        loop.stream()
        await _pictures(loop.peer, 1)
        assert len(_children() - children) == 1 and _sockets() > sockets

        async def watch() -> None:
            async for _ in loop.peer.video():
                pass

        watching = asyncio.create_task(watch())
        await asyncio.sleep(0.05)
        watching.cancel()
        await asyncio.gather(watching, return_exceptions=True)
        await loop.stop()
        await loop.peer.close()
        await loop.peer.close()
        # A closed peer's pictures end instead of waiting for ever.
        assert await _pictures(loop.peer, 1) == []
    assert _children() == children and _sockets() == sockets
    assert len(asyncio.all_tasks()) == tasks


async def test_cancelling_a_connection_that_is_still_being_made_cleans_up() -> None:
    sockets, children, tasks = _sockets(), _children(), len(asyncio.all_tasks())
    peer = MediaPeer(local_address="127.0.0.1")
    provider = ProviderPeer()
    await peer.gather_ice(
        (), allow_private_network=True, total_timeout_seconds=1, post_success_grace_seconds=0.1
    )
    await peer.accept_answer(await provider.answer(await peer.create_offer()))
    # The provider never connects, so the handshake cannot finish.
    connecting = asyncio.create_task(peer.connect())
    await asyncio.sleep(0.3)
    connecting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await connecting
    await peer.close()
    await provider.close()
    assert _children() == children and _sockets() == sockets
    assert len(asyncio.all_tasks()) == tasks


async def test_the_provider_going_away_ends_the_pictures() -> None:
    async with call() as loop:
        loop.stream()
        await _pictures(loop.peer, 1)
        await loop.stop()
        frames = loop.peer.video()
        waiting = asyncio.create_task(anext(frames, None))
        # The provider closes its DTLS session, as an ended avatar session does.
        loop.provider.dtls.close(lambda data: loop.provider._outbox.append(data))
        for data in loop.provider._outbox:
            await loop.provider.ice.sendto(data, 1)
        while await waiting is not None:
            waiting = asyncio.create_task(anext(frames, None))


async def test_media_is_refused_when_every_address_the_provider_names_is_private() -> None:
    peer = MediaPeer(local_address="127.0.0.1")
    provider = ProviderPeer()
    try:
        await peer.gather_ice(
            (IceServer("stun:127.0.0.1:9"), IceServer("turn:169.254.169.254:3478", "u", "p")),
            allow_private_network=False,
            total_timeout_seconds=1,
            post_success_grace_seconds=0.1,
        )
        offer = await peer.create_offer()
        # The server's own private address is not advertised either.
        assert "a=candidate" not in offer and "127.0.0.1 " not in offer.split("m=", 1)[1]
        await peer.accept_answer(await provider.answer(offer))
        with pytest.raises(MediaPeerError):
            await peer.connect()
    finally:
        await peer.close()
        await provider.close()


async def test_a_wrong_certificate_fingerprint_fails_the_connection() -> None:
    peer = MediaPeer(local_address="127.0.0.1")
    provider = ProviderPeer()
    try:
        await peer.gather_ice(
            (), allow_private_network=True, total_timeout_seconds=1, post_success_grace_seconds=0.1
        )
        answer = await provider.answer(await peer.create_offer())
        marker = "a=fingerprint:sha-256 "
        start = answer.index(marker) + len(marker)
        forged = answer.replace(answer[start : start + 95], ":".join(["AB"] * 32))
        await peer.accept_answer(forged)
        connecting = asyncio.gather(peer.connect(), provider.connect(), return_exceptions=True)
        mine, _ = await asyncio.wait_for(connecting, 15)
        assert isinstance(mine, MediaPeerError)
        assert "AB:AB" not in str(mine)
    finally:
        await peer.close()
        await provider.close()


@pytest.mark.parametrize(
    "change",
    [
        lambda sdp: sdp.replace("H264/90000", "VP8/90000"),
        lambda sdp: sdp.replace("a=sendonly", "a=recvonly"),
        lambda sdp: sdp.replace("a=setup:active", "a=setup:actpass"),
        lambda sdp: "\r\n".join(line for line in sdp.split("\r\n") if "fingerprint" not in line),
        lambda sdp: "\r\n".join(line for line in sdp.split("\r\n") if "ice-pwd" not in line),
        lambda sdp: sdp + "a=x:" + "y" * (96 * 1024),
        lambda sdp: "v=0\r\n",
    ],
)
async def test_an_answer_the_adapter_cannot_use_is_refused(change: Callable[[str], str]) -> None:
    peer = MediaPeer(local_address="127.0.0.1")
    provider = ProviderPeer()
    try:
        await peer.gather_ice(
            (), allow_private_network=True, total_timeout_seconds=1, post_success_grace_seconds=0.1
        )
        answer = await provider.answer(await peer.create_offer())
        with pytest.raises(MediaPeerError):
            await peer.accept_answer(change(answer))
    finally:
        await peer.close()
        await provider.close()


async def test_steps_out_of_order_are_refused() -> None:
    peer = MediaPeer(local_address="127.0.0.1")
    try:
        with pytest.raises(MediaPeerError):
            await peer.create_offer()
        await peer.gather_ice(
            (), allow_private_network=True, total_timeout_seconds=1, post_success_grace_seconds=0.1
        )
        with pytest.raises(MediaPeerError):
            await peer.gather_ice(
                (),
                allow_private_network=True,
                total_timeout_seconds=1,
                post_success_grace_seconds=0,
            )
        with pytest.raises(MediaPeerError):
            await peer.accept_answer("v=0\r\n")
        with pytest.raises(MediaPeerError):
            await peer.connect()
        await peer.create_offer()
        with pytest.raises(MediaPeerError):
            await peer.create_answer("v=0\r\n")
    finally:
        await peer.close()


def test_the_server_composes_the_media_peer_where_the_media_stack_is_installed() -> None:
    providers = voice_providers_from_environment(lambda name: None)
    assert providers.avatar_peer is MediaPeer
    peer = providers.avatar_peer(NARROW_LIMITS)
    assert isinstance(peer, MediaPeer) and peer.limits == NARROW_LIMITS
