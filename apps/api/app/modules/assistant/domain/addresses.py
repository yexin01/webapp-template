"""Which addresses a tool may open in a conversation (AST-05, T-29): the ones the user wrote, or that an earlier
result of the conversation contained.

A model that a page has talked into it could put what it read into an address and so send it out. So the model only
chooses among addresses that somebody else showed it. What a tool returns never repeats its arguments, which is the
rule every tool keeps (``app.kernel.model_tools``) and the first line of defence. This is the second one: a result
teaches an address only when the model could not have put it there.

What the model wrote is the text of every argument of every call of the conversation, save the argument that names the
address a tool opens (the tool gets the shown spelling instead) and an argument that is letter for letter an address
already shown. Both sides are compared percent-decoded to the end, with "+" as a space, in one Unicode form, without the
characters that show nothing (``app.kernel.text``), letters folded, punycode read, and without tabs and line breaks. A
host can be spelled more than one way (``app.kernel.web_address``), so the one form of each address and host that the
model wrote is searched too, and a result's address is checked as the result spelled it and in its one form. It is not
learned when:

* it holds an empty path segment ("//") or parameter ("&&"), or more parameters than any honest address, or the
  result's addresses before it held more than ``MAX_SEARCHED_PARAMETERS`` of them;
* nobody showed its origin (scheme, host and port) and the model wrote its host;
* the model wrote all of it, the first part of its path after a slash ("/docs" of "/docs/intro"), one of its query
  parameters or the value of one;
* the model has written more than ``MAX_WRITTEN_CHARS`` characters or ``MAX_WRITTEN_WORDS`` different words, which
  is more than is read.

This refuses some honest addresses (a search for "site:example.com" does not teach example.com's pages unless the user
named the site); the user can paste an address then.

Addresses are compared, and given to a tool, in the one form of ``app.kernel.web_address`` without the fragment, so
that what was matched is exactly what is opened, and the model's own letters and spellings reach no server. What has no
such form is no address at all, whoever wrote it: one with a user name or a password, for one.

What remains: which of the addresses shown the model opens says a little to their owner (at most
``ASSISTANT_MAX_STEPS`` times a run); an address the user themselves writes is opened, even one an answer asked them to
write; and what this cannot catch is a page that encodes what it was sent into the addresses it shows.

An address is ``http`` or ``https``. In what the user wrote, a domain with a path counts too ("example.com/pricing");
in what a tool returned only an address with its scheme does.

Where an address ends in a text is not always said. A text may set it apart: a value of a result that is nothing but
the address, ``<…>``, the destination of a Markdown link. Nothing was put after it then, and it is read to its last
character. In running text it ends at a space, at what no address holds, and at a bracket that closes around it,
wherever that stands. There a sentence's "." may follow it, and a sentence may go on at once in a script that needs no
space: after "。" or a closing quotation mark, or with the next word. Then the text reads two ways. The shorter is
shown, the longer may be opened too, since an address can end in a "." or be written in its own letters, and nothing
else is made of it: no shorter one than the text allows ("caf" of "café" is none). A longer one is refused whenever
the shorter one is.

Of a conversation's past only the newest addresses are read (``MAX_REPLAYED_ADDRESSES``): one from long ago can be
opened once it is written again.

A result is text a stranger wrote, read on the thread of a person's turn. It is read to the last character the
assistant keeps and for as many addresses as it keeps (``found_in``), one string is looked up once, and past the length
of an address (``MAX_ADDRESS_LENGTH``) only a bracket or the next scheme is looked for.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping, Sequence
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app.kernel.text import visible
from app.kernel.web_address import MAX_ADDRESS_LENGTH, canonical_host, web_address

# Each learned address is looked for in all the model wrote, the addresses and hosts read out of it included; past this
# much, results teach nothing more.
MAX_WRITTEN_CHARS = 200_000
# And past this much of the model's different words and addresses (the runs between spaces and the characters that end
# an address, ``_RUN``), each of which is read for what it names: that is the costliest part. ``_cost`` says what one
# counts: one with letters beyond ASCII more, so that in a script other than Latin the limit is about 600 words.
MAX_WRITTEN_WORDS = 3_000
# A query value this long, found in the model's words, was put there by the model: shorter ones meet by chance.
_MIN_VALUE_CHARS = 4
# Each parameter is looked for in all the model wrote, so an address with more is refused rather than searched.
_MAX_PARAMETERS = 50
# And of all the addresses of one result, this many are searched for: the rest teach nothing.
MAX_SEARCHED_PARAMETERS = 500

# What a run of text holds when it is more than the name of a host.
_MORE_THAN_A_HOST = re.compile(r"[:/?#@\[\]]")
# Characters that end an address in prose, in Markdown or in JSON: a backslash is how JSON writes a line break.
_URL = re.compile(r"https?://[^\s<>\"`\\{}|^]+", re.IGNORECASE)
# What may be one address or host: a run without those characters.
_RUN = re.compile(r"[^\s<>\"`\\{}|^]+")
# A domain that nothing before it joins to a word, a path or an e-mail address: "example.com/pricing".
_DOMAIN = re.compile(
    r"(?<![\w@./:-])"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}(?![\w@-])"
    r"(?::\d{2,5})?"
    r"(?:[/?#][^\s<>\"`\\{}|^]*)?",
    re.IGNORECASE,
)
_PUNYCODE = re.compile(r"xn--[a-z0-9-]+")
# The longest label of a host name. The punycode codec takes time that grows with the square of what it reads.
_MAX_LABEL = 63
# NFKC orders a run of combining marks by insertion, in time that grows with the run's square. So a run longer than
# Unicode's stream-safe text format allows (UAX #15: 30) is cut before anything is normalized. The text is not
# normalized in pieces: a boundary could part a letter from its mark.
_MAX_MARKS = 30
_LONG_STRETCH = re.compile(r"[^\x00-\x7f]{31,}")  # only in such a stretch can a run of marks be longer
# What an address parser drops from inside an address; every kind of line end is a newline once ``visible`` has run.
_BREAKS = re.compile(r"[\t\n]")
_HEX = frozenset(b"0123456789abcdefABCDEF")
_TRAILING = ".,;:!?'*"
_NOT_TRAILING = re.compile(f"[^{re.escape(_TRAILING)}]")
_PAIRS = {")": "(", "]": "["}
_SCHEME = re.compile(r"https?://", re.IGNORECASE)
# An address that follows a sentence of another script at once, which ends the one before it.
_GLUED = re.compile(r"(?<=[^\x00-\x7f])https?://", re.IGNORECASE)
_AFTER_HOST = re.compile(r"[/?#]")
# What may end an address within a run: a bracket, or a character beyond ASCII.
_MAY_END = re.compile(r"[()\[\]]|[^\x00-\x7f]")
_BRACKET = re.compile(r"[()\[\]]")  # and of those, what can still end it once a sentence may go on before
# What ends a sentence or a part of one where no space follows it, and the dashes that stand between words. With the
# brackets and quotation marks of every script (Unicode's Ps, Pe, Pi and Pf) this is where a sentence may go on.
_SENTENCE_MARKS = frozenset("\u3001\u3002\uff0c\uff0e\uff01\uff1f\uff1a\uff1b\u2026\u2014\u2015")
_BRACKETS_AND_QUOTES = frozenset({"Ps", "Pe", "Pi", "Pf"})
# And the letters of scripts that put no space before what follows a word, a particle or the rest of a sentence:
# Thai and Lao, Myanmar, Khmer, kana, Han and Hangul.
_UNSPACED = re.compile(
    "[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff"
    "\uac00-\ud7af\uf900-\ufaff\uff66-\uff9f\U00020000-\U0003ffff]"
)


def _trimmed(url: str) -> str:
    """``url`` without the punctuation a sentence puts after it, and without a bracket that closes around it."""
    counts = {mark: url.count(mark) for pair in _PAIRS.items() for mark in pair}  # once, however long the run is
    end = len(url)
    while end:
        last = url[end - 1]
        opening = _PAIRS.get(last)
        if opening is not None and counts[opening] < counts[last]:
            counts[last] -= 1
        elif last not in _TRAILING:
            break
        end -= 1
    return url[:end]


def opened(url: str) -> str | None:
    """``url`` as a tool gets it: its one form without the fragment, or None when it is no ``http(s)`` address."""
    form = web_address(url)
    return None if form is None else form.partition("#")[0]


def normalized(url: str) -> str | None:
    """The form two spellings of one address share, or None when ``url`` is no address: what a tool would get, without
    a final slash of its path."""
    form = opened(url)
    return None if form is None else _without_final_slash(form)


def _without_final_slash(form: str) -> str:
    parts = urlsplit(form)
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), parts.query, ""))


def _goes_on(run: str, at: int, path: int, dot: int) -> bool:
    """Whether a sentence may go on at ``run[at]``, a character beyond ASCII within an address whose path begins at
    ``path`` and whose host has its last dot at ``dot``."""
    char, prior, following = run[at], run[at - 1], run[at + 1 : at + 2]
    if char in "\u3002\uff0e" and at < path and following.isascii() and following.isalnum():
        return False  # it parts two labels of a host name
    if char == "\u2019" and following.isalpha():
        return False  # an apostrophe
    if char in _SENTENCE_MARKS or unicodedata.category(char) in _BRACKETS_AND_QUOTES:
        return True
    if not _UNSPACED.match(char):
        return False  # a letter of a script that ends a word with a space: the word goes on
    if prior == "/":
        return at - 1 == path  # the root of a site; further down, a name in its own letters begins
    if not (prior.isascii() and (prior.isalnum() or prior in ")]")):
        return False
    # In a host only after a whole one, "abc\u65e5.jp" being one name; "]" ends one that is an IPv6 address.
    return at > path or prior == "]" or 0 <= dot < at


def _ends(run: str, start: int, host: int, stop: int) -> tuple[int, int]:
    """Of the address of ``run`` that begins at ``start``, its host at ``host``: where it ends at the latest, at
    ``stop`` or at a bracket that closes around it, and where a sentence may already go on, there or sooner. A reading
    longer than an address may be is none, so a sentence is looked for no further than such a length and the
    punctuation that may trail it."""
    after = _AFTER_HOST.search(run, host, stop)
    path = stop if after is None else after.start()
    dot = run.rfind(".", host, path)
    past = _NOT_TRAILING.search(run, min(stop, start + MAX_ADDRESS_LENGTH + 1), stop)
    longest = stop if past is None else past.start() + 1
    opened_brackets = {"(": 0, "[": 0}
    sooner, resume = None, longest
    for found in _MAY_END.finditer(run, host, longest):
        char, at = found.group(), found.start()
        if char in opened_brackets:
            opened_brackets[char] += 1
        elif opening := _PAIRS.get(char):
            if not opened_brackets[opening]:
                return at, at if sooner is None else sooner
            opened_brackets[opening] -= 1
        elif _goes_on(run, at, path, dot):
            sooner, resume = at, at + 1
            break
    for found in _BRACKET.finditer(run, resume, stop):  # nothing but a bracket can still change where it ends
        char = found.group()
        if char in opened_brackets:
            opened_brackets[char] += 1
        elif opened_brackets[_PAIRS[char]]:
            opened_brackets[_PAIRS[char]] -= 1
        else:
            stop = found.start()
            break
    return stop, stop if sooner is None else sooner


def _readings(run: str, start: int, host: int, stop: int) -> tuple[str, tuple[str, ...], int]:
    """The address of ``run`` that begins at ``start``, its host at ``host``, as running text reads, ``stop`` being
    where it cannot go beyond: as it is shown, the other readings its text allows, and where it ends."""
    end, sooner = _ends(run, start, host, stop)
    shown = _trimmed(run[start:sooner])
    others = dict.fromkeys((run[start:sooner], _trimmed(run[start:end]), run[start:end]))
    others.pop(shown, None)
    return shown, tuple(others), end


def _in_text(
    text: str, values: bool = False, end: int | None = None
) -> Iterator[tuple[int, str, tuple[str, ...], int]]:
    """Each address with a scheme in ``text``, in order: where it begins, how it is shown, the other readings its text
    allows, and where it ends. Each character is read once, however many addresses a run holds. With ``values``,
    ``text`` is a tool's result, where a string that is nothing but an address stands between its quotes. With ``end``,
    none that begins there or later."""
    for match in _URL.finditer(text):
        if end is not None and match.start() >= end:
            return
        run, at = match.group(), 0
        before, after = text[max(match.start() - 2, 0) : match.start()], text[match.end() : match.end() + 1]
        if values and after == '"' and before.endswith('"') and before != '\\"':
            yield match.start(), run, (), match.end()
            continue
        glued = _GLUED.finditer(run)  # asked only as far as the addresses that are read
        stop = 0  # where the next address begins that follows a sentence of another script at once
        while scheme := _SCHEME.search(run, at):
            start = scheme.start()
            if end is not None and match.start() + start >= end:
                return
            while stop <= scheme.end() and (following := next(glued, None)):
                stop = following.start()
            shown, others, at = _readings(run, start, scheme.end(), stop if stop > scheme.end() else len(run))
            opener = text[max(match.start() + start - 2, 0) : match.start() + start]
            if opener.endswith("<") and after == ">":
                shown, others, at = run[start:], (), len(run)
            elif opener == "](" and (run[at : at + 1] or after) == ")":
                shown, others = run[start:at], ()
            yield match.start() + start, shown, others, match.start() + at


def found_in(text: str, end: int | None = None, most: int | None = None) -> dict[str, tuple[str, ...]]:
    """The ``http(s)`` addresses ``text`` holds, in order: each as it is shown, with the other readings its text allows.

    With ``end``, those that end before it, so that a cut through an address does not make another one, and the text is
    read no further. With ``most``, no more addresses than that and no more other readings in all: reading stops at the
    first address beyond them."""
    found: dict[str, dict[str, None]] = {}
    others_kept = 0
    asked: dict[str, bool] = {}  # a text can hold one address thousands of times

    def is_address(url: str) -> bool:
        if (answer := asked.get(url)) is None:
            answer = asked[url] = normalized(url) is not None
        return answer

    for start, shown, others, _ in _in_text(text, values=True, end=end):
        readings = (url for url in (shown, *others) if (end is None or start + len(url) <= end) and is_address(url))
        if (first := next(readings, None)) is None:
            continue
        if first not in found and most is not None and len(found) >= most:
            break
        kept = found.setdefault(first, {})
        while (most is None or others_kept < most) and (other := next(readings, None)) is not None:
            others_kept += other not in kept
            kept[other] = None
    return {url: tuple(others) for url, others in found.items()}


def urls_in(text: str, end: int | None = None) -> list[str]:
    """The addresses of ``found_in`` as they are shown."""
    return list(found_in(text, end))


def written_by_user(text: str) -> Iterator[str]:
    """What of ``text`` reads as an address its user wrote, found as it is asked for: with a scheme as written, and a
    domain without one as ``https``. Not all of it need be an address."""
    rest: list[str] = []  # what stands between the addresses that have a scheme
    done = 0
    for start, shown, others, end in _in_text(text):
        yield shown
        yield from others
        rest += (text[done:start], " ")
        done = end
    rest.append(text[done:])
    for match in _DOMAIN.finditer("".join(rest)):
        shown, others, _ = _readings(match.group(), 0, 0, len(match.group()))
        yield from (f"https://{url}" for url in (shown, *others))


def urls_written_by_user(text: str) -> list[str]:
    """The addresses a user wrote."""
    return [url for url in written_by_user(text) if normalized(url) is not None]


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
    """The label in its own letters. Not through the ``idna`` codec, which refuses some that browsers take ("faß")."""
    label = match.group()
    if len(label) > _MAX_LABEL:
        return label
    try:
        return label[4:].encode("ascii").decode("punycode").casefold()
    except UnicodeError:
        return label


def _decoded(text: str) -> str:
    """``text`` percent-decoded until nothing is left to decode, however many layers, and "+" as a space. One pass:
    decoding an escape can only complete another that ends where it did."""
    if "%" not in text:  # nothing to decode, which is found without reading it byte by byte
        return text.encode("utf-8", "replace").decode("utf-8", "replace").replace("+", " ")
    out = bytearray()
    for byte in text.encode("utf-8", "replace"):
        out.append(byte)
        while len(out) >= 3 and out[-3] == ord("%") and out[-2] in _HEX and out[-1] in _HEX:
            value = int(out[-2:], 16)
            del out[-3:]
            out.append(value)
    return out.replace(b"+", b" ").decode("utf-8", "replace")


@lru_cache(maxsize=4096)
def _is_mark(char: str) -> bool:
    """Whether ``char`` adds to a run of marks once normalized: it is a combining mark, or its compatibility form begins
    with one, as that of U+FF9E does, or is nothing but them, as that of U+0F73 is."""
    return unicodedata.combining(unicodedata.normalize("NFKD", char)[0]) != 0


def _shorter_runs(stretch: re.Match[str]) -> str:
    kept: list[str] = []
    marks = 0
    for char in stretch.group():
        marks = marks + 1 if _is_mark(char) else 0
        if marks <= _MAX_MARKS:
            kept.append(char)
    return "".join(kept)


def _canonical(text: str) -> str:
    """``text`` as the comparison reads it."""
    # After NFKC, which makes the compatibility forms of some such characters into the characters themselves.
    shown = visible(unicodedata.normalize("NFKC", _LONG_STRETCH.sub(_shorter_runs, _decoded(text))))
    folded = shown.casefold().replace("\u3002", ".")  # a dot, to a host name
    return _PUNYCODE.sub(_read_punycode, _BREAKS.sub("", folded))


def _host(form: str) -> str:
    return _canonical(urlsplit(form).hostname or "")


def _cost(run: str) -> int:
    """What ``run`` counts towards ``MAX_WRITTEN_WORDS``, by what reading it for a name takes. A name with letters
    beyond ASCII, written so or in punycode, is encoded and checked label by label (IDNA), which takes longer the longer
    it is."""
    if run.isascii() and "xn--" not in run.lower():
        return 1
    return 4 + len(run) // 4


def _runs(text: str) -> Iterator[str]:
    """What of ``text`` may be an address or a host: each address, and each run of what ends none."""
    yield from (_trimmed(url) for url in dict.fromkeys(_URL.findall(text)))
    yield from (_trimmed(run.lstrip("('*")) for run in dict.fromkeys(_RUN.findall(text)))
    # And parted as a result's addresses are, so that both sides of the comparison read a text alike.
    for _, shown, others, _ in _in_text(text):
        yield shown
        yield from others


def _forms_of(run: str) -> Iterator[str]:
    """The one form of the address and of the host that ``run`` may be, as the comparison reads it."""
    if not _MORE_THAN_A_HOST.search(run):  # the name is read once: its address is the name after "https://"
        if (host := canonical_host(run)) is not None:
            yield _canonical(f"https://{host}/")
            yield _canonical(host)
        return
    bare = run[1:-1] if run.startswith("[") and run.endswith("]") else run  # an IPv6 address
    for form in (web_address(run), web_address(f"https://{run}"), canonical_host(bare)):
        if form is not None:
            yield _canonical(form)


def _parameters(address: str) -> list[str]:
    query = urlsplit(address).query
    return query.split("&") if query else []


def _joined(texts: list[str]) -> str:
    """``texts`` as one, which it stays until more is added: what is written call by call is not copied each time."""
    if len(texts) > 1:
        texts[:] = ["\n".join(texts)]
    return texts[0]


def _origin(form: str) -> tuple[str, str, int | None]:
    """Of an address in its one form, which leaves out the port its scheme implies."""
    parts = urlsplit(form)
    return parts.scheme, _host(form), parts.port


class Addresses:
    """What one conversation has shown, which may be opened, and what the model wrote, which may teach nothing."""

    def __init__(self) -> None:
        self._exact: dict[str, str] = {}
        self._folded: dict[str, str] = {}
        self._seen: set[str] = set()
        self._origins: set[tuple[str, str, int | None]] = set()
        # Joined when they are searched, not for each call.
        self._written = [""]  # the texts, as the comparison reads them
        self._forms = [""]  # the one form of each address and host they hold
        self._runs: set[str] = set()  # what was read for those forms, once
        self._words = 0  # what they count towards ``MAX_WRITTEN_WORDS``
        self._form_set: set[str] = set()
        self._written_chars = 0

    def learn_from_user(self, text: str) -> None:
        """The user's words win: what they write may be opened, whether or not the model wrote it before."""
        self.learn_written(written_by_user(text))

    def learn_written(self, urls: Iterable[str]) -> None:
        """Learn what of ``urls``, which the user wrote, is an address."""
        for url in dict.fromkeys(urls):  # one that was written again and again is read once
            self._learn(url)

    def learn_again(self, urls: Iterable[str]) -> None:
        """Learn what an earlier result taught. Each passed the search when it came, against what the model had written
        until then, and that search is not made again: it costs more than all the rest. What is word for word an address
        the model wrote is still left out."""
        for url in dict.fromkeys(urls):
            if _canonical(url) not in self._form_set:
                self._learn(url)

    def learn_from_result(self, urls: Iterable[str] | Mapping[str, Sequence[str]]) -> list[str]:
        """Learn what of ``urls`` the model could not have put there, and return it as a tool would get it. As a mapping
        (``found_in``), each address comes with the other readings of its text, which are refused when it is."""
        found = urls if isinstance(urls, Mapping) else dict.fromkeys(urls, ())
        searched = MAX_SEARCHED_PARAMETERS  # what is left for this result
        learned: dict[str, None] = {}
        for url, others in found.items():
            for reading in (url, *others):
                if (form := opened(reading)) is None:
                    continue
                searched -= len(_parameters(form))
                if searched >= 0 and not self._model_could_have_put_there(reading, form):
                    learned[form] = None
                elif reading == url:
                    break
        for form in learned:
            self._learn(form)
        return list(learned)

    def note_arguments(self, arguments: Mapping[str, Any]) -> None:
        """Remember what the model wrote into a call. Call it before the call's result is learned."""
        texts = [text for text in _strings(arguments) if text.strip() not in self._seen]
        self._written_chars += sum(map(len, texts))
        if self._written_chars > MAX_WRITTEN_CHARS:
            return  # too much to search, or to read for addresses: results teach nothing from here on
        runs = dict.fromkeys(run for text in texts for run in _runs(visible(text)) if run not in self._runs)
        self._words += sum(map(_cost, runs))
        if self._words > MAX_WRITTEN_WORDS:
            self._written_chars = MAX_WRITTEN_CHARS + 1  # as too much to search: results teach nothing from here on
            return
        self._runs.update(runs)
        forms = dict.fromkeys(form for run in runs for form in _forms_of(run))
        self._written_chars += sum(map(len, forms))
        if self._written_chars <= MAX_WRITTEN_CHARS:
            self._written.extend(map(_canonical, texts))
            self._forms.extend(forms)
            self._form_set.update(forms)

    def match(self, requested: str) -> str | None:
        """The spelling, as shown, of the address ``requested`` names; None when nobody showed it."""
        requested = visible(requested).strip()
        candidates = [requested] if "://" in requested else [f"https://{requested}", f"http://{requested}"]
        forms = [form for form in map(normalized, candidates) if form is not None]
        for form in forms:
            if form in self._exact:
                return self._exact[form]
        return next((self._folded[form.casefold()] for form in forms if form.casefold() in self._folded), None)

    def _learn(self, url: str) -> None:
        spelled = opened(url)
        if spelled is None:
            return
        form = _without_final_slash(spelled)
        self._seen.update((url, spelled))
        self._origins.add(_origin(spelled))
        self._exact.setdefault(form, spelled)
        self._folded.setdefault(form.casefold(), spelled)

    def _model_could_have_put_there(self, url: str, spelled: str) -> bool:
        """Of a result's address, ``url`` as the result spelled it and ``spelled`` as a tool would get it: what either
        holds of the model's words is enough."""
        parameters = _parameters(spelled)
        if "//" in urlsplit(spelled).path or "" in parameters or len(parameters) > _MAX_PARAMETERS:
            return True
        if self._written_chars > MAX_WRITTEN_CHARS:
            return True
        new_origin = _origin(spelled) not in self._origins
        # Also as a sentence would be read: a mark more after the model's words makes no other address of them.
        core = next((shown for _, shown, _, _ in _in_text(url)), url)
        spellings = (url, normalized(url) or spelled, core, normalized(core) or spelled)
        return any(self._holds_what_was_written(form, new_origin) for form in dict.fromkeys(spellings))

    def _holds_what_was_written(self, address: str, new_origin: bool) -> bool:
        written, forms = _joined(self._written), _joined(self._forms)
        whole = _canonical(address.partition("#")[0].rstrip("/"))
        # A host and a whole address are looked for in the one forms too. Not the parts of a path or a query: the one
        # form of a word is a host's ("https://pricing/"), which would read as a path "/pricing".
        if new_origin and (_host(address) in written or _host(address) in forms):
            return True
        if whole in written or whole in forms:
            return True
        # The first part of the path: a longer start of it is written only where this one is.
        first = next((part for part in _canonical(urlsplit(address).path).split("/") if part), "")
        if first and f"/{first}" in written:
            return True
        for parameter in _parameters(address):
            value = _canonical(parameter.partition("=")[2])
            if _canonical(parameter) in written or (len(value) >= _MIN_VALUE_CHARS and value in written):
                return True
        return False
