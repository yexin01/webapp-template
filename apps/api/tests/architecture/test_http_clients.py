"""Only ``PublicHttp`` requests an address that a user, a model or a document named (SEC-01, SCR-01, T-30).

Every place in the source folders that builds an HTTP client is listed here with the host that client talks to. A new
one fails this test until its line says which host that is. An address that somebody else gave has no line to write: it goes to
``app.kernel.infrastructure.public_http.PublicHttp``, which checks it.

The scan reads names, so there is what it cannot see, and a review has to: a client that another library makes for
itself (a provider's SDK, ``loop.create_connection``, httpx's private modules), one reached through ``importlib`` or
``getattr``, a program run to fetch something, and an absolute URL given to a client whose host is fixed by
``base_url``, which httpx then requests instead.
"""

from __future__ import annotations

import ast
from collections.abc import Sequence
from pathlib import Path

import pytest

import app

ROOT = Path(app.__file__).parents[1]  # the folder that holds app/
PUBLIC = "PublicHttp"

# An app that copied this test puts its own here: the folders of its code, and the files in them that build a client.
SOURCE_FOLDERS = ("app",)
# A file that builds a client, by its path from ROOT, and the fixed host it talks to. One line each.
CLIENTS: dict[str, str] = {
    "app/kernel/infrastructure/public_http.py": "any public address, each one checked: the only client that takes one",
    "app/modules/connectors/adapters/client.py": "the servers of CONNECTORS_SERVERS, never one from a request",  # pack:connectors
    "app/modules/email/adapters.py": "api.resend.com, written in the code",  # pack:resend
    "app/modules/files/adapters/s3.py": "the store of FILES_S3_ENDPOINT, never an address from a request",  # pack:files
    "app/modules/identity/adapters/clerk.py": "the Clerk addresses of the configuration, never one from a request",
    "app/modules/llm/adapters/check.py": "a provider's host written in the code, or that of the configured base URL",  # pack:llm
    "app/modules/scrape/adapters/firecrawl.py": "api.firecrawl.dev, written in the code",  # pack:scrape
    "app/modules/websearch/adapters/http.py": "api.search.brave.com, api.tavily.com or api.exa.ai, written in the code",  # pack:websearch
    "app/modules/rerank/adapters/http.py": "a reranker's host written in the code, or that of RERANK_BASE_URL",  # pack:rerank
    "app/modules/ocr/adapters/mistral.py": "api.mistral.ai, written in the code",  # pack:ocr
    "app/modules/scholar/adapters/http.py": "api.openalex.org, api.crossref.org or api.semanticscholar.org, written in the code",  # pack:scholar
}
# A file that builds a PublicHttp of the product, by its path from ROOT: one each, with its user agent alone.
PUBLIC_CLIENTS: dict[str, int] = {}
PUBLIC_CLIENTS["app/modules/outgoing_webhooks/module.py"] = 1  # pack:outgoing-webhooks
PUBLIC_CLIENTS["app/modules/scrape/module.py"] = 1  # pack:scrape

# What opens a connection, or is a connection waiting to be opened.
BUILDERS = frozenset(
    {
        "Client",
        "AsyncClient",
        "HTTPTransport",
        "AsyncHTTPTransport",
        "get",
        "post",
        "put",
        "patch",
        "delete",
        "head",
        "options",
        "request",
        "stream",
        "HTTPConnection",
        "AsyncHTTPConnection",
        "HTTP11Connection",
        "HTTP2Connection",
        "ConnectionPool",
        "AsyncConnectionPool",
        "HTTPProxy",
        "AsyncHTTPProxy",
        "SOCKSProxy",
        "AsyncSOCKSProxy",
        "SyncBackend",
        "AnyIOBackend",
    }
)
LIBRARIES = frozenset({"httpx", "httpcore"})
# Modules that open a connection by these names only.
OPENERS = {
    "anyio": frozenset({"connect_tcp", "connect_unix"}),
    "asyncio": frozenset({"open_connection", "open_unix_connection"}),
    "jwt": frozenset({"PyJWKClient"}),  # fetches keys from whatever URL it is given
    "socket": frozenset({"socket", "create_connection"}),
    "ssl": frozenset({"get_server_certificate"}),
}
# Other ways to fetch a URL, or to speak another protocol with whatever host is named, none of which the API has a
# use for.
OTHER_CLIENTS = (
    "urllib.request",
    "http.client",
    "xmlrpc.client",
    "requests",
    "aiohttp",
    "urllib3",
    "httplib2",
    "pycurl",
    "websocket",
    "websockets",
    "ftplib",
    "imaplib",
    "nntplib",
    "poplib",
    "smtplib",
    "telnetlib",
)
# A package of which a submodule is such a client: ``import urllib`` is enough to reach ``urllib.request``.
PARENTS = frozenset(name.split(".")[0] for name in OTHER_CLIENTS if "." in name)


