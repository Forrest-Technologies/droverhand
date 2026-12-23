"""Read and write a skill's one stored form, a standard SKILL.md (https://agentskills.io)."""

import hashlib
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from datetime import datetime

import yaml

MAX_NAME = 64
MAX_DESCRIPTION = 1024
# Deeper frontmatter has no use, and a deep enough one would exhaust the composer's recursion.
_MAX_DEPTH = 20
_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_FRONTMATTER = re.compile(
    r"\A\ufeff?---[ \t]*\r?\n(.*?)^---[ \t]*\r?$\n?", re.MULTILINE | re.DOTALL
)


class SkillProblem(ValueError):
    """Why a skill cannot be saved, as a sentence for the person who wrote it."""


@dataclass(frozen=True, slots=True)
class SkillDocument:
    name: str
    description: str
    steps: str
    frontmatter: yaml.MappingNode


def _field(frontmatter: yaml.MappingNode, name: str) -> str | None:
    # Other readers take the last of two equal keys.
    for key, value in reversed(frontmatter.value):
        if key.value == name:
            return (
                value.value
                if isinstance(value, yaml.ScalarNode) and value.tag == "tag:yaml.org,2002:str"
                else None
            )
    return None


def is_name(name: str) -> bool:
    return len(name) <= MAX_NAME and _NAME.fullmatch(name) is not None


def _checked(name: str, description: str, steps: str) -> None:
    if not is_name(name):
        raise SkillProblem(
            f"Give the skill a name of up to {MAX_NAME} lowercase letters, numbers and single "
            "hyphens, such as export-report."
        )
    if not description:
        raise SkillProblem("Say when to use this skill.")
    if len(description) > MAX_DESCRIPTION:
        raise SkillProblem(
            f"Keep when to use it to {MAX_DESCRIPTION:,} characters. "
            f"This one has {len(description):,}."
        )
    if not steps:
        raise SkillProblem("Write the steps of this skill.")
    if any(unicodedata.category(c) == "Cc" and c not in "\n\t" for c in description + steps):
        raise SkillProblem("Remove the control characters from this skill.")


def read(document: str) -> SkillDocument:
    """The parts of a SKILL.md. Values DroverHand does not use stay in the frontmatter node."""
    found = _FRONTMATTER.match(document)
    if found is None:
        raise SkillProblem("A SKILL.md starts with its name and description between --- lines.")
    source = found.group(1)
    try:
        depth = 0
        for event in yaml.parse(source, Loader=yaml.SafeLoader):
            # An alias repeats a whole value, so a small file could expand into a huge one.
            if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None):
                raise SkillProblem("A SKILL.md cannot use YAML anchors or aliases.")
            depth += isinstance(event, yaml.CollectionStartEvent)
            depth -= isinstance(event, yaml.CollectionEndEvent)
            if depth > _MAX_DEPTH:
                raise SkillProblem("The frontmatter of this SKILL.md is nested too deeply.")
        # Any other reader must be able to load every value, not only the two read here.
        yaml.safe_load(source)
        frontmatter = yaml.compose(source, Loader=yaml.SafeLoader)
    except (yaml.YAMLError, ValueError) as error:
        if isinstance(error, SkillProblem):
            raise
        raise SkillProblem("The frontmatter of this SKILL.md is not valid YAML.") from error
    if not isinstance(frontmatter, yaml.MappingNode):
        raise SkillProblem("The frontmatter of this SKILL.md is not a list of values.")
    name = _field(frontmatter, "name") or ""
    description = _field(frontmatter, "description") or ""
    steps = document[found.end() :].strip()
    _checked(name, description, steps)
    return SkillDocument(name, description, steps, frontmatter)


def write(name: str, description: str, steps: str, previous: str | None = None) -> str:
    """A SKILL.md with these three values, and every other frontmatter value of the previous one."""
    description = " ".join(description.split())
    steps = steps.replace("\r\n", "\n").replace("\r", "\n").strip()
    _checked(name, description, steps)
    kept = read(previous).frontmatter.value if previous is not None else []
    text = "tag:yaml.org,2002:str"
    values = [
        (yaml.ScalarNode(text, "name"), yaml.ScalarNode(text, name)),
        (yaml.ScalarNode(text, "description"), yaml.ScalarNode(text, description)),
        *((key, value) for key, value in kept if key.value not in {"name", "description"}),
    ]
    # Nodes are written as they were read, so a version such as 1.10 stays 1.10.
    frontmatter = yaml.serialize(
        yaml.MappingNode("tag:yaml.org,2002:map", values, flow_style=False),
        Dumper=yaml.SafeDumper,
        allow_unicode=True,
        width=2**31,
    )
    return f"---\n{frontmatter}---\n\n{steps}\n"


def content_hash(document: str) -> str:
    return hashlib.sha256(document.encode()).hexdigest()


def archive(name: str, document: str, updated: datetime) -> bytes:
    """The skill as a folder. The standard requires the folder to have the skill's name."""
    packed = io.BytesIO()
    entry = zipfile.ZipInfo(f"{name}/SKILL.md", updated.timetuple()[:6])
    entry.compress_type = zipfile.ZIP_DEFLATED
    entry.external_attr = 0o644 << 16
    with zipfile.ZipFile(packed, "w") as folder:
        folder.writestr(entry, document)
    return packed.getvalue()
