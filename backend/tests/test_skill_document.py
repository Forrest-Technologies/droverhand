"""A skill's one stored form is a standard SKILL.md that any other reader can load."""

import io
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from agent_framework import FileSkillsSource
from agent_framework._skills import SkillsSourceContext

from drover.skills.document import SkillProblem, archive, content_hash, read, write

NOW = datetime(2026, 12, 22, 9, 30, tzinfo=UTC)


@pytest.mark.parametrize("name", ["a", "export-report", "a1-b2-c3", "7", "a" * 64])
def test_name_follows_the_standard(name: str) -> None:
    assert read(write(name, "When asked.", "Do it.")).name == name


@pytest.mark.parametrize(
    "name",
    ["", "A", "a b", "-a", "a-", "a--b", "a_b", "a\n", "a/b", "../a", "é", "٣", "a" * 65, "@a"],
)
def test_other_names_are_refused(name: str) -> None:
    with pytest.raises(SkillProblem, match="lowercase letters"):
        write(name, "When asked.", "Do it.")


@pytest.mark.parametrize(
    ("description", "steps", "sentence"),
    [
        ("  ", "Do it.", "Say when to use this skill."),
        ("d" * 1025, "Do it.", "Keep when to use it to 1,024 characters. This one has 1,025."),
        ("When asked.", " \n ", "Write the steps of this skill."),
        ("When asked.", "Do\x00 it.", "Remove the control characters from this skill."),
    ],
)
def test_each_missing_or_long_value_has_its_own_sentence(
    description: str, steps: str, sentence: str
) -> None:
    with pytest.raises(SkillProblem) as problem:
        write("a", description, steps)
    assert str(problem.value) == sentence


@pytest.mark.parametrize(
    "description",
    [
        'Exports: the "report". # Not a comment',
        "- not a list",
        "yes",
        "2026-12-22",
        "--- not a fence ---",
        "Ünïcode, 日本語 and 👩‍👩‍👧 stay",
        "word " * 200,
    ],
)
def test_a_value_comes_back_as_it_was_written(description: str) -> None:
    steps = "1. First.\n\n---\n\n2. `name: not-frontmatter`\n\n```yaml\n---\na: 1\n```"
    document = write("a", description, steps)
    found = read(document)
    assert (found.name, found.description, found.steps) == ("a", description.strip(), steps)
    assert yaml.safe_load(document.split("---\n")[1])["description"] == description.strip()


def test_lines_of_a_description_become_one() -> None:
    assert read(write("a", "One.\n---\nTwo.\r\n", "Do\r\nit.\r")).description == "One. --- Two."
    assert read(write("a", "One.", "Do\r\nit.\r")).steps == "Do\nit."


def test_edit_keeps_unknown_frontmatter() -> None:
    before = """---
license: Apache-2.0
name: old-name
metadata:
  version: 1.10
  droverhand.sample: "yes"
allowed-tools: Bash(git:*) Read
description: >
  Old words.
released: 2026-01-02
extra: [1, {two: null}]
---
Old steps.
"""
    after = write("new-name", "New words.", "New steps.", before)
    old, new = (yaml.safe_load(text.split("---\n")[1]) for text in (before, after))
    assert new == old | {"name": "new-name", "description": "New words."}
    # The words of a value stay, not only what they mean: 1.10 is not 1.1.
    assert "version: 1.10\n" in after
    assert read(after).steps == "New steps."
    assert write("new-name", "New words.", "New steps.", after) == after


@pytest.mark.parametrize(
    "frontmatter",
    [
        "name: a\ndescription: d\nx: &x [1]\ny: *x",
        "name: &n a\ndescription: d",
        "a: &a [x,x]\nb: &b [*a,*a]\nc: &c [*b,*b]\nname: a\ndescription: d",
    ],
)
def test_yaml_aliases_are_refused(frontmatter: str) -> None:
    with pytest.raises(SkillProblem, match="anchors or aliases"):
        read(f"---\n{frontmatter}\n---\nSteps.")


@pytest.mark.parametrize(
    "document",
    [
        "No frontmatter.",
        "---\nname: a\ndescription: d\nSteps with no end.",
        "---\n- a\n---\nSteps.",
        "---\n---\nSteps.",
        "---\nname: a\ndescription: Use when: asked\n---\nSteps.",
        "---\nname: a\ndescription: d\nx: " + "[" * 5000 + "]" * 5000 + "\n---\nSteps.",
        "---\nname: a\ndescription: d\nx: " + "9" * 5000 + "\n---\nSteps.",
        "---\nname: a\ndescription: d\nx: !!python/object/apply:os.getcwd []\n---\nSteps.",
        "---\nname: a\ndescription: d\n? [k]\n: v\n---\nSteps.",
        "---\nname: 7\ndescription: d\n---\nSteps.",
        "---\nname: a\ndescription: [d]\n---\nSteps.",
        "---\nname: a\ndescription: d\n---\n",
    ],
)
def test_a_file_that_is_not_a_skill_is_refused_with_a_sentence(document: str) -> None:
    with pytest.raises(SkillProblem) as problem:
        read(document)
    assert str(problem.value).endswith(".")


@pytest.mark.parametrize(
    "description",
    ["Exports the report. Use when: someone asks.", "'quoted'", "line " * 60, "日本語 👩‍👩‍👧"],
)
async def test_framework_reader_loads_the_downloaded_folder(
    tmp_path: Path, description: str
) -> None:
    kept = "---\nname: x\ndescription: x\nlicense: MIT\nmetadata: {version: 1.10}\n---\nx"
    steps = "1. Open the page.\n\n---\n\n2. Send it."
    document = write("export-report", description, steps, kept)
    packed = archive("export-report", document, NOW)
    with zipfile.ZipFile(io.BytesIO(packed)) as folder:
        assert folder.namelist() == ["export-report/SKILL.md"]
        folder.extractall(tmp_path)
    assert (tmp_path / "export-report" / "SKILL.md").read_bytes() == document.encode()

    source = FileSkillsSource(str(tmp_path))
    # The source reads files only; it uses neither the agent nor the session of its context.
    [skill] = await source.get_skills(SkillsSourceContext(agent=None, session=None))  # type: ignore[arg-type]

    assert skill.frontmatter.name == "export-report"
    assert skill.frontmatter.description == description.strip()
    assert skill.frontmatter.license == "MIT"
    assert steps in await skill.get_content()


def test_the_hash_is_of_the_whole_file() -> None:
    first, second = write("a", "d", "one"), write("a", "d", "two")
    assert content_hash(first) != content_hash(second) and len(content_hash(first)) == 64
