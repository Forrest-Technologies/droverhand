"""Fail-closed rules for values exposed to sandbox processes or the broker."""

import ipaddress
import re
import unicodedata
from collections.abc import Iterable

MAX_VALUE_CHARACTERS = 16 * 1024
MAX_BOTS = 200
MAX_HOSTS = 20
MAX_DESCRIPTION_CHARACTERS = 200
CONFIRM_RAW = (
    "Keeping the real value in the sandbox must be confirmed: a bot steered by "
    "something it reads could send it anywhere its network allows."
)

_NAME = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$", re.ASCII)
_HOST = re.compile(
    r"^(?:\*\.)?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$",
    re.ASCII,
)
_RESERVED_NAMES = frozenset(
    """PATH HOME USER LOGNAME SHELL PWD OLDPWD TERM IFS ENV BASH_ENV BASHOPTS
    SHELLOPTS CDPATH GLOBIGNORE PROMPT_COMMAND PS4 TMPDIR DISPLAY XAUTHORITY
    SSH_AUTH_SOCK NODE_OPTIONS NODE_PATH PYTHONPATH PYTHONHOME PYTHONSTARTUP PERL5LIB
    PERL5OPT RUBYOPT JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS HTTP_PROXY HTTPS_PROXY ALL_PROXY
    NO_PROXY SSL_CERT_FILE SSL_CERT_DIR SSLKEYLOGFILE REQUESTS_CA_BUNDLE CURL_CA_BUNDLE
    NODE_EXTRA_CA_CERTS NODE_TLS_REJECT_UNAUTHORIZED GIT_SSL_CAINFO GIT_SSL_NO_VERIFY OPENSSL_CONF
    OPENSSL_ENGINES OPENSSL_MODULES GIT_SSH GIT_SSH_COMMAND GIT_ASKPASS GIT_PROXY_COMMAND
    GIT_EXTERNAL_DIFF GIT_PAGER GIT_EDITOR GIT_EXEC_PATH GIT_TEMPLATE_DIR GCONV_PATH
    SSH_ASKPASS SSH_ASKPASS_REQUIRE _JAVA_OPTIONS GIT_CONFIG GIT_DIR GIT_WORK_TREE
    GIT_CURL_VERBOSE FTP_PROXY GOPROXY GOFLAGS GOINSECURE NIX_SSL_CERT_FILE AWS_CA_BUNDLE
    DENO_CERT GRPC_DEFAULT_SSL_ROOTS_FILE_PATH PYTHONHTTPSVERIFY RUBYLIB GEM_PATH ZDOTDIR
    XDG_CONFIG_HOME KUBECONFIG DOCKER_HOST""".split()  # noqa: SIM905
)
_RESERVED_PREFIXES = (
    "LD_",
    "DYLD_",
    "DROVER_",
    "GIT_CONFIG_",
    "GIT_TRACE",
    "NPM_CONFIG_",
    "PIP_",
    "CARGO_HTTP_",
    "YARN_",
    "BUNDLE_",
    "GLOBAL_AGENT_",
)
_INTERNAL_SUFFIXES = (
    ".internal",
    ".local",
    ".localhost",
    ".lan",
    ".home.arpa",
    ".localdomain",
    ".cluster.local",
    ".intranet",
    ".corp",
)


def name_problem(name: str) -> str | None:
    if not name:
        return "Give the secret a name, such as DEPLOY_TOKEN."
    if _NAME.fullmatch(name) is None:
        return (
            "A name uses capital letters, digits and underscores, starts with a letter "
            "or underscore, and has at most 64 characters."
        )
    if name in _RESERVED_NAMES or name.startswith(_RESERVED_PREFIXES):
        return f"{name} is reserved, because it changes how programs start or reach the network. Choose another name."
    return None


def value_problem(value: str) -> str | None:
    if not value:
        return "Paste the value to save."
    units = _utf16_units(value)
    if units is None or units > MAX_VALUE_CHARACTERS:
        return f"A value has at most {MAX_VALUE_CHARACTERS} characters."
    if "\0" in value:
        return "A value cannot contain a null character."
    return None


def description_problem(description: str) -> str | None:
    units = _utf16_units(description)
    if units is None or units > MAX_DESCRIPTION_CHARACTERS:
        return f"A description has at most {MAX_DESCRIPTION_CHARACTERS} characters."
    if any(unicodedata.category(character) == "Cc" for character in description):
        return "A description is one line of plain text."
    return None


def _utf16_units(value: str) -> int | None:
    try:
        return len(value.encode("utf-16-le")) // 2
    except UnicodeEncodeError:
        return None


def normalize_hosts(hosts: Iterable[str] | None) -> list[str]:
    return list(
        dict.fromkeys(
            host.strip().rstrip(".").lower() for host in hosts or () if host.strip().rstrip(".")
        )
    )


def host_problem(host: str) -> str | None:
    if not host or len(host) > 253:
        return "A host is a name such as api.example.com."
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        return (
            f"{host} is an address. Give the host name the service uses, such as api.example.com."
        )
    private_name = "." + host.lstrip("*.")
    if private_name.endswith(_INTERNAL_SUFFIXES):
        return f"{host} is a name for a private network. A value may only be sent to a public host."
    if _HOST.fullmatch(host) is None:
        return (
            f"{host} is not a host name. Write it as api.example.com, or "
            "*.example.com for every name under it, with no scheme, port or path."
        )
    return None


def binding_problem(mode: str, hosts: list[str], scope: str, confirmed: bool) -> str | None:
    if mode not in {"brokered", "raw"}:
        return "Choose whether the value goes through the broker or is kept in the sandbox."
    if scope not in {"space", "bots", "project"}:
        return "Choose who may use the secret: every bot, chosen bots, or a project."
    if mode == "raw":
        if hosts:
            return (
                "A value kept in the sandbox is not sent through the broker, so it takes no hosts."
            )
        if scope == "project":
            return "A project secret must go through the broker, so its value never sits in a sandbox other projects use."
        if not confirmed:
            return CONFIRM_RAW
        return None
    if not hosts:
        return "Add at least one host this value may be sent to, such as api.example.com."
    if len(hosts) > MAX_HOSTS:
        return f"A secret may be sent to at most {MAX_HOSTS} hosts."
    return next((problem for host in hosts if (problem := host_problem(host))), None)
