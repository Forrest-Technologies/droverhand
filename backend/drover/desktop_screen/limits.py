"""Protected apps, key combinations and text shapes refused whatever the server sends.

Port of Drover.Connector/ScreenLimits.cs. It holds data and matching only and calls nothing of
the system. The person's yes for each app is the control; this lowers the harm of a mistake.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from typing import Final

from drover.desktop_screen.constants import KEY_NAMES, MAX_SCREEN_ID_CHARACTERS


class ScreenAppLimit(StrEnum):
    NONE = "none"
    UNIDENTIFIED = "unidentified"
    ITSELF = "itself"
    SECRETS = "secrets"
    MONEY = "money"
    SHELL = "shell"
    SYSTEM = "system"


@dataclass(frozen=True, slots=True)
class ScreenChoices:
    """What the person chose on this computer about the limits. Safe is every limit on."""

    ask_for_each_app: bool = True
    refuse_apps: bool = True
    refuse_keys: bool = True
    refuse_text: bool = True
    ask_once_for_the_screen: bool = False


SAFE_CHOICES: Final = ScreenChoices()

_SUPER: Final = "super"

_PARTS: Final[tuple[tuple[str, ScreenAppLimit], ...]] = (
    ("drover", ScreenAppLimit.ITSELF),
    ("password", ScreenAppLimit.SECRETS),
    ("passwd", ScreenAppLimit.SECRETS),
    ("keychain", ScreenAppLimit.SECRETS),
    ("keyring", ScreenAppLimit.SECRETS),
    ("kwallet", ScreenAppLimit.SECRETS),
    ("credential", ScreenAppLimit.SECRETS),
    ("vault", ScreenAppLimit.SECRETS),
    ("bank", ScreenAppLimit.MONEY),
    ("wallet", ScreenAppLimit.MONEY),
    ("trading", ScreenAppLimit.MONEY),
    ("trader", ScreenAppLimit.MONEY),
    ("broker", ScreenAppLimit.MONEY),
    ("invest", ScreenAppLimit.MONEY),
    ("terminal", ScreenAppLimit.SHELL),
    ("konsole", ScreenAppLimit.SHELL),
    ("console", ScreenAppLimit.SHELL),
    ("shell", ScreenAppLimit.SHELL),
    ("tty", ScreenAppLimit.SHELL),
    ("settings", ScreenAppLimit.SYSTEM),
    ("preferences", ScreenAppLimit.SYSTEM),
    ("controlcenter", ScreenAppLimit.SYSTEM),
    ("systemproperties", ScreenAppLimit.SYSTEM),
    ("security", ScreenAppLimit.SYSTEM),
    ("authentication", ScreenAppLimit.SYSTEM),
    ("polkit", ScreenAppLimit.SYSTEM),
    ("policykit", ScreenAppLimit.SYSTEM),
    ("askpass", ScreenAppLimit.SYSTEM),
    ("pinentry", ScreenAppLimit.SYSTEM),
    ("loginwindow", ScreenAppLimit.SYSTEM),
    ("logonui", ScreenAppLimit.SYSTEM),
    ("lockscreen", ScreenAppLimit.SYSTEM),
    ("sudo", ScreenAppLimit.SYSTEM),
)

_WORDS: Final[dict[str, ScreenAppLimit]] = {
    "sh": ScreenAppLimit.SHELL,
    "bash": ScreenAppLimit.SHELL,
    "zsh": ScreenAppLimit.SHELL,
    "fish": ScreenAppLimit.SHELL,
    "dash": ScreenAppLimit.SHELL,
    "ksh": ScreenAppLimit.SHELL,
    "csh": ScreenAppLimit.SHELL,
    "tcsh": ScreenAppLimit.SHELL,
    "pwsh": ScreenAppLimit.SHELL,
    "cmd": ScreenAppLimit.SHELL,
    "ssh": ScreenAppLimit.SHELL,
    "tmux": ScreenAppLimit.SHELL,
    "su": ScreenAppLimit.SYSTEM,
    "pkexec": ScreenAppLimit.SYSTEM,
    "gksu": ScreenAppLimit.SYSTEM,
    "gksudo": ScreenAppLimit.SYSTEM,
    "kdesu": ScreenAppLimit.SYSTEM,
}

_CODE_RUNNERS: Final[frozenset[str]] = frozenset(
    {
        "sh",
        "bash",
        "dash",
        "zsh",
        "fish",
        "ksh",
        "csh",
        "tcsh",
        "ash",
        "busybox",
        "python",
        "pythonw",
        "py",
        "pypy",
        "perl",
        "ruby",
        "node",
        "nodejs",
        "php",
        "lua",
        "osascript",
        "wscript",
        "cscript",
        "mshta",
        "rundll32",
        "powershell",
        "powershell_ise",
        "pwsh",
        "cmd",
    }
)

_SYSTEM_APPS: Final[dict[str, dict[str, ScreenAppLimit]]] = {
    "windows": {
        "wt": ScreenAppLimit.SHELL,
        "wsl": ScreenAppLimit.SHELL,
        "wslhost": ScreenAppLimit.SHELL,
        "conhost": ScreenAppLimit.SHELL,
        "mintty": ScreenAppLimit.SHELL,
        "putty": ScreenAppLimit.SHELL,
        "kitty": ScreenAppLimit.SHELL,
        "alacritty": ScreenAppLimit.SHELL,
        "tabby": ScreenAppLimit.SHELL,
        "hyper": ScreenAppLimit.SHELL,
        "conemu": ScreenAppLimit.SHELL,
        "conemu64": ScreenAppLimit.SHELL,
        "cmder": ScreenAppLimit.SHELL,
        "ghostty": ScreenAppLimit.SHELL,
        "control": ScreenAppLimit.SYSTEM,
        "mmc": ScreenAppLimit.SYSTEM,
        "regedit": ScreenAppLimit.SYSTEM,
        "taskmgr": ScreenAppLimit.SYSTEM,
        "consent": ScreenAppLimit.SYSTEM,
        "lockapp": ScreenAppLimit.SYSTEM,
        "sechealthui": ScreenAppLimit.SYSTEM,
        "msconfig": ScreenAppLimit.SYSTEM,
        "netplwiz": ScreenAppLimit.SYSTEM,
        "rundll32": ScreenAppLimit.SYSTEM,
        "runtimebroker": ScreenAppLimit.SYSTEM,
        "credentialuibroker": ScreenAppLimit.SYSTEM,
        "diskpart": ScreenAppLimit.SYSTEM,
        "msiexec": ScreenAppLimit.SYSTEM,
    },
    "macos": {
        "com.apple.scripteditor2": ScreenAppLimit.SHELL,
        "com.apple.automator": ScreenAppLimit.SHELL,
        "com.googlecode.iterm2": ScreenAppLimit.SHELL,
        "dev.warp.warp-stable": ScreenAppLimit.SHELL,
        "dev.warp.warp": ScreenAppLimit.SHELL,
        "net.kovidgoyal.kitty": ScreenAppLimit.SHELL,
        "org.alacritty": ScreenAppLimit.SHELL,
        "io.alacritty": ScreenAppLimit.SHELL,
        "com.github.wez.wezterm": ScreenAppLimit.SHELL,
        "com.mitchellh.ghostty": ScreenAppLimit.SHELL,
        "co.zeit.hyper": ScreenAppLimit.SHELL,
        "org.tabby": ScreenAppLimit.SHELL,
        "com.raggesilver.blackbox": ScreenAppLimit.SHELL,
        "com.apple.keychainaccess": ScreenAppLimit.SECRETS,
        "com.apple.coreservices.uiagent": ScreenAppLimit.SYSTEM,
        "com.apple.usernotificationcenter": ScreenAppLimit.SYSTEM,
        "com.apple.diskutility": ScreenAppLimit.SYSTEM,
        "com.apple.installer": ScreenAppLimit.SYSTEM,
        "com.apple.activitymonitor": ScreenAppLimit.SYSTEM,
    },
    "linux": {
        "seahorse": ScreenAppLimit.SECRETS,
        "kitty": ScreenAppLimit.SHELL,
        "alacritty": ScreenAppLimit.SHELL,
        "foot": ScreenAppLimit.SHELL,
        "footclient": ScreenAppLimit.SHELL,
        "terminator": ScreenAppLimit.SHELL,
        "tilix": ScreenAppLimit.SHELL,
        "urxvt": ScreenAppLimit.SHELL,
        "rxvt": ScreenAppLimit.SHELL,
        "st": ScreenAppLimit.SHELL,
        "kgx": ScreenAppLimit.SHELL,
        "ptyxis": ScreenAppLimit.SHELL,
        "guake": ScreenAppLimit.SHELL,
        "yakuake": ScreenAppLimit.SHELL,
        "tilda": ScreenAppLimit.SHELL,
        "sakura": ScreenAppLimit.SHELL,
        "terminology": ScreenAppLimit.SHELL,
        "ghostty": ScreenAppLimit.SHELL,
        "rio": ScreenAppLimit.SHELL,
        "hyper": ScreenAppLimit.SHELL,
        "tabby": ScreenAppLimit.SHELL,
        "gnome-disks": ScreenAppLimit.SYSTEM,
        "gparted": ScreenAppLimit.SYSTEM,
        "dconf-editor": ScreenAppLimit.SYSTEM,
        "gnome-tweaks": ScreenAppLimit.SYSTEM,
        "gnome-system-monitor": ScreenAppLimit.SYSTEM,
    },
    "android": {
        "android": ScreenAppLimit.SYSTEM,
        "com.android.systemui": ScreenAppLimit.SYSTEM,
        "com.android.permissioncontroller": ScreenAppLimit.SYSTEM,
        "com.google.android.permissioncontroller": ScreenAppLimit.SYSTEM,
        "com.android.packageinstaller": ScreenAppLimit.SYSTEM,
        "com.google.android.packageinstaller": ScreenAppLimit.SYSTEM,
        "com.google.android.gms": ScreenAppLimit.SYSTEM,
        "com.android.shell": ScreenAppLimit.SHELL,
    },
}

_SYSTEM_COMBINATIONS: Final[dict[str, tuple[frozenset[str], ...]]] = {
    "windows": (
        frozenset({_SUPER, "l"}),
        frozenset({"ctrl", "alt", "delete"}),
        frozenset({_SUPER, "x"}),
        frozenset({_SUPER, "r"}),
        frozenset({"shift", "delete"}),
    ),
    "macos": (
        frozenset({"ctrl", _SUPER, "q"}),
        frozenset({"shift", _SUPER, "q"}),
        frozenset({"shift", _SUPER, "backspace"}),
        frozenset({"shift", _SUPER, "delete"}),
        frozenset({"alt", _SUPER, "backspace"}),
        frozenset({"alt", _SUPER, "delete"}),
    ),
    "linux": (
        frozenset({_SUPER, "l"}),
        frozenset({"ctrl", "alt", "l"}),
        frozenset({"ctrl", "alt", "delete"}),
        frozenset({"ctrl", "alt", "backspace"}),
        frozenset({"ctrl", "alt", "shift", "page_up"}),
        frozenset({"ctrl", "alt", "shift", "page_down"}),
        frozenset({"alt", "f2"}),
        frozenset({"shift", "delete"}),
        *(frozenset({"ctrl", "alt", f"f{number}"}) for number in range(1, 13)),
    ),
}

# What the refused combinations of macOS and Windows do. The names are the English ones.
_REFUSED_MENU_NAMES: Final[frozenset[str]] = frozenset(
    {
        "clear browsing data",
        "clear history",
        "clear recent history",
        "delete browsing data",
        "delete immediately",
        "delete permanently",
        "empty recycle bin",
        "empty trash",
        "erase deleted items",
        "erase disk",
        "erase junk mail",
        "permanently delete",
        "services",
    }
)

_SAME_KEY: Final[dict[str, str]] = {
    "alt_left": "alt",
    "alt_right": "alt",
    "control": "ctrl",
    "ctrl_left": "ctrl",
    "ctrl_right": "ctrl",
    "shift_left": "shift",
    "shift_right": "shift",
    "esc": "escape",
}

_TYPING_KEYS: Final[dict[str, str | None]] = {
    "space": " ",
    "minus": "-",
    "equal": "=",
    "period": ".",
    "comma": ",",
    "slash": "/",
    "backspace": None,
    "delete": None,
    "insert": None,
}

_DOWNLOADERS: Final = (
    "curl|wget|fetch|aria2c|iwr|irm|invoke-webrequest|invoke-restmethod|downloadstring|downloaddata"
)
_INTERPRETERS: Final = (
    r"sh|bash|zsh|dash|ksh|csh|tcsh|fish|ash|pwsh|powershell|cmd|python[0-9.]*|perl|ruby|node|php"
    r"|osascript|iex|invoke-expression"
)
_RAW_DISKS: Final = r"/dev/(?:sd|hd|vd|xvd|nvme|mmcblk|r?disk|dm-|md[0-9]|mapper/)|\S*physicaldrive"

# How a shape begins, and how it ends anywhere later. As one expression, a long text would take
# seconds.
_LINE_SHAPES: Final[tuple[tuple[re.Pattern[str], re.Pattern[str]], ...]] = (
    (
        re.compile(rf"\b(?:{_DOWNLOADERS})(?:\.exe)?\b"),
        re.compile(
            r"\|[\s;]*"
            r"(?:(?:sudo|doas|env|command|exec|nohup|time|busybox)\s+(?:-\S+\s+|\w+=\S*\s+)*)*"
            rf"(?:\S*/)?(?:{_INTERPRETERS})(?:\.exe)?\b"
        ),
    ),
    (
        re.compile(rf"\b(?:{_INTERPRETERS}|eval|source|exec)\b|(?:^|\s)\.\s"),
        re.compile(rf"(?:\$\(|<\()\s*(?:sudo\s+)?(?:\S*/)?(?:{_DOWNLOADERS})\b"),
    ),
    (
        re.compile(r"\b(?:iex|invoke-expression)\b"),
        re.compile(rf"\b(?:{_DOWNLOADERS}|net\.webclient)\b"),
    ),
    (
        re.compile(r"\bselect (?:disk|volume|partition) \S+"),
        re.compile(r"\bclean\b"),
    ),
)
_TO_A_RAW_DISK = re.compile(rf"(?:\bof=|>\s*)(?:{_RAW_DISKS})")

_FORK_BOMBS: Final[tuple[re.Pattern[str], ...]] = (
    # It begins only where a word does. From every letter on, a long text would take seconds.
    re.compile(r"(?<![\w:.])[\w:.]+(?:\(\))?\{;*[\w:.]+\|[\w:.]+&;*\}"),
    re.compile(r"%0\|%0"),
    re.compile(r"forkwhilefork"),
    re.compile(r"while(?:true|1|\(true\)|\(1\)):?\{?;*(?:os\.)?fork\(\)"),
    re.compile(r"for\(;;\)\{?;*fork\(\)"),
)

_BRACED = re.compile(r"\$\{(\w+)\}")
_FIELD_SEPARATOR = re.compile(r"\$ifs(?:\$[0-9])?")
_SPACES = re.compile(r"\s+")
_HOME_VARIABLES = re.compile(
    r"^(?:\$home|\$userprofile|\$env:(?:userprofile|homepath|homedrive|systemdrive|home)"
    r"|%(?:userprofile|homepath|homedrive|systemdrive|home)%)+$"
)
_DRIVE = re.compile(r"^[a-z]:")

_DELETERS: Final[frozenset[str]] = frozenset(
    {"rm", "rmdir", "rd", "del", "erase", "ri", "remove-item", "srm", "rimraf", "shred", "-delete"}
)
# Commands of Windows that are also words, such as "del" in Spanish.
_DELETERS_AND_WORDS: Final[frozenset[str]] = frozenset({"del", "erase", "rd", "ri"})
_BARE_ROOT = re.compile(r"/|~|[a-z]:")
_SWITCH = re.compile(r"/[a-z?](?::\S*)?|/[a-z]{2,}:\S*|-[a-z]\S*")
# A pipe hands things on to the next command, and so does "find" to the command that it runs.
_HANDS_ON = re.compile(r"[|]| -(?:exec|ok)(?:dir)?(?= )")
# What stands for each thing that a pipe brings, in PowerShell.
_PIPED_IN = ("$_", "$psitem")
_LONE_BACKSLASH = re.compile(r"(?<!\S)\\(?!\S)")
_MOVERS: Final[frozenset[str]] = frozenset({"cd", "chdir", "pushd", "sl", "set-location"})
_EVERYTHING_HERE: Final[frozenset[str]] = frozenset({"*", ".", "./", "./*", ".*", "*.*"})
_FORMATTERS: Final[frozenset[str]] = frozenset(
    {
        "mke2fs",
        "mkswap",
        "wipefs",
        "blkdiscard",
        "format-volume",
        "clear-disk",
        "initialize-disk",
        "remove-partition",
    }
)
_FORMATTERS_WITH: Final[dict[str, frozenset[str]]] = {
    "diskutil": frozenset(
        {
            "erasedisk",
            "erasevolume",
            "reformat",
            "partitiondisk",
            "zerodisk",
            "randomdisk",
            "secureerase",
            "eraseoptical",
            "deletecontainer",
            "deletevolume",
        }
    ),
    "parted": frozenset({"mklabel", "mktable"}),
    "sgdisk": frozenset({"-z", "--zap", "--zap-all", "-o", "--clear"}),
}


class ScreenLimits:
    """The apps, key combinations and text shapes refused on one system."""

    def __init__(self, platform: str) -> None:
        self.platform = platform
        self._apps = _SYSTEM_APPS.get(platform, {})
        self._combinations = _SYSTEM_COMBINATIONS.get(platform, ())

    @classmethod
    def for_platform(cls, platform: str) -> ScreenLimits:
        return cls(platform)

    @staticmethod
    def identity(app_id: str | None) -> str | None:
        if not app_id or not app_id.strip() or has_control(app_id):
            return None
        name = _plain(app_id).strip()
        name = name[max(name.rfind("/"), name.rfind("\\")) + 1 :]
        name = name.removesuffix(".exe")
        if any(character.isalnum() for character in name) and len(name) <= MAX_SCREEN_ID_CHARACTERS:
            return name
        return None

    @staticmethod
    def runs_code(app_id: str | None) -> bool:
        identity = ScreenLimits.identity(app_id)
        if identity is None:
            return False
        return identity in _CODE_RUNNERS or identity.rstrip("0123456789.") in _CODE_RUNNERS

    def person_may_lift(self, limit: ScreenAppLimit) -> bool:
        if limit in (ScreenAppLimit.UNIDENTIFIED, ScreenAppLimit.ITSELF):
            return False
        if limit in (ScreenAppLimit.SYSTEM, ScreenAppLimit.SHELL):
            return self.platform != "android"
        return True

    def app_limit(self, app_id: str | None, app_name: str | None) -> ScreenAppLimit:
        identity = ScreenLimits.identity(app_id)
        if identity is None:
            return ScreenAppLimit.UNIDENTIFIED
        known = self._apps.get(identity)
        if known is not None:
            return known
        if ScreenLimits.runs_code(identity):
            return ScreenAppLimit.SHELL
        pieces = _pieces(identity)
        for piece in pieces:
            word = _WORDS.get(piece)
            if word is not None:
                return word
        written = "".join(pieces)
        label = _pieces(_plain(app_name or ""))
        called = "".join(label)
        for part, limit in _PARTS:
            if self._matches(written, pieces, part) or self._matches(called, label, part):
                return limit
        trimmed = (piece.rstrip("0123456789") for piece in pieces)
        if any(piece.startswith("term") or piece.endswith("term") for piece in trimmed):
            return ScreenAppLimit.SHELL
        return ScreenAppLimit.NONE

    def leaves(self, keys: object) -> bool:
        return (
            self.platform == "android"
            and isinstance(keys, list)
            and len(keys) == 1
            and keys[0] == _SUPER
        )

    def refuses_keys(self, keys: list[str]) -> bool:
        pressed = _pressed(keys)
        return any(combination.issubset(pressed) for combination in self._combinations)

    def refuses_menu(self, path: Sequence[str]) -> bool:
        """The Apple menu ends the session, and services start other programs, such as a terminal."""
        names = [" ".join(_plain(name).split()).rstrip(".\u2026 ") for name in path]
        return names[0] == "apple" or not _REFUSED_MENU_NAMES.isdisjoint(names)

    @staticmethod
    def would_type(keys: list[str]) -> bool:
        return any(_is_typing_key(key) for key in _pressed(keys))

    @staticmethod
    def typed(keys: list[str]) -> str | None:
        pressed = _pressed(keys)
        shifted = "shift" in pressed
        pressed.discard("shift")
        if len(pressed) != 1:
            return None
        single = next(iter(pressed))
        if single == "enter":
            return "\n"
        if single == "tab":
            return "\t"
        if len(single) == 1 and single.isascii() and single.isalpha():
            return single
        if len(single) == 1 and single.isascii() and single.isdigit() and not shifted:
            return single
        if not shifted:
            return _TYPING_KEYS.get(single)
        return None

    @staticmethod
    def refuses_text(text: str) -> bool:
        folded = _fold(text)
        # A backslash alone is the root of a disk. A slash alone can also be between two words.
        rooted = _LONE_BACKSLASH.sub("/.", folded).replace("\\", "/")
        return _has_refused_shape(folded.replace("\\", "")) or _has_refused_shape(rooted)

    def _matches(self, joined: str, pieces: list[str], part: str) -> bool:
        if part not in joined:
            return False
        if self.platform != "android":
            return True
        if part == "tty":
            return any(
                piece.startswith("tty") or piece in {"putty", "mintty", "kitty", "alacritty"}
                for piece in pieces
            )
        if part == "shell":
            return any(
                piece.startswith("shell") or piece.endswith("shell") or "powershell" in piece
                for piece in pieces
            )
        if part == "invest":
            return part in joined.replace("investigat", "")
        return True


def _plain(text: str) -> str:
    out: list[str] = []
    for character in text:
        code = ord(character)
        if 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0).lower())
        elif code == 0x3000:
            out.append(" ")
        else:
            out.append(character.lower())
    return "".join(out)


def _pieces(text: str) -> list[str]:
    pieces: list[str] = []
    current: list[str] = []
    for character in text:
        if character.isalnum():
            current.append(character)
        elif current:
            pieces.append("".join(current))
            current.clear()
    if current:
        pieces.append("".join(current))
    return pieces


def _pressed(keys: list[str]) -> set[str]:
    return {_SAME_KEY.get(key.strip().lower(), key.strip().lower()) for key in keys}


def _is_typing_key(key: str) -> bool:
    return key in _TYPING_KEYS or (len(key) == 1 and key.isascii() and key.isalnum())


def has_control(text: str) -> bool:
    """True for a C0 or C1 control character, matching char.IsControl in .NET."""
    return any(unicodedata.category(character) == "Cc" for character in text)


def _fold(text: str) -> str:
    plain = _plain(text).replace("\r\n", "\n").replace("\r", "\n")
    characters: list[str] = []
    for character in plain:
        if character in ("'", '"', "^") or unicodedata.category(character) == "Cf":
            continue
        characters.append("$(" if character == "`" else character)
    joined = "".join(characters).replace("\\\n", "")
    joined = joined.replace("\n", " ; ").replace("\t", " ")
    joined = _BRACED.sub(r"$\1", joined)
    return _FIELD_SEPARATOR.sub(" ", joined)


def _has_refused_shape(folded: str) -> bool:
    line = _SPACES.sub(" ", folded).strip()
    packed = _SPACES.sub("", folded)
    if (
        any(_has_both(line, *shape) for shape in _LINE_SHAPES)
        or _TO_A_RAW_DISK.search(line)
        or any(shape.search(packed) for shape in _FORK_BOMBS)
    ):
        return True
    at_root_or_home = False
    for command in re.split(r"[;&()]", line):
        if not command:
            continue
        parts = [re.findall(r"[^ {}]+", part) for part in _HANDS_ON.split(command)]
        tokens = [token for part in parts for token in part]
        if not tokens:
            continue
        programs = [_program(token) for token in tokens]
        if _formats_a_disk(parts, tokens, programs) or _deletes_a_root_or_home(
            parts, tokens, programs, at_root_or_home
        ):
            return True
        for index, program in enumerate(programs):
            if program in _MOVERS:
                at_root_or_home = index == len(tokens) - 1 or _is_root_or_home(tokens[index + 1])
                break
    return False


def _has_both(line: str, begins: re.Pattern[str], ends: re.Pattern[str]) -> bool:
    begun = begins.search(line)
    return begun is not None and ends.search(line, begun.end()) is not None


def _program(token: str) -> str:
    name = token[token.rfind("/") + 1 :]
    if name.endswith((".exe", ".com")):
        return name[:-4]
    return name


def _deletes_a_root_or_home(
    parts: list[list[str]], tokens: list[str], programs: list[str], at_root_or_home: bool
) -> bool:
    deleters = _DELETERS.intersection(programs)
    if not deleters:
        return False
    if at_root_or_home and any(token in _EVERYTHING_HERE for token in tokens):
        return True
    roots = [token for token in tokens if _is_root_or_home(token)]
    if deleters <= _DELETERS_AND_WORDS and all(map(_BARE_ROOT.fullmatch, roots)):
        return _deletes_a_bare_root(parts)
    return bool(roots)


def _deletes_a_bare_root(parts: list[list[str]]) -> bool:
    """Whether a slash, a tilde or a drive is what a command deletes, and not a sign in a text."""
    piped = False
    for part in parts:
        for given, switched in _given(part, _DELETERS_AND_WORDS):
            roots = [_is_root_or_home(word) for word in given]
            if (any(roots) if switched else bool(roots) and all(roots)) or (
                piped and (switched or not given)
            ):
                return True
        piped = piped or any(map(_is_root_or_home, part))
    return False


def _given(words: list[str], names: frozenset[str]) -> Iterator[tuple[list[str], bool]]:
    """What each command of Windows with one of the names is given, and whether it has a switch."""
    starts = [index + 1 for index, word in enumerate(words) if _program(word) in names]
    for start, following in pairwise([*starts, len(words) + 1]):
        given: list[str] = []
        switched = False
        for word in words[start : following - 1]:
            if "<" in word or ">" in word:
                # What the command says goes there.
                break
            if _SWITCH.fullmatch(word):
                switched = True
            elif _is_root_or_home(word) or (
                any(map(str.isalnum, word)) and not word.startswith(_PIPED_IN)
            ):
                given.append(word)
        yield given, switched


def _formats_a_disk(parts: list[list[str]], tokens: list[str], programs: list[str]) -> bool:
    if any(
        program in _FORMATTERS or program.startswith(("mkfs", "newfs")) for program in programs
    ) or (programs and programs[0] == "diskpart"):
        return True
    for tool, destructive in _FORMATTERS_WITH.items():
        if tool in programs and any(token in destructive for token in tokens):
            return True
    for part in parts:
        for given, switched in _given(part, frozenset({"format"})):
            drives = [bool(_DRIVE.match(word)) and len(word) <= 3 for word in given]
            # In a text more words follow, as in "the date format is a: day".
            if (any(drives) if switched else bool(drives) and all(drives)) or any(
                word.startswith("fs=") for word in given
            ):
                return True
    return False


def _is_root_or_home(token: str) -> bool:
    rooted = token.startswith("/") or bool(_DRIVE.match(token))
    path = token[2:] if _DRIVE.match(token) else token
    steps: list[str] = []
    for step in path.split("/"):
        if not step:
            continue
        if step == "..":
            if steps:
                steps.pop()
        elif step != ".":
            steps.append(step)
    while steps and all(character in "*?." for character in steps[-1]):
        steps.pop()
    if rooted:
        return (
            len(steps) == 0
            or (len(steps) <= 2 and steps[0] in {"home", "users"})
            or (len(steps) == 1 and steps[0] == "root")
        )
    first = path.split("/", 1)[0]
    return len(steps) <= 1 and (first.startswith("~") or bool(_HOME_VARIABLES.match(first)))


def valid_key_names(keys: list[object]) -> bool:
    return all(isinstance(key, str) and key in KEY_NAMES for key in keys)
