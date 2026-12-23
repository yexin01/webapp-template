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
| A PDF over 75 MB with a broken cross-reference table (needs `FILES_MAX_BYTES` above the default) | read | `damaged` |
| Memory that runs out inside an array of a page's content | `too_large` | `damaged`, until `read_pdf` was changed to say `too_large` (inside a dictionary both versions said `damaged`) |

The spacing of words in extracted text also follows the font's space width in 7; no comparison on real documents was made.

## Runs

| What | Result |
|---|---|
| The new tests against 6.21.4 | The two of the character map fail (128 and 111 MB traced), as do the dictionary case of the memory test and the 75 MB test |
| `pytest --require-db` on the files tests and `test_packs_together.py` | 513 passed, 1 skipped (the Linux memory test) |
| `test_files_extractor.py` in the Linux container | 16 passed, the memory limit's included |
| `pnpm test:api` | 9,733 passed, 10 skipped (9 of the Stripe sandbox suite, the Linux memory test); 651 (operation, status) pairs answered |
| `sh scripts/pip-audit-locked.sh` | No known vulnerabilities found |
| `pnpm security:licenses`, `pnpm check:packs`, `pnpm check:links`, `pnpm api:lint`, `uv run --locked mypy` | All pass |
| `node --test` on the pack, footprint, `show-pack` and lock tests | 165 passed |
| `pnpm test:compose --selection no-files` | PASS: its API tests 8,684 passed, 12 skipped, its web tests 2,616 passed; the composed app's `pyproject.toml`, `uv.lock` and environment hold no pypdf. Its end-to-end gate was skipped (not asked for) |

## Not run

- `pnpm verify`, the web tests and the browser tests (`pnpm test:e2e`).
- The child's memory limit on Vercel. **NOT VERIFIED.**
- A comparison of extracted text on real documents between the two versions.
