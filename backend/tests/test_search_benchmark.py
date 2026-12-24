from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from itertools import islice
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "checks"))

from search_benchmark import (
    QUERIES,
    SPACES,
    Report,
    main,
    percentile,
    places,
    rows,
    verdict,
    vocabulary,
)


def test_the_word_list_and_the_row_generator_produce_valid_rows() -> None:
    words, reached = vocabulary()
    assert (words, reached) == vocabulary()
    assert len(words) == len(reached) == 20_000
    assert all(word.isascii() and word.isalpha() and word.islower() for word in words)
    assert reached == sorted(reached)
    # The common words are most of any text, and a word that is searched for is not one of them.
    assert reached[len(words) // 100] > reached[-1] / 3

    made = places()
    assert made == places()
    assert len(made) == SPACES
    place = made[0]
    count = 2000
    written = list(rows(place, count, seed=0))
    assert written == list(rows(place, count, seed=0))
    assert written != list(rows(place, count, seed=1))
    assert len(written) == len({row.id for row in written}) == count
    assert len({(row.thread, row.position) for row in written}) == count

    audiences = {thread: audience for thread, _, audience in place.threads}
    owners = {thread: owner for thread, owner, _ in place.threads}
    newest = datetime(2026, 12, 1, tzinfo=UTC)
    known = set(words)
    for before, row in zip([None, *written], written, strict=False):
        assert row.space == place.space
        assert row.audience == audiences[row.thread]
        assert row.audience.int == 0 or row.audience == owners[row.thread]
        assert owners[row.thread] in place.people
        assert row.role in ("user", "assistant")
        assert 1 <= len(row.text.split()) <= 2000
        assert known.issuperset(row.text.split())
        assert newest - timedelta(days=365) <= row.sent < newest
        assert before is None or before.sent < row.sent
    assert {row.role for row in written} == {"user", "assistant"}
    assert {row.audience.int == 0 for row in written} == {True, False}
    # Every search that is measured has something to find in a run of any useful size.
    text = " ".join(row.text for row in islice(written, 1000))
    assert all(word in text for word in ("plan", "report", "server", "backup"))
    assert len(QUERIES) == len(set(QUERIES))


def test_a_measurement_is_never_rounded_toward_its_target() -> None:
    assert percentile([5.0], 0.95) == 5.0
    assert percentile([float(value) for value in range(100, 0, -1)], 0.95) == 95.0
    assert percentile([1.0, 2.0, 3.0], 0.99) == 3.0

    assert verdict("trigger p95 ms", 2.0) == "trigger p95 ms: 2.00 (target at most 2): met"
    assert verdict("trigger p95 ms", 2.0001) == "trigger p95 ms: 2.01 (target at most 2): missed"
    assert (
        verdict("backfill messages/s", 4999.999)
        == "backfill messages/s: 4,999.99 (target at least 5,000): missed"
    )


def test_a_smaller_run_says_that_the_targets_are_for_another_size() -> None:
    said = Report(8000, 2000, {"search p95 ms": 12.0}).text()
    assert said.startswith("8,000 messages, 2,000 in the searched space\nThe targets are for")
    assert "this run is smaller" in said
    assert "this run is smaller" not in Report(1_000_000, 250_000).text()


def test_the_bench_needs_a_server_it_is_given(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DROVER_TEST_POSTGRES", raising=False)
    with pytest.raises(SystemExit):
        main(["--messages", "1000"])
    assert "DROVER_TEST_POSTGRES" in capsys.readouterr().err
    monkeypatch.setenv("DROVER_TEST_POSTGRES", "postgresql://unused.invalid/postgres")
    with pytest.raises(SystemExit):
        main(["--messages", "10"])
    assert "Give at least 800 messages" in capsys.readouterr().err
