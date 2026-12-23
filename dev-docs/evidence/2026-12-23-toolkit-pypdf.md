# Evidence: pypdf 6 to 7, CVE-2026-150312 (2026-12-23)

Scope: the files pack's reader of PDF files (FILE-06, T-31), on branch `toolkit-pypdf`, made from `toolkit` at `d02b274`. `pip-audit` reported pypdf 6.21.4 ([GHSA-vxwm-8m4v-3m2w](https://github.com/py-pdf/pypdf/security/advisories/GHSA-vxwm-8m4v-3m2w), fixed in 7.2.0). The constraint is now `pypdf>=7.2,<8` and the lock holds 7.3.0, the newest release at least 15 days old when it was chosen (SEC-04). Every result here is `local`.

## The finding

A character map (`/ToUnicode`) of a font was split into its words before their number was checked, so a few kilobytes of a PDF could take hundreds of megabytes. Reading a page's text loads that map, so any uploaded PDF reached the code. The reading is done in the child process, whose memory is bounded on Linux only.

pypdf 7.3.0 still cuts the whole map at every `<` before it counts anything; 7.3.1 (released 2026-12-08 10:34 UTC, a day short of 15 when the lock was made) counts first. No advisory named that when the lock was made. On Linux the child's limit stops it; elsewhere only the time limit does.

## Memory of the reading process

Python 3.12 in a Linux arm64 container without network, the child module with `MEMORY_BYTES` (320 MiB) and, for the crafted files, with 4 GiB. `VmPeak` of the child:

| File | 6.21.4 | 7.3.0 |
|---|---|---|
| 24 KB: a map of 6,000,000 `<00>`, 320 MiB | `too_large`, 294 MiB | `too_large`, 294 MiB |
| the same, 4 GiB | `too_large`, 895 MiB | `too_large`, 898 MiB |
| 18 KB: one line of 6,000,000 words, 4 GiB | `too_large`, 509 MiB | `too_large`, 109 MiB |
| 2,000 pages of 40 lines, 320 MiB | ready, 68 MiB | ready, 68 MiB |
| 200 pages of 300 lines, 320 MiB | ready, 54 MiB | ready, 53 MiB |

## What reads differently with 7.3.0

Compared on the same inputs with both versions.

| Input | 6.21.4 | 7.3.0 |
|---|---|---|
| A page whose content is damaged and has no operator that could show text | `damaged` | not read: `no_text` when no page has text |
| RC4 encryption with a key length `cryptography` does not take, such as 104 bits | `damaged` | opened by pypdf's own RC4 |
| A PDF over 75 MB with a broken cross-reference table (needs `FILES_MAX_BYTES` above the default) | read; `damaged` when a subsection line is broken | `damaged`; `too_large` when a subsection line is broken |
| Memory that runs out in an array in a page's dictionary | `failed` | `ready` without that page (found in review: 8 MB, three pages, 320 MiB) |
| Memory that runs out in a dictionary inside another one | `ready` without that page | `ready` without that page |

## Memory that pypdf catches (found in review, fixed)

pypdf turns a `MemoryError` inside an object into its own `PdfReadError`, and the dictionary around it goes on with what it had read, so `read_pdf` never heard of it. The reading child now notes every `MemoryError` raised while it reads, caught or not (`sys.monitoring`), and answers `too_large`.

The watch is code, which needs memory to run. With 6.21.4 it did not run at the very end of it: the child ended with an uncaught `MemoryError` on the 8 MB file instead of answering. So on Linux the child also answers `too_large` when its address space came within 4 MiB of the limit (`VmPeak`), or when it cannot read that figure for any reason but there being no such file.

| The inputs of the memory tests, 7.3.0 | 320 MiB | 4 GiB |
|---|---|---|
| 8 MB: 4,000,000 empty arrays in the second page's dictionary | `too_large`, 319 MiB | ready, 3 pages, 390 MiB |
| 24 KB: the map of 6,000,000 `<00>` without its `bfchar` markers | `too_large`, 319 MiB | ready, 868 MiB |

With the watch (before the peak was looked at, which only adds `too_large`), six files were read under each limit from 64 to 348 MiB in steps of 4: empty arrays, empty dictionaries, arrays in a dictionary's dictionary, strings, names and numbers, all in the second page's dictionary. None of the 432 runs gave `ready` with a page missing. Two runs of the strings file and two of the names file ended with an error and no answer; at 64 and 68 MiB the strings file does not fit in the child before anything reads it, as before the change.

The spacing of words in extracted text also follows the font's space width in 7; no comparison on real documents was made.

## Runs

| What | Result |
|---|---|
| `test_files_extraction.py` against 6.21.4 | Fail: the two of the character map (128 and 111 MB traced), the 75 MB test and the strings that nothing shows (`damaged`) |
| `pytest --require-db` on the files tests and `test_packs_together.py`, after the review's fix | 514 passed, 3 skipped (the Linux memory tests) |
| `test_files_extractor.py` in the Linux container, after the review's fix | 21 passed, the memory limit's included |
| The same with the child as before the fix | 4 fail, each `ready` with a page missing |
| The same with the child's address-space limit removed | 4 fail: the two files that take real memory (`ready`), the reading that came to its limit, and the test that the child limits itself |
| The same without the look at the peak | 1 fails, the reading that came to its limit |
| The two reader test files after the second review (the peak is read as bytes) | 177 passed, 3 skipped; in the Linux container 179 passed and 1 failed there only for want of `cryptography`'s Linux build (AES). 2 of the 3 new tests fail against the child before it |
| `ruff check`, `ruff format --check`, `uv run --locked mypy`, after the review's fix | All pass |
| `pnpm test:api`, before the review's fix | 9,733 passed, 10 skipped (9 of the Stripe sandbox suite, the Linux memory test); 651 (operation, status) pairs answered |
| `sh scripts/pip-audit-locked.sh` | No known vulnerabilities found |
| `pnpm security:licenses`, `pnpm check:packs`, `pnpm check:links`, `pnpm api:lint`, `uv run --locked mypy` | All pass |
| `node --test` on the pack, footprint, `show-pack` and lock tests | 165 passed |
| `pnpm test:compose --selection no-files`, before the review's fix | PASS: its API tests 8,684 passed, 12 skipped, its web tests 2,616 passed; the composed app's `pyproject.toml`, `uv.lock` and environment hold no pypdf. Its end-to-end gate was skipped (not asked for) |

## Not run

- `pnpm verify`, the web tests and the browser tests (`pnpm test:e2e`).
- The child's memory limit on Vercel. **NOT VERIFIED.**
- A comparison of extracted text on real documents between the two versions.