def _is_other_client(module: str) -> bool:
    return any(module == other or module.startswith(f"{other}.") for other in OTHER_CLIENTS)


def _opens(library: str, name: str) -> bool:
    """Whether ``library.name`` is something that opens a connection."""
    if library in LIBRARIES:
        return name in BUILDERS
    if library in PARENTS:
        return _is_other_client(f"{library}.{name}")
    return name in OPENERS.get(library, frozenset())


def _annotations(tree: ast.AST) -> set[int]:
    """The nodes of a file's annotations, by identity: a name in one builds nothing."""
    found: set[int] = set()
    for node in ast.walk(tree):
        for name in ("annotation", "returns"):
            value = getattr(node, name, None)
            if isinstance(value, ast.AST):
                found.update(id(inner) for inner in ast.walk(value))
    return found


def client_uses(source: str) -> list[str]:
    """What in a source file builds an HTTP client. A type annotation builds nothing."""
    tree = ast.parse(source)
    annotated = _annotations(tree)
    modules: dict[str, str] = {}  # the name a file knows a library by
    names: dict[str, str] = {}  # the name a file knows one of its builders by
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if _is_other_client(alias.name):
                    found.append(alias.name)
                elif root in LIBRARIES or root in PARENTS or root in OPENERS:
                    modules[alias.asname or root] = root
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            root = node.module.split(".")[0]
            for alias in node.names:
                if _is_other_client(node.module) or _is_other_client(f"{node.module}.{alias.name}"):
                    found.append(f"{node.module}.{alias.name}")
                elif alias.name == "*":
                    if root in LIBRARIES or root in OPENERS:
                        found.append(f"{node.module}.*")
                elif _opens(root, alias.name):
                    names[alias.asname or alias.name] = f"{node.module}.{alias.name}"

    for node in ast.walk(tree):
        if id(node) in annotated:
            continue
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in modules:
            if _opens(modules[node.value.id], node.attr):
                found.append(f"{modules[node.value.id]}.{node.attr}")
        elif isinstance(node, ast.Name) and node.id in names:
            found.append(names[node.id])
    return found


def sources(root: Path = ROOT, folders: Sequence[str] = SOURCE_FOLDERS) -> dict[str, str]:
    missing = [folder for folder in folders if not (root / folder).is_dir()]
    assert missing == [], f"no source folder {missing} in {root}"
    return {
        path.relative_to(root).as_posix(): path.read_text()
        for folder in folders
        for path in sorted((root / folder).rglob("*.py"))
    }


def test_every_file_that_builds_an_http_client_says_which_host_it_talks_to() -> None:
    """SEC-01: a client for an address from a user cannot be added without this test failing."""
    unlisted = {path: uses for path, text in sources().items() if path not in CLIENTS and (uses := client_uses(text))}

    assert unlisted == {}, (
        "A new HTTP client. If it talks to a host that the code or the configuration fixes, add a line to CLIENTS with "
        "that host. If the address comes from a user, a model or a document, use PublicHttp instead (SEC-01)."
    )


def test_every_source_folder_is_scanned(tmp_path: Path) -> None:
    """A folder of an app's own is scanned beside app/, and a name that is no folder stops the scan: a scan of
    nothing would pass whatever the app builds."""
    for folder in ("app", "shelf"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "a.py").write_text("import httpx\n", encoding="utf-8")

    assert list(sources(tmp_path, ("app", "shelf"))) == ["app/a.py", "shelf/a.py"]
    with pytest.raises(AssertionError, match="no source folder"):
        sources(tmp_path, ("app", "shelfs"))


def test_no_line_of_the_list_is_left_over() -> None:
    files = sources()

    assert {path for path in CLIENTS if path not in files or not client_uses(files[path])} == set()


def public_client_uses(source: str) -> tuple[int, list[str]]:
    """How often a file builds ``PublicHttp``, and what is wrong with how it handles the class. Its check, resolver,
    ports and certificates are parameters for tests, so the class is called by its name with the user agent alone:
    under another name, or handed on as a value, it could be built with anything."""
    tree = ast.parse(source)
    annotated, built, wrong = _annotations(tree), 0, []
    called: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            wrong += [f"imported as {alias.asname}" for alias in node.names if alias.name == PUBLIC and alias.asname]
        elif isinstance(node, ast.Call) and _name_of(node.func) == PUBLIC:
            built += 1
            called.add(id(node.func))
            keywords = [keyword.arg for keyword in node.keywords]
            starred = any(isinstance(argument, ast.Starred) for argument in node.args)
            if starred or len(node.args) + len(keywords) != 1 or keywords not in ([], ["user_agent"]):
                wrong.append(f"built as {ast.unparse(node)}")
    wrong += [
        f"handed on at line {node.lineno}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Name | ast.Attribute)
        and _name_of(node) == PUBLIC
        and id(node) not in annotated | called
    ]
    return built, wrong


