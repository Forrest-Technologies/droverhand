"""The redactor, as the reference server's RedactorTests pin it, and its bound on hostile text.

The values here are made up for the test and are not credentials for anything.
"""

from __future__ import annotations

import json
import random
import re
import secrets
import time

import pytest

from drover.redaction import MARK, Secrets, redact, redact_json

# The reference server's one alternation, word for word: the oracle the scan must agree with.
_REFERENCE = re.compile(
    r"sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|(?<=[Bb]earer )[A-Za-z0-9._~+/-]{20,}=*"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
)
# The markers are put together where they are used, so the source holds no key block.
_LABEL = "PRIVATE KEY"


def test_a_revealed_secret_is_replaced_wherever_it_appears_in_json() -> None:
    secret = "venice-" + secrets.token_hex(12).upper()
    value = json.loads(
        '{"note":"key SECRET here","list":["SECRET",7,true,null],"SECRET":{"deep":"xSECRETy"}}'.replace(
            "SECRET", secret
        )
    )
    redacted = json.dumps(redact_json(value, [secret, None]), separators=(",", ":"))
    assert secret not in redacted
    assert redacted == (
        '{"note":"key [redacted] here","list":["[redacted]",7,true,null],'
        '"[redacted]":{"deep":"x[redacted]y"}}'
    )


@pytest.mark.parametrize(
    ("prefix", "length"), [("sk-", 40), ("ghp_", 36), ("github_pat_", 30), ("xoxb-", 24)]
)
def test_a_value_shaped_like_a_common_token_is_replaced_though_never_revealed(
    prefix: str, length: int
) -> None:
    token = prefix + "a" * (length // 2) + "7" * (length // 2)
    assert redact(f"use {token} now") == "use [redacted] now"


def test_the_other_shapes_are_replaced_too() -> None:
    access = "AKIA" + "Q7" * 8
    web = ".".join(("eyJ" + "a1" * 8, "b2" * 8, "c3_-" * 4))
    assert redact(f"id {access} and {web}.") == "id [redacted] and [redacted]."


def test_a_bearer_header_keeps_its_scheme_and_loses_its_value() -> None:
    value = secrets.token_hex(20).upper()
    assert redact(f"Authorization: Bearer {value}") == "Authorization: Bearer [redacted]"
    assert redact(f"authorization: bearer {value}==") == "authorization: bearer [redacted]"


def test_a_private_key_block_is_replaced_whole() -> None:
    block = f"-----BEGIN {_LABEL}-----\n{secrets.token_urlsafe(48)}\n-----END {_LABEL}-----"
    assert redact(f"before {block} after") == "before [redacted] after"
    named = block.replace("BEGIN ", "BEGIN RSA ").replace("END ", "END RSA ")
    assert redact(f"{named}\n{block}") == "[redacted]\n[redacted]"


def test_keys_that_redact_to_the_same_text_do_not_fail() -> None:
    secret = "venice-" + secrets.token_hex(12).upper()
    colliding = redact_json(
        {secret: "first", "x" + secret: "kept", secret + "": "last", "sk-" + "a" * 30: "z"},
        [secret],
    )
    assert colliding == {MARK: "z", "x" + MARK: "kept"}
    assert list(colliding) == [MARK, "x" + MARK]


def test_ordinary_text_and_short_values_are_left_alone() -> None:
    text = "The abc of it: ask the bearer of news, skip nothing."
    assert redact(text, ["abc"]) == text
    plain = {"n": 1.5, "ok": True, "text": "plain", "none": None, "list": [1, "two"]}
    assert redact_json(plain, ["abc"]) == plain


def test_the_longest_revealed_value_goes_first() -> None:
    assert redact("a long-secret-value b", ["long-secret", "long-secret-value"]) == "a [redacted] b"


def test_the_scan_agrees_with_the_references_alternation() -> None:
    pieces = [
        "sk-",
        "sk-" + "a" * 20,
        "ghp_" + "B" * 30,
        "gho_",
        "github_pat_" + "c_" * 11,
        "xoxb-",
        "xoxb-" + "d" * 10,
        "AKIA" + "E" * 16,
        "AKIA",
        "eyJ",
        "eyJ" + "f" * 10,
        "." + "g" * 10,
        ".",
        "Bearer ",
        "bearer ",
        "Bearer",
        "earer ",
        "h" * 20,
        "=",
        f"-----BEGIN {_LABEL}-----",
        f"-----BEGIN RSA {_LABEL}-----",
        f"-----END {_LABEL}-----",
        f"-----END EC {_LABEL}-----",
        "-----BEGIN ",
        f"{_LABEL}-----",
        " ",
        "\n",
        "_",
        "-",
        "/",
        "+",
        "~",
        "x",
        "Z9",
        "é",
        "eyJeyJ",
        "a" * 9,
        "0" * 31,
        "Bearer Bearer ",
        "B",
    ]
    chooser = random.Random(11)  # noqa: S311 - a seeded shuffle of test text, not a secret.
    for _ in range(30_000):
        text = "".join(chooser.choice(pieces) for _ in range(chooser.randint(1, 16)))
        assert redact(text) == _REFERENCE.sub(MARK, text), text


@pytest.mark.parametrize(
    "unit",
    [
        "eyJ",
        "eyJ" + "a" * 61,
        ("eyJ" + "a" * 12 + "."),
        f"-----BEGIN {_LABEL}-----\n",
        "-----BEGIN " + "A" * 53,
        "xoxb-aaaaaaaaaaeyJ_",
        "Bearer ",
        "sk-",
    ],
)
def test_text_made_to_be_read_again_and_again_is_read_once(unit: str) -> None:
    # One alternation took minutes on a megabyte of the first and the fourth of these: every
    # place a shape could start read the rest of the text. The scan's time grows with the
    # text, so eight times the text may not take anywhere near sixty-four times as long.
    small = unit * (64 * 1024 // len(unit))
    large = unit * (512 * 1024 // len(unit)) + "." + "b" * 10 + "." + "c" * 10
    started = time.perf_counter()
    redact(small)
    first = time.perf_counter() - started
    started = time.perf_counter()
    redact(large)
    second = time.perf_counter() - started
    assert second < 2.0
    assert second < max(first, 0.002) * 24


def test_a_value_the_run_is_handed_later_is_removed_from_then_on_by_everything_holding_it() -> None:
    """Redactor.Remember: a renewed token joins the run's secrets; short or repeated ones do not."""
    first = "first-" + secrets.token_hex(8)
    renewed = "renewed-" + secrets.token_hex(8)
    held = Secrets([first, None, "short"])
    shared: list[str] = []

    def shown(text: str) -> str:
        return redact(text, held)

    assert shown(f"{first} {renewed}") == f"{MARK} {renewed}"
    held.remember(renewed)
    held.remember(renewed)
    held.remember("tiny")
    held.remember(None)
    shared.extend(held)
    assert shown(f"{first} {renewed}") == f"{MARK} {MARK}"
    assert redact_json({renewed: [renewed]}, held) == {MARK: [MARK]}
    assert sorted(shared) == sorted([first, renewed])
    # A value inside a longer one does not cut the longer one first.
    held.remember(renewed + "-extra")
    assert shown(renewed + "-extra") == MARK
    assert first not in repr(held) and renewed not in repr(held)
