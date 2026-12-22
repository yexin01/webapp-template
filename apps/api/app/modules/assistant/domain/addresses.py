"""Which addresses a tool may open in a conversation (AST-05, T-29): the ones the user wrote, or that an earlier
result of the conversation contained.

A model that a page has talked into it could put what it read into an address and so send it out. So the model only
chooses among addresses that somebody else showed it, and a result teaches an address only when the model could not
have put it there, by having it echoed. What the model wrote is the text of every argument of every call of the
conversation, save an argument that is letter for letter an address already shown. A result's address is not learned
when, with both sides percent-decoded to a fixed point, punycode read and letters folded:

* the model wrote its host before anybody showed that host;
* the model wrote the first part of its path after a slash ("/docs" of "/docs/intro");
* the model wrote one of its query parameters, or the value of one;
* it holds a user name or a password, or more parameters than any honest address.

This refuses some honest addresses (a search for "site:example.com" does not teach example.com's pages unless the user
named the site); the user can paste an address then. What a tool gets is the spelling of the source, with the scheme
and host in lower case and no fragment, so that the model's own letters carry nothing.

What the rule cannot see: a tool that builds an address out of the model's words, which none here does; which of the
addresses shown the model opens, which says a little to their owner (at most ``ASSISTANT_MAX_STEPS`` times a run);
and an address the user themselves writes, even one an answer asked them to write.

An address is ``http`` or ``https``. In what the user wrote, a domain with a path counts too ("example.com/pricing");
in what a tool returned only an address with its scheme does.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import unquote_plus, urlsplit, urlunsplit

# Longer than any address a browser accepts, so what is longer is not one.
MAX_ADDRESS_CHARS = 2048
# Percent-decoding stops after this many rounds: nothing honest is encoded this often.
_MAX_DECODINGS = 8
# A query value this long, found in the model's words, was put there by the model: shorter ones meet by chance.
_MIN_VALUE_CHARS = 4
# Each parameter is looked for in all the model wrote, so an address with more is refused rather than searched.
_MAX_PARAMETERS = 50

# Characters that end an address in prose, in Markdown or in JSON: a backslash is how JSON writes a line break.
_URL = re.compile(r"https?://[^\s<>\"`\\{}|^]+", re.IGNORECASE)
# A domain that nothing before it joins to a word, a path or an e-mail address: "example.com/pricing".
_DOMAIN = re.compile(
    r"(?<![\w@./:-])"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}(?![\w@-])"
    r"(?::\d{2,5})?"
    r"(?:[/?#][^\s<>\"`\\{}|^]*)?",
    re.IGNORECASE,
)
_PUNYCODE = re.compile(r"xn--[a-z0-9-]+")
_TRAILING = ".,;:!?'*"
_PAIRS = {")": "(", "]": "["}


def _trimmed(url: str) -> str:
    """``url`` without the punctuation a sentence puts after it, and without a bracket that closes around it."""
    while url:
        last = url[-1]
        opening = _PAIRS.get(last)
        if last in _TRAILING or (opening is not None and url.count(opening) < url.count(last)):
            url = url[:-1]
        else:
            break
    return url


def normalized(url: str) -> str | None:
    """The form two spellings of one address share, or None when ``url`` is no ``http(s)`` address: the scheme and
    host in lower case, without the port its scheme implies, the host's final dot, a final slash or the fragment."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").rstrip(".")
    if scheme not in ("http", "https") or not host:
        return None
    if ":" in host:  # an IPv6 address
        host = f"[{host}]"
    userinfo = parts.netloc.rpartition("@")[0]
    at = f"{userinfo}@" if userinfo else ""
    number = "" if port in (None, 80 if scheme == "http" else 443) else f":{port}"
    query = f"?{parts.query}" if parts.query else ""
    return f"{scheme}://{at}{host}{number}{parts.path.rstrip('/')}{query}"


def urls_in(text: str, end: int | None = None) -> list[str]:
    """The ``http(s)`` addresses ``text`` holds, as written, in order; with ``end``, those that end before it, so that
    a cut through an address does not make another one."""
    found = []
    for match in _URL.finditer(text):
        url = _trimmed(match.group())
        if end is not None and match.start() + len(url) > end:
            continue
        if len(url) <= MAX_ADDRESS_CHARS and normalized(url) is not None:
            found.append(url)
    return found


