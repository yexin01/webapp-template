"""Texts that a spreadsheet may run, for the tests of what the application writes into CSV files."""

from __future__ import annotations

import random

# What a spreadsheet may take for the start of a formula (OWASP, "CSV Injection"), full-width forms included.
FORMULA_STARTS = ("=", "+", "-", "@", "\uff1d", "\uff0b", "\uff0d", "\uff20")
# Every trigger, what hides or trims, the apostrophe, quotes, the separators and the line breaks: every pair and every
# position of them appears many times in a few thousand random values.
ALPHABET = (
    "=",
    "+",
    "-",
    "@",
    "\uff1d",
    "\uff0b",
    "\uff0d",
    "\uff20",
    "\t",
    "\r",
    "\n",
    "'",
    '"',
    ";",
    ",",
    " ",
    "a",
    "1",
    "\u200b",
    "\ufeff",
    "\u00a0",
    "\u3000",
    "\u200e",
    "\u3164",
)
HIDDEN = ("\u200b", "\ufeff", "\u200e", "\u3164")


def random_values(seed: int, count: int, alphabet: tuple[str, ...] = ALPHABET) -> list[str]:
    chosen = random.Random(seed)
    return ["".join(chosen.choice(alphabet) for _ in range(chosen.randrange(0, 12))) for _ in range(count)]