def _name_of(node: ast.AST) -> str:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def test_the_product_builds_the_public_client_with_nothing_but_its_user_agent() -> None:
    """SCR-01."""
    uses = {path: public_client_uses(text) for path, text in sources().items()}

    assert {path: wrong for path, (_, wrong) in uses.items() if wrong} == {}
    assert {path: built for path, (built, _) in uses.items() if built} == PUBLIC_CLIENTS


@pytest.mark.parametrize(
    "source",
    [
        "from x import PublicHttp as Web\nWeb('agent', check=allow)",
        "from x import PublicHttp\npartial(PublicHttp, check=allow)",
        "from x import PublicHttp\nfactory = PublicHttp",
        "from x import PublicHttp\nclass Mine(PublicHttp): pass",
        "from x import PublicHttp\nPublicHttp('agent', check=allow)",
        "from x import PublicHttp\nPublicHttp(**options)",
        "from x import PublicHttp\nPublicHttp(*options)",
        "import x\nx.PublicHttp('agent', resolver=names)",
        "import x\nfactory = x.PublicHttp",
    ],
)
def test_the_scan_sees_a_public_client_built_in_another_way(source: str) -> None:
    assert public_client_uses(source)[1] != []


@pytest.mark.parametrize(
    "source",
    [
        "from x import PublicHttp\nhttp: PublicHttp = PublicHttp(settings.user_agent)",
        "from x import PublicHttp\ndef f(http: PublicHttp) -> PublicHttp:\n    return http",
        "from x import PublicHttp\nlambda: PublicHttp(user_agent='agent')",
    ],
)
def test_the_scan_allows_the_public_client_as_the_product_builds_it(source: str) -> None:
    assert public_client_uses(source)[1] == []


@pytest.mark.parametrize(
    "source",
    [
        "import httpx\nhttpx.Client()",
        "import httpx as web\nweb.get(url)",
        "import httpx\nfactory = httpx.AsyncClient",
        "from httpx import Client\nClient(base_url=url)",
        "from httpx import stream as fetch\nfetch('GET', url)",
        "from httpx import *",
        "import httpcore\nhttpcore.ConnectionPool()",
        "from httpcore import HTTPProxy\nHTTPProxy(url)",
        "import urllib.request",
        "from urllib.request import urlopen",
        "from urllib import request",
        "import http.client",
        "from http import client",
        "import requests",
        "def fetch():\n    import requests\n",
        "import socket\nsocket.create_connection((host, port))",
        "import socket as net\nnet.socket()",
        "from socket import socket\nsocket()",
        "from socket import create_connection as open_one\nopen_one((host, port))",
        "import asyncio\nasyncio.open_connection(host, port)",
        "from asyncio import open_connection\nopen_connection(host, port)",
        "import urllib\nurllib.request.urlopen(url)",
        "import urllib.parse\nurllib.request.urlopen(url)",
        "import urllib.request as web\nweb.urlopen(url)",
        "import http\nhttp.client.HTTPConnection(host)",
        "from http.client import HTTPConnection",
        "import jwt\njwt.PyJWKClient(url)",
        "from jwt import PyJWKClient\nPyJWKClient(url)",
        "import anyio\nanyio.connect_tcp(host, port)",
        "from anyio import connect_unix\nconnect_unix(path)",
        "import ssl\nssl.get_server_certificate((host, port))",
        "import smtplib\nsmtplib.SMTP(host)",
        "from ftplib import FTP\nFTP(host)",
        "import poplib",
        "import imaplib",
        "import nntplib",
        "import telnetlib",
        "import xmlrpc.client",
        "import xmlrpc\nxmlrpc.client.ServerProxy(url)",
        "from websockets.sync.client import connect\nconnect(url)",
        "import websocket",
    ],
)
def test_the_scan_sees_a_client(source: str) -> None:
    assert client_uses(source) != []


@pytest.mark.parametrize(
    "source",
    [
        "import httpx\ndef send(client: httpx.Client) -> httpx.Response: ...",
        "import httpx\ntry:\n    pass\nexcept httpx.TimeoutException:\n    pass",
        "import httpx\nlimits = httpx.Timeout(5)",
        "from httpx import HTTPError, Response",
        "from urllib.parse import urlsplit",
        "from app.modules.projects.adapters import get\nget()",
        "import socket\nsocket.getaddrinfo(host, 443)",
        "import socket\ndef f(connection: socket.socket) -> None: ...",
        "import asyncio\nasyncio.run(main())",
        "import jwt\njwt.decode(token, key)",
        "from http import HTTPStatus\nHTTPStatus.OK",
        "import urllib.parse\nurllib.parse.urlsplit(url)",
        "def f(http):\n    return http.client",
        "import ssl\ncontext = ssl.create_default_context()",
        "from anyio import to_thread\nto_thread.run_sync(work)",
    ],
)
def test_the_scan_leaves_other_code_alone(source: str) -> None:
    assert client_uses(source) == []