def _domains_in(text: str) -> list[str]:
    """The domains ``text`` writes without a scheme, as written, with the addresses it writes with one left out."""
    without = _URL.sub(" ", text)
    found = (_trimmed(match.group()) for match in _DOMAIN.finditer(without))
    return [domain for domain in found if len(domain) <= MAX_ADDRESS_CHARS]


def urls_written_by_user(text: str) -> list[str]:
    """The addresses a user wrote: with a scheme as written, and a domain without one as ``https``."""
    return urls_in(text) + [url for domain in _domains_in(text) if normalized(url := f"https://{domain}") is not None]


def _strings(value: Any) -> Iterable[str]:
    """Every string anywhere in ``value``, the keys of an object included; no recursion, however deep it is."""
    pending = [value]
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            yield value
        elif isinstance(value, Mapping):
            pending += [*value.keys(), *value.values()]
        elif isinstance(value, list | tuple):
            pending += value


def _read_punycode(match: re.Match[str]) -> str:
    try:
        return match.group().encode("ascii").decode("idna").casefold()
    except UnicodeError:
        return match.group()


def _canonical(text: str) -> str:
    """``text`` as the comparison reads it: percent-decoded until it changes no more ("+" as a space), in one Unicode
    form, letters folded, and punycode labels read."""
    for _ in range(_MAX_DECODINGS):
        decoded = unquote_plus(text)
        if decoded == text:
            break
        text = decoded
    folded = unicodedata.normalize("NFKC", text).casefold().replace("\u3002", ".")  # a dot, to a host name
    return _PUNYCODE.sub(_read_punycode, folded)


def _host(url: str) -> str:
    return _canonical((urlsplit(url).hostname or "").rstrip("."))


def _spelled(url: str) -> str:
    """``url`` as a tool gets it: the scheme and host in lower case, without the host's final dot or a fragment."""
    parts = urlsplit(url)
    userinfo, at, hostport = parts.netloc.rpartition("@")
    hostport = re.sub(r"\.(?=(:\d*)?$)", "", hostport.lower())
    return urlunsplit((parts.scheme.lower(), f"{userinfo}{at}{hostport}", parts.path, parts.query, ""))


class Addresses:
    """What one conversation has shown, which may be opened, and what the model wrote, which may teach nothing."""

    def __init__(self) -> None:
        self._exact: dict[str, str] = {}
        self._folded: dict[str, str] = {}
        self._seen: set[str] = set()
        self._hosts: set[str] = set()
        self._written = ""

    def learn_from_user(self, text: str) -> None:
        """The user's words win: what they write may be opened, whether or not the model wrote it before."""
        for url in urls_written_by_user(text):
            self._learn(url)

    def learn_from_result(self, urls: Iterable[str]) -> None:
        for url in urls:
            if normalized(url) is not None and not self._model_could_have_put_there(url):
                self._learn(url)

    def note_arguments(self, arguments: Mapping[str, Any]) -> None:
        """Remember what the model wrote into a call. Call it before the call's result is learned."""
        new = [_canonical(text) for text in _strings(arguments) if text.strip() not in self._seen]
        self._written = "\n".join((self._written, *new))

    def match(self, requested: str) -> str | None:
        """The spelling, as shown, of the address ``requested`` names; None when nobody showed it."""
        requested = requested.strip()
        candidates = [requested] if "://" in requested else [f"https://{requested}", f"http://{requested}"]
        forms = [form for form in map(normalized, candidates) if form is not None]
        for form in forms:
            if form in self._exact:
                return self._exact[form]
        return next((self._folded[form.casefold()] for form in forms if form.casefold() in self._folded), None)

    def _learn(self, url: str) -> None:
        form = normalized(url)
        if form is None:
            return
        spelled = _spelled(url)
        self._seen.update((url, spelled))
        self._hosts.add(_host(url))
        self._exact.setdefault(form, spelled)
        self._folded.setdefault(form.casefold(), spelled)

    def _model_could_have_put_there(self, url: str) -> bool:
        parts = urlsplit(url)
        parameters = [parameter for parameter in parts.query.split("&") if parameter]
        if "@" in parts.netloc or len(parameters) > _MAX_PARAMETERS:
            return True
        host = _host(url)
        if host not in self._hosts and host in self._written:
            return True
        # The first part of the path: a longer start of it is written only where this one is.
        first = next((part for part in _canonical(parts.path).split("/") if part), "")
        if first and f"/{first}" in self._written:
            return True
        for parameter in parameters:
            value = _canonical(parameter.partition("=")[2])
            if _canonical(parameter) in self._written or (len(value) >= _MIN_VALUE_CHARS and value in self._written):
                return True
        return False
