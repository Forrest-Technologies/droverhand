"""The held-button registry on a clock the test moves, against SandboxPointerHolds.cs."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import pytest

from drover.sandboxes import holds as rules
from drover.sandboxes.holds import HoldRefusal, Outcome, PointerHolds, PointerOwner, Press


@dataclass
class _Timer:
    at: float
    callback: Callable[[], None]
    cancelled: bool = False

    def cancel(self) -> None:
        self.cancelled = True


@dataclass
class Bench:
    """One screen, a clock that only the test moves, and a provider that can refuse."""

    now: float = 0.0
    timers: list[_Timer] = field(default_factory=list)
    released: list[tuple[float, str]] = field(default_factory=list)
    answer: Outcome | None = "released"
    space: UUID = field(default_factory=uuid4)
    sandbox: UUID = field(default_factory=uuid4)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def __post_init__(self) -> None:
        self.holds = PointerHolds(lambda: self.now, self._schedule)

    def _schedule(self, delay: float, callback: Callable[[], None]) -> _Timer:
        timer = _Timer(self.now + delay, callback)
        self.timers.append(timer)
        return timer

    @asynccontextmanager
    async def gate(self) -> AsyncIterator[None]:
        async with self.lock:
            yield

    async def release(self, press: Press) -> Outcome:
        self.released.append((self.now, press.button))
        if self.answer is None:
            raise OSError("Synthetic release failure")
        return self.answer

    def press(
        self, owner: PointerOwner, button: str = "left", sandbox: UUID | None = None
    ) -> Press:
        screen = sandbox or self.sandbox
        self.holds.admit(self.space, screen, button, owner)
        return self.holds.register(
            self.space, screen, button, owner, "provider", self.release, self.gate
        )

    async def advance(self, seconds: float) -> None:
        target = self.now + seconds
        while True:
            due = sorted(
                (t for t in self.timers if not t.cancelled and t.at <= target), key=lambda t: t.at
            )
            if not due:
                break
            self.timers.remove(due[0])
            self.now = due[0].at
            due[0].callback()
            await self.holds.quiet()
        self.now = target

    def held(self) -> bool:
        return self.holds.is_held_on(self.space, self.sandbox)


def _owner() -> PointerOwner:
    return PointerOwner(uuid4(), uuid4())


async def test_a_button_is_let_go_of_ten_seconds_after_its_session_last_moved() -> None:
    bench, owner = Bench(), _owner()
    bench.press(owner)
    await bench.advance(9)
    # Another session of the same person, and another person, keep nothing by moving.
    bench.holds.renew(bench.space, bench.sandbox, PointerOwner(owner.user_id, uuid4()), bench.now)
    bench.holds.renew(bench.space, bench.sandbox, _owner(), bench.now)
    await bench.advance(0.9)
    assert bench.held() and not bench.released
    await bench.advance(0.1)
    assert bench.released == [(10.0, "left")] and not bench.held()

    bench.press(owner)
    await bench.advance(9)
    assert bench.holds.held_by(bench.space, bench.sandbox, owner) == ("left",)
    bench.holds.renew(bench.space, bench.sandbox, owner, bench.now)
    await bench.advance(9.9)
    assert bench.held()
    await bench.advance(0.1)
    assert bench.released[-1] == (29.0, "left") and not bench.held()


async def test_a_button_is_never_held_past_sixty_seconds_however_it_is_kept() -> None:
    bench, owner = Bench(), _owner()
    first = bench.press(owner)
    for _ in range(11):
        await bench.advance(5)
        bench.holds.renew(bench.space, bench.sandbox, owner, bench.now)
        # Pressing it again is the same press: its longest hold keeps running.
        assert bench.press(owner) is first
    assert bench.held() and bench.now == 55
    await bench.advance(4.9)
    assert bench.held()
    await bench.advance(0.1)
    assert bench.released == [(60.0, "left")] and not bench.held()


@pytest.mark.parametrize("answer", [None, "unreachable"])
async def test_a_release_that_fails_is_retried_then_the_screen_takes_no_input(
    answer: Outcome | None,
) -> None:
    bench, owner = Bench(answer=answer), _owner()
    bench.press(owner)
    await bench.advance(12)
    assert bench.released == [(10.0, "left")] and bench.held()
    # Due and not let go of: an input is refused rather than run with the button down, and
    # the wait after a failure is left to the timer.
    await bench.holds.release_due(bench.space, bench.sandbox, refuse=False)
    assert len(bench.released) == 1
    with pytest.raises(HoldRefusal, match="was due to be let go of"):
        bench.holds.refuse_due(bench.space, bench.sandbox)
    bench.holds.refuse_stuck(bench.space, bench.sandbox)

    await bench.advance(48)
    assert [at for at, _ in bench.released] == [10.0, 20.0, 30.0, 40.0, 50.0, 60.0]
    assert len(bench.released) == rules.MAX_FAILED_RELEASES
    with pytest.raises(HoldRefusal, match="takes no input until it is"):
        bench.holds.refuse_stuck(bench.space, bench.sandbox)
    for button in ("left", "right"):
        with pytest.raises(HoldRefusal, match="takes no input until it is"):
            bench.holds.admit(bench.space, bench.sandbox, button, owner)
    # A stuck button is not kept by moving, and is asked about once a minute.
    assert bench.holds.held_by(bench.space, bench.sandbox, owner) == ()
    await bench.advance(59.9)
    assert len(bench.released) == 6
    bench.answer = "released"
    await bench.advance(0.1)
    assert bench.released[-1] == (120.0, "left") and not bench.held()
    bench.press(owner, "right")


async def test_a_sandbox_that_is_gone_ends_its_holds_and_a_person_can_always_let_go() -> None:
    bench, owner = Bench(answer="gone"), _owner()
    bench.press(owner)
    await bench.advance(10)
    assert not bench.held()

    bench.answer = None
    bench.press(owner)
    await bench.advance(60)
    with pytest.raises(HoldRefusal):
        bench.holds.refuse_stuck(bench.space, bench.sandbox)
    bench.holds.lifted(bench.space, bench.sandbox, "left")
    assert not bench.held()
    bench.holds.refuse_stuck(bench.space, bench.sandbox)
    count = len(bench.released)
    await bench.advance(600)
    assert len(bench.released) == count


async def test_a_button_belongs_to_one_session_and_screens_with_holds_are_bounded() -> None:
    bench, owner = Bench(), _owner()
    bench.press(owner)
    for other in (PointerOwner(owner.user_id, uuid4()), _owner()):
        with pytest.raises(HoldRefusal, match="Another person is holding"):
            bench.holds.admit(bench.space, bench.sandbox, "left", other)
        bench.press(other, "right" if other.user_id == owner.user_id else "middle")
    for _ in range(rules.MAX_HELD_SCREENS_PER_SPACE - 1):
        bench.press(owner, sandbox=uuid4())
    with pytest.raises(HoldRefusal, match="Too many mouse buttons are held"):
        bench.holds.admit(bench.space, uuid4(), "left", owner)
    # Another space has its own bound.
    bench.holds.admit(uuid4(), uuid4(), "left", owner)
    # A drag lets go by itself and is forgotten once it worked.
    drag = bench.press(owner, sandbox=bench.sandbox, button="left")
    bench.holds.settle(drag, stays_down=False)
    assert bench.holds.held_by(bench.space, bench.sandbox, owner) == ()


async def test_losing_the_role_and_stopping_let_go_under_each_gate() -> None:
    bench, owner, other = Bench(), _owner(), _owner()
    second = uuid4()
    bench.press(owner)
    bench.press(other, "right")
    bench.press(owner, sandbox=second)
    await bench.holds.release_held_by(bench.space, owner.user_id)
    assert sorted(button for _, button in bench.released) == ["left", "left"]
    assert bench.held() and not bench.holds.is_held_on(bench.space, second)
    assert not bench.lock.locked()

    bench.answer = None
    await bench.holds.release_held_by(bench.space, other.user_id)
    assert bench.held()
    bench.answer = "released"
    await bench.holds.stop()
    assert not bench.held() and bench.released[-1][1] == "right"
    with pytest.raises(HoldRefusal, match="This server is stopping"):
        bench.holds.admit(bench.space, bench.sandbox, "left", owner)
    bench.holds.reopen()
    bench.press(owner)


async def test_a_busy_screen_is_asked_again_and_a_release_that_hangs_counts_as_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rules, "LIMIT", 0.05)
    bench, owner = Bench(), _owner()
    bench.press(owner)
    async with bench.gate():
        await bench.advance(0.05)
    assert bench.held() and not bench.released
    assert [timer.at for timer in bench.timers if not timer.cancelled] == [0.1]

    hang = asyncio.Event()

    async def hanging(press: Press) -> Outcome:
        del press
        await hang.wait()
        return "released"

    bench.holds.forget(bench.space, bench.sandbox)
    bench.holds.admit(bench.space, bench.sandbox, "left", owner)
    held = bench.holds.register(
        bench.space, bench.sandbox, "left", owner, "provider", hanging, bench.gate
    )
    await bench.advance(0.05)
    assert bench.held() and held.failures == 1 and not bench.lock.locked()
