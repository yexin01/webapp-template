"""Which addresses a tool may open in a conversation (AST-05, T-29): the ones the user wrote, or that an earlier
result contained.

A model that a page has talked into it could put what it read into an address and so send it out. So the model only
chooses among addresses that somebody showed it, and it never chooses their spelling: what a tool gets is the spelling
of the source, so that the case of letters, the slash at the end or the fragment carry nothing. An address the model
put into the arguments of a call is remembered as composed: a result that repeats it, or one built around it, does not
make it one that was shown.

An address is ``http`` or ``https``. In what the user wrote, a domain with a path counts too ("example.com/pricing");
in what a tool returned only an address with its scheme does.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import unquote, urlsplit

# Longer than any address a browser accepts, so what is longer is not one.
MAX_ADDRESS_CHARS = 2048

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


def urls_in(text: str) -> list[str]:
    """The ``http(s)`` addresses ``text`` holds, as written, in order."""
    found = (_trimmed(match.group()) for match in _URL.finditer(text))
    return [url for url in found if len(url) <= MAX_ADDRESS_CHARS and normalized(url) is not None]


def _domains_in(text: str) -> list[str]:
    """The domains ``text`` writes without a scheme, as written, with the addresses it writes with one left out."""
    without = _URL.sub(" ", text)
    found = (_trimmed(match.group()) for match in _DOMAIN.finditer(without))
    return [domain for domain in found if len(domain) <= MAX_ADDRESS_CHARS]


def urls_written_by_user(text: str) -> list[str]:
    """The addresses a user wrote: with a scheme as written, and a domain without one as ``https``."""
    return urls_in(text) + [url for domain in _domains_in(text) if normalized(url := f"https://{domain}") is not None]


def _strings(value: Any) -> Iterable[str]:
    """Every string anywhere in ``value``, the keys of an object included."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item)


def _carries_data(address: str) -> bool:
    """Whether a normalized address has anything after its host that could hold what was read."""
    after = address.partition("://")[2]
    return "/" in after or "?" in after


class Addresses:
    """What one conversation has shown, which may be opened, and what the model composed, which may not."""

    def __init__(self) -> None:
        self._exact: dict[str, str] = {}
        self._folded: dict[str, str] = {}
        self._composed: set[str] = set()

    def learn_from_user(self, text: str) -> None:
        """The user's words win: what they write may be opened, whether or not the model wrote it before."""
        for url in urls_written_by_user(text):
            form = normalized(url)
            if form is not None:
                self._composed.discard(form.casefold())
                self._add(url, form)

    def learn_from_result(self, urls: Iterable[str]) -> None:
        for url in urls:
            form = normalized(url)
            if form is not None and not self._was_composed(form.casefold()):
                self._add(url, form)

    def note_arguments(self, arguments: Mapping[str, Any]) -> None:
        """Remember the addresses the model put into a call that nobody had shown it. Call it before the call's result
        is learned. A domain without a scheme counts, so that leaving the scheme out composes nothing either."""
        for text in _strings(arguments):
            written = urls_in(text)
            for domain in _domains_in(text):
                written += [f"https://{domain}", f"http://{domain}"]
            for url in written:
                form = normalized(url)
                if form is not None and form.casefold() not in self._folded:
                    self._composed.add(form.casefold())

    def match(self, requested: str) -> str | None:
        """The spelling, as shown, of the address ``requested`` names; None when nobody showed it."""
        requested = requested.strip()
        candidates = [requested] if "://" in requested else [f"https://{requested}", f"http://{requested}"]
        forms = [form for form in map(normalized, candidates) if form is not None]
        for form in forms:
            if form in self._exact:
                return self._exact[form]
        return next((self._folded[form.casefold()] for form in forms if form.casefold() in self._folded), None)

    def _add(self, url: str, form: str) -> None:
        self._exact.setdefault(form, url)
        self._folded.setdefault(form.casefold(), url)

    def _was_composed(self, folded: str) -> bool:
        """Whether ``folded`` is an address the model composed, or one built around it: with more after it, or with it
        in a query, encoded or not."""
        if folded in self._composed:
            return True
        decoded = unquote(folded).replace("/?", "?")  # as ``normalized`` writes a host or a path before a query
        return any(composed in decoded for composed in self._composed if _carries_data(composed))
