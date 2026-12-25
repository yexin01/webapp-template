"""Redaction of secrets and personal data from logs and telemetry (OBS-02, OBS-04).

Used by the log formatter and by the scrubbers of a telemetry adapter. Redaction is
a safety net: code should avoid passing sensitive values to telemetry at all.
Every pattern runs in linear time, and each string is cut to
``MAX_TEXT_LENGTH`` characters first, so the work per string stays bounded
whatever a caller passes (OBS-06).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

REDACTED = "[REDACTED]"
TRUNCATED = "[truncated]"
MAX_TEXT_LENGTH = 4096

SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-goog-api-key",  # pack:llm
        "x-subscription-token",  # pack:websearch
        "proxy-authorization",
        "stripe-signature",  # pack:stripe
        "svix-signature",
        "webhook-signature",
        "password",
        "secret",
        "token",
        "access_token",
        "refresh_token",
        "api_key",
        "apikey",
        "client_secret",
        "session_id",
        "email",
        "phone",
        "prompt",
        "messages",
        "body",
        "data",
    }
)


# Letters and digits of any script, and the combining accents of a decomposed letter (\w has none).
_ACCENTS = "\u0300-\u036f"
_EMAIL_LOCAL = rf"[\w.%+\-{_ACCENTS}]"
# Domain labels: letters and digits, no underscore. The top-level domain: letters.
_EMAIL_DOMAIN = rf"@(?:[^\W_]|[.\-{_ACCENTS}])+\.[^\W\d_]{{2,}}"
# What of a local part cannot continue a top-level domain.
_EMAIL_GLUE = rf"[\d_.%+\-{_ACCENTS}]"
# An email address, tried only from the start of a local-part run, with any glued on: "a@b.cc+d@e.ff".
_EMAIL = re.compile(
    rf"(?<!{_EMAIL_LOCAL}){_EMAIL_LOCAL}+{_EMAIL_DOMAIN}(?:{_EMAIL_GLUE}{_EMAIL_LOCAL}*{_EMAIL_DOMAIN})*"
)
# Query and fragment parameters holding credentials, one-time tokens, or session IDs: common token names, the
# signatures of signed storage addresses (each a capability to read or write an object until it expires), and every
# one apps/web/src/lib/redact.ts lists (Clerk's tickets and handshakes, redirect targets that can embed them).
_SENSITIVE_QUERY = re.compile(
    r"(?i)([?&#](?:token|access_token|refresh_token|id_token|code|session_id|key|api_key|apikey|secret|client_secret"
    r"|signature|sig|x-(?:amz|goog)-(?:signature|credential|security-token)|ticket|password"
    r"|x-vercel-protection-bypass|redirect_url|__clerk[a-z_]*)=)[^&\s\"']+"
)


def _dsn_password(match: re.Match[str]) -> str:
    """A DSN and the rest of its word, with the password hidden up to the word's last "@" (a password can hold one).

    That "@" can belong to something written after the DSN, such as an
    address after a DSN without a password. So nothing after it is kept when
    the password holds another "@", and an address or a query value running
    across it goes whole, as the patterns that run after this one take it.
    """
    word = match[2]
    password, at, rest = word.rpartition("@")
    if not (at and password):
        return match[0]
    if "@" in password:
        return f"{match[1]}{REDACTED}"
    at_index = len(password)
    across = [m.end() for p in (_EMAIL, _SENSITIVE_QUERY) for m in p.finditer(word) if m.start() < at_index < m.end()]
    return match[1] + REDACTED + (word[max(across) :] if across else f"@{rest}")


# The shapes of keys, each replaced whole. apps/web/src/lib/redact.ts lists the same ones (``KEY_SHAPES``), and its
# test reads this list. A shape begins at a word boundary of ASCII (they are compiled with ``re.ASCII``), as
# JavaScript's does: a key begins where no ASCII letter, digit or underscore stands before it. With Python's own
# boundary, a key written straight after a letter of another script ("密钥sk_live_…", as a sentence without spaces
# has it) was part of that word, and stayed.
_KEY_SHAPES = (
    r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{6,}",  # Clerk's keys and keys of their shape
    r"\bwhsec_[A-Za-z0-9+/=]{6,}",  # webhook secrets
    r"\bsk-[A-Za-z0-9_-]{10,}",  # the sk- key shape several providers use
    # The other keys the secret scanner knows (.gitleaks.toml), and those of the template's providers.
    r"\bsb_secret_[A-Za-z0-9_-]{20,}|\bsbp_[0-9a-fA-F]{40}",  # Supabase
    r"\bre_(?:[A-Za-z0-9]{6,12}_[A-Za-z0-9]{20,}|[A-Za-z0-9]{30,})",  # pack:resend
    r"\bph[xs]_[A-Za-z0-9]{30,}",  # pack:posthog
    r"\bAIza[A-Za-z0-9_-]{35}",  # pack:llm
    r"\btvly-[A-Za-z0-9_-]{16,}",  # pack:websearch
    r"\bfc-[A-Za-z0-9]{24,}",  # pack:scrape
    r"\b[a-z][a-z0-9-]{1,40}_apikey_[0-9A-Za-z]{16,}",  # pack:api-keys
)

# Each pattern runs in linear time: no long run of characters is rescanned from every position in it.
_PATTERNS: tuple[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]], ...] = (
    *((re.compile(shape, re.ASCII), REDACTED) for shape in _KEY_SHAPES),
    # A JWT ([\w-] is [A-Za-z0-9_-]): tried once per run of token characters, from its first "eyJ".
    (
        re.compile(
            r"(?<![\w-])(?=[\w-]+\.[\w-]{5,}\.[\w-]{5,})([\w-]*?)\beyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}", re.ASCII
        ),
        rf"\g<1>{REDACTED}",
    ),
    # The same boundary, written out: the blank after the word may be one of any script.
    (re.compile(r"(?i)(?<![A-Za-z0-9_])bearer\s+[A-Za-z0-9._~+/=-]{8,}"), REDACTED),
    # A DSN password goes before email addresses, which would take its tail and leave its start ("Abc$" of
    # "Abc$123xyz@db.example.com"). Each match takes the rest of its word, so none is rescanned.
    (re.compile(r"(?i)(postgres(?:ql)?://[^:/\s]+:)(\S+)"), _dsn_password),
    (_EMAIL, REDACTED),
    (_SENSITIVE_QUERY, rf"\g<1>{REDACTED}"),
)


_DSN_SCHEME = re.compile(r"(?i)postgres(?:ql)?://")


def _without_a_cut_secret(head: str) -> str:
    """``head``, the start of a longer text, without a secret the cut may have split.

    A token cut in half could escape its pattern. A DSN's password can hold any
    character but whitespace, and once the "@" after it is cut off no pattern
    finds it, so the last word goes whole when it holds a DSN.
    """
    last_word = head.rsplit(maxsplit=1)[-1] if head and not head[-1].isspace() else ""
    if _DSN_SCHEME.search(last_word):
        return head[: len(head) - len(last_word)]
    end = len(head)
    while end and _is_token_character(head[end - 1]):
        end -= 1
    return head[:end]


def _is_token_character(character: str) -> bool:
    """A character of the words secrets and addresses are made of, in any script."""
    return character.isalnum() or character in "_.%+/=~@-" or "\u0300" <= character <= "\u036f"


def redact_text(value: str, *, max_length: int = MAX_TEXT_LENGTH) -> str:
    """Redacts secret- and email-shaped text. Text past ``max_length`` characters is dropped and marked."""
    if len(value) > max_length:
        value = _without_a_cut_secret(value[:max_length]) + TRUNCATED
    for pattern, replacement in _PATTERNS:
        value = pattern.sub(replacement, value)
    return value


def redact(value: Any, *, depth: int = 0, text: Callable[[str], str] = redact_text) -> Any:
    """Recursively redact sensitive keys and secret-looking strings, each string with ``text``."""
    if depth > 8:
        return REDACTED
    if isinstance(value, str):
        return text(value)
    if isinstance(value, Mapping):
        return {
            k: (
                REDACTED
                if isinstance(k, str) and k.lower() in SENSITIVE_KEYS
                else redact(v, depth=depth + 1, text=text)
            )
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact(v, depth=depth + 1, text=text) for v in value]
    return value


_WORD = re.compile(r"\S+")
# What may stand before a path or URL in a sentence: "(/p?x)", "'https://h/p?x'", "url=https://h/p?x".
_OPENERS = "\"'`([{<="
# A path: a "/" that starts a word or follows an opener, as in 'path=/p?x' and '"url":"/p?x"'.
_PATH_START = re.compile(rf"(?<![^{re.escape(_OPENERS)}])/")
# What may stand after it: the marks that close an opener, and the sentence's punctuation.
_CLOSES = {")": "(", "]": "[", "}": "{", ">": "<", '"': '"', "'": "'", "`": "`"}
_PUNCTUATION = ",.;:"
_CLOSERS = "".join(_CLOSES) + _PUNCTUATION


def strip_query(url: str) -> str:
    """``url`` without its query string and fragment."""
    return url.partition("?")[0].partition("#")[0]


def _closing(query: str) -> str:
    """The marks at the end of a query or fragment that are not its own: the sentence's punctuation, and a bracket or
    quote that closes nothing the query opened, as the ")" of "(see /p?q=1)" does and the "]" of "?key=[REDACTED]" does
    not."""
    spare = {
        mark: query.count(mark) % 2 if opener == mark else query.count(mark) - query.count(opener)
        for mark, opener in _CLOSES.items()
    }
    kept = []
    for mark in reversed(query[len(query.rstrip(_CLOSERS)) :]):
        if mark in _PUNCTUATION:
            kept.append(mark)
        elif spare[mark] > 0:
            spare[mark] -= 1
            kept.append(mark)
    return "".join(reversed(kept))


def _word_without_query(match: re.Match[str]) -> str:
    """A word cut before its query or fragment when it holds a path or a URL; what closes it stays. The query is what
    follows where the path or the URL starts, so a "?" before that ("see?https://...") is not taken for it."""
    word = match[0]
    path = _PATH_START.search(word)
    start = min((at for at in (path.start() if path else -1, word.find("://")) if at >= 0), default=-1)
    if start < 0:
        return word
    cut = min((at for at in (word.find("?", start), word.find("#", start)) if at >= 0), default=-1)
    if cut < 0:
        return word
    return word[:cut] + _closing(word[cut:])


def strip_url_queries(text: str) -> str:
    """``text`` with each path or URL in it cut to its origin and path: one that starts a word, or one written after a
    quote, a bracket or a name. An exception's message names its URL in quotes."""
    return _WORD.sub(_word_without_query, text)
