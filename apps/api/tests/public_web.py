"""Web servers on the loopback address for the tests of ``PublicHttp``, and a resolver that answers as a test says.

Raw sockets, not ``http.server``: the tests need the answers that no well-behaved server sends (a length that lies, a
body that drips, a header block without end). Nothing here leaves the machine: every name resolves through ``Names``.
"""

from __future__ import annotations

import datetime
import socket
import ssl
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app.kernel.infrastructure.public_http import PublicHttp, is_public_address

USER_AGENT = "TestReader/1.0"


@dataclass(frozen=True)
class Seen:
    method: str
    target: str
    headers: dict[str, str]  # names in lower case
    body: bytes = b""  # as long as Content-Length says

    @property
    def path(self) -> str:
        return self.target.split("?", 1)[0]


@dataclass
class Site:
    port: int
    requests: list[Seen] = field(default_factory=list)
    connections: int = 0
    server_names: list[str] = field(default_factory=list)  # what TLS clients asked for (SNI)


Reply = bytes | Iterable[bytes]
Respond = Callable[[Seen], Reply]


def reply(
    status: int = 200,
    body: bytes = b"",
    *,
    content_type: str | None = "text/html; charset=utf-8",
    headers: Sequence[tuple[str, str]] = (),
    length: int | None = None,
) -> bytes:
    """One whole answer. ``length`` lets ``Content-Length`` say something other than the truth."""
    lines = [f"HTTP/1.1 {status} Answer"]
    if content_type is not None:
        lines.append(f"Content-Type: {content_type}")
    lines.append(f"Content-Length: {len(body) if length is None else length}")
    lines.extend(f"{name}: {value}" for name, value in headers)
    lines.append("Connection: close")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8") + body


def redirect(location: str, status: int = 302) -> bytes:
    return reply(status, headers=[("Location", location)])


def drip(start: bytes, piece: bytes, *, every: float = 0.05, times: int = 2000) -> Iterator[bytes]:
    """``start`` at once, then ``piece`` again and again with a pause, far longer than any test's deadline."""
    yield start
    for _ in range(times):
        time.sleep(every)
        yield piece


@contextmanager
def web_server(respond: Respond, *, tls: ssl.SSLContext | None = None) -> Iterator[Site]:
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(0.02)
    site = Site(port=listener.getsockname()[1])
    stop = threading.Event()
    lock = threading.Lock()
    if tls is not None:
        tls.sni_callback = lambda _socket, name, _context: site.server_names.append(name or "")

    def serve(connection: socket.socket) -> None:
        with connection:
            connection.settimeout(10)
            try:
                stream = tls.wrap_socket(connection, server_side=True) if tls is not None else connection
                received = b""
                while b"\r\n\r\n" not in received:
                    piece = stream.recv(65536)
                    if not piece:
                        return
                    received += piece
                top, body = received.split(b"\r\n\r\n", 1)
                head = top.decode("latin-1").split("\r\n")
                method, target, _version = head[0].split(" ", 2)
                headers = {name.lower(): value.strip() for name, value in (line.split(":", 1) for line in head[1:])}
                while len(body) < int(headers.get("content-length", "0")):
                    piece = stream.recv(65536)
                    if not piece:
                        return
                    body += piece
                seen = Seen(method, target, headers, body)
                with lock:
                    site.requests.append(seen)
                answer = respond(seen)
                for piece in (answer,) if isinstance(answer, bytes) else answer:
                    if stop.is_set():
                        return
                    stream.sendall(piece)
                stream.close()
            except (OSError, ValueError):
                return  # the client gave up, refused the certificate, or sent something this server does not read

    def accept() -> None:
        while not stop.is_set():
            try:
                connection, _address = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            site.connections += 1
            threading.Thread(target=serve, args=(connection,), daemon=True).start()

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    try:
        yield site
    finally:
        stop.set()
        thread.join(timeout=2)
        listener.close()


class Names:
    """A resolver that answers from a table, and records what it was asked.

    A value is the addresses of a name, or a list of such answers: the first lookup gets the first, the next lookup
    the next, and the last one repeats. That is a name whose owner changes what it answers (DNS rebinding).
    """

    def __init__(self, table: dict[str, list[str] | list[list[str]]]) -> None:
        self._answers = {
            name: list(value) if value and isinstance(value[0], list) else [value] for name, value in table.items()
        }
        self.calls: list[str] = []

    def point(self, host: str, *addresses: str) -> None:
        """Change what a name answers, from now on."""
        self._answers[host] = [list(addresses)]

    def __call__(self, host: str, port: int) -> list[str]:
        self.calls.append(host)
        answers = self._answers.get(host)
        if answers is None:
            raise socket.gaierror(socket.EAI_NONAME, "no such name")
        return list(answers.pop(0) if len(answers) > 1 else answers[0])


def loopback_allowed(address: str) -> bool:
    """The check of addresses the tests use: the product's own, and the one loopback address the server is on."""
    return address == "127.0.0.1" or is_public_address(address)


def client(
    names: Names,
    *,
    http: Site | None = None,
    https: Site | None = None,
    trust: ssl.SSLContext | None = None,
    check: Callable[[str], bool] = loopback_allowed,
) -> PublicHttp:
    ports = {"http": http.port if http else 80, "https": https.port if https else 443}
    return PublicHttp(USER_AGENT, check=check, resolve=names, ports=ports, ssl_context=trust)


class Authority:
    """A certificate authority made for one test run, so that TLS is checked without any certificate from outside."""

    def __init__(self) -> None:
        self._key = ec.generate_private_key(ec.SECP384R1())
        self._name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test authority")])
        identifier = x509.SubjectKeyIdentifier.from_public_key(self._key.public_key())
        self.certificate = (
            self._builder(self._name, self._key)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(identifier, critical=False)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .sign(self._key, hashes.SHA384())
        )

    def _builder(self, subject: x509.Name, key: ec.EllipticCurvePrivateKey) -> x509.CertificateBuilder:
        now = datetime.datetime.now(datetime.UTC)
        return (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(self._name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=1))
        )

    def server_context(self, *names: str) -> ssl.SSLContext:
        key = ec.generate_private_key(ec.SECP384R1())
        leaf = (
            self._builder(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])]), key)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(name) for name in names]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(self._key.public_key()),
                critical=False,
            )
            .sign(self._key, hashes.SHA384())
        )
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        with tempfile.TemporaryDirectory() as folder:
            chain = Path(folder) / "chain.pem"
            chain.write_bytes(
                leaf.public_bytes(serialization.Encoding.PEM)
                + key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            )
            context.load_cert_chain(chain)
        return context

    def client_context(self) -> ssl.SSLContext:
        return ssl.create_default_context(cadata=self.certificate.public_bytes(serialization.Encoding.PEM).decode())
