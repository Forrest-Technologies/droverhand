"""The paths, titles and links of knowledge pages.

A page's path is its place in its base without ``.md``, such as ``concepts/network``. A link to a
page is an ordinary Markdown link whose target ends in ``.md``. In a page that is kept, every such
target is counted from the top of the base, so a page can move without breaking its own links.
"""

import posixpath
import re
import unicodedata
from collections.abc import Callable, Container
from urllib.parse import unquote

from drover.memory.service import flatten

MAX_PATH = 200
MAX_TITLE = 200

# Code is matched first, so a link inside it is left as it is.
_TOKEN = re.compile(
    r"^ {0,3}(?P<fence>`{3,}+|~{3,}+)[^\n]*\n.*?(?:^ {0,3}(?P=fence)[`~]*[ \t]*$|\Z)"
    r"|(?<!`)(?P<ticks>`++)[^\n]*?(?<!`)(?P=ticks)(?!`)"
    r"|(?<![!\\])\[(?P<label>(?:[^\[\]\\\n]|\\.)*+)\]"
    r"\((?P<target><[^<>\n]+>|[^\s()<>]+)(?P<rest>[ \t]+\"[^\"\n]*\")?\)",
    re.MULTILINE | re.DOTALL,
)
_WIKI = re.compile(r"(?<!!)\[\[(?P<target>[^\[\]|\n]+)(?:\|(?P<label>[^\[\]|\n]+))?\]\]")
_HEADING = re.compile(r"\A\s*#[ \t]+(?P<title>[^\n]+?)[ \t]*#*[ \t]*(?:\n+|\Z)")
_BETWEEN_WORDS = re.compile(r"[^\w]+")


def page_path(text: str) -> str:
    """The path as it is kept: lower case, hyphens between words, no ``.md``. Empty when no letter
    or number is left."""
    text = unicodedata.normalize("NFC", text).replace("\\", "/").strip()
    text = text[:-3] if text.lower().endswith(".md") else text
    parts = (_BETWEEN_WORDS.sub("-", part.lower()).strip("-") for part in text.split("/"))
    return "/".join(part for part in parts if part)


def _target(raw: str) -> tuple[str, str] | None:
    """The file and the heading a link names, or None when it is not a link to a page."""
    file, mark, heading = raw.strip("<>").partition("#")
    if not file.lower().endswith(".md") or ":" in file or file.startswith("/"):
        return None
    return unquote(file), mark + heading


def _change_links(text: str, change: Callable[[str], str]) -> str:
    def one(found: re.Match[str]) -> str:
        target = _target(found["target"]) if found["target"] else None
        if target is None:
            return found[0]
        return f"[{found['label']}]({change(target[0])}{target[1]}{found['rest'] or ''})"

    return _TOKEN.sub(one, text)


def _from(path: str, file: str) -> str | None:
    """The file a link in the page at ``path`` names, counted from the folder of that page."""
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(path), file))
    return None if joined.startswith("..") else joined


def rooted(text: str, path: str) -> str:
    """The text as it is kept. A target that starts with a dot is counted from the page's folder."""

    def change(file: str) -> str:
        found = _from(path, file) if file.startswith(".") else file
        return f"{page_path(found or file)}.md"

    return _change_links(text, change)


def unpacked(text: str, path: str, files: Container[str]) -> str:
    """The text of a file of a plain folder as it is kept. There a target is counted from the
    file's own folder, and by some editors from the top."""

    def change(file: str) -> str:
        found = _from(path, file)
        if found is None or (page_path(found) not in files and page_path(file) in files):
            found = file
        return f"{page_path(found)}.md"

    return _change_links(text, change)


def packed(text: str, path: str) -> str:
    """The text with each target counted from the page's own folder, as a plain folder needs."""
    folder = posixpath.dirname(path) or "."
    return _change_links(text, lambda file: posixpath.relpath(file, folder))


def moved(text: str, old: str, new: str) -> str:
    """The text with links to the page at ``old`` pointing to ``new``."""
    return _change_links(text, lambda file: f"{new}.md" if file == f"{old}.md" else file)


def links(text: str) -> list[str]:
    """The paths a kept text links to, each once, in the order they come."""
    found: dict[str, None] = {}
    for token in _TOKEN.finditer(text):
        target = _target(token["target"]) if token["target"] else None
        if target:
            found[target[0][:-3]] = None
    return list(found)


def link_to(path: str, title: str) -> str:
    label = re.sub(r"([\\\[\]`])", r"\\\1", title)
    return f"[{label}]({path}.md)"


def with_link(text: str, path: str, title: str) -> str:
    """The text with one more link in the list of related pages at its end."""
    text = text.rstrip()
    listed = re.search(r"(?:\A|\n)## Related\n(?:\n|- [^\n]*(?:\n|\Z))*\Z", text)
    start = "\n" if listed else "\n\n## Related\n\n" if text else "## Related\n\n"
    return f"{text}{start}- {link_to(path, title)}"


def with_named_links(text: str, named: dict[str, str]) -> str:
    """The text with ``[[a page]]`` links written out, where the name is known."""

    def one(found: re.Match[str]) -> str:
        name, _, heading = found["target"].partition("#")
        path = named.get(page_path(name))
        if path is None:
            return found[0]
        mark = f"#{heading.strip().replace(' ', '%20')}" if heading else ""
        label = link_to(path, found["label"] or name.strip())
        return f"{label[:-1]}{mark})" if mark else label

    return _WIKI.sub(one, text)


def title_and_text(file: str, name: str) -> tuple[str, str]:
    """The title of a file, from its first heading or else its name, and the text under it."""
    heading = _HEADING.match(file)
    if heading:
        return flatten(heading["title"])[:MAX_TITLE], file[heading.end() :]
    return flatten(name)[:MAX_TITLE], file


def file_of(title: str, text: str) -> str:
    return f"# {title}\n\n{text}"
