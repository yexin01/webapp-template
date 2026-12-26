# Import and export of rows

The rows of a list go out to a CSV file and come in from one: **Export CSV** and **Import CSV** on the list, for every module that says what its columns are. The pack is `import-export` (aliases `csv`, `import`, `export`). It has no provider, no key, no mode, no table and no migration: a module says what its file holds, and the pack reads the rows with the module's list and makes them with the module's create.

Take this to move the rows of a list as a CSV file. It stores no file.
To keep uploaded files and read their text, take [Files](files.md). <!-- pack:files -->

Requirements: CSV-01 to CSV-07 ([specification §10.17](../../dev-docs/engineering-implementation-plan.md)).

## What it does

- A person who may list rows of a kind downloads them as a CSV file that a spreadsheet opens: up to 10,000 rows a file, and the next file when there are more.
- A person who may create rows of a kind chooses a CSV file. A check says how many rows it holds and what is wrong in it, row by row and column by column, and writes nothing. One press then imports **every row, or none**.
- A file holds rows of where the person is: their personal workspace, or one organization. Never both, never another's.
- A text that a spreadsheet would run as a formula is written so that it shows as text, and reads back as it was.
- The projects panel has the two buttons, a module made with `pnpm new:module` has them from its first commit, and the page `/import-export` lists every kind with its columns and an empty file to start from.

Nothing in a file is ever evaluated. The file itself is not stored and not logged; the rows it makes are kept like any row of their module.

## Use it

### Settings

| Setting | Default | What it does |
|---|---|---|
| `IMPORT_EXPORT_MAX_IMPORT_ROWS` | `1000` (1 to 10,000) | The most rows of one import |
| `IMPORT_EXPORT_MAX_EXPORT_ROWS` | `10000` (1 to 100,000) | The most rows of one export file. A file is also at most 4,000,000 bytes, whatever this says |
| `IMPORT_EXPORT_IMPORTS_PER_USER_PER_HOUR` | `10` (1 to 10,000) | Imports of one user in an hour |
| `IMPORT_EXPORT_CHECKS_PER_USER_PER_MINUTE` | `20` (1 to 600) | Checks of one user in a minute |
| `IMPORT_EXPORT_EXPORTS_PER_USER_PER_MINUTE` | `6` (1 to 600) | Export files of one user in a minute |
| `IMPORT_EXPORT_MAX_CONCURRENT_RUNS` | `2` (1 to 16) | Files read or written at once by one API instance, each held in memory |

Past a limit, the answer is `429` with `Retry-After`. The limit on a request's body, `MAX_REQUEST_BODY_BYTES` (1,000,000 unless set), bounds the file of an import too. The write limit of every route counts an import as one write, which is why the pack has limits of its own.

### Over HTTP

Each route takes the caller's Clerk session token as the bearer. An export needs `rows:export` and what the module's list asks; an import and its check need `rows:import` and what the module's create asks. Both permissions are held by everyone signed in, personally and in every role of an organization. The OpenAPI document (`packages/contracts/openapi.json`) has the schemas.

| Route | What it does |
|---|---|
| `GET /api/v1/row-formats` and `GET /api/v1/orgs/{org_id}/row-formats` | The kinds the caller may export or import there, their columns, what the caller may do with each (`can`), and the most rows of an import and of a file |
| `GET /api/v1/exports/{kind}` and its organization twin | One CSV file of the rows, as a download. `?cursor=` starts it after the file before |
| `POST /api/v1/imports/{kind}/check` and its organization twin | What the file holds and what is wrong in it. Writes nothing |
| `POST /api/v1/imports/{kind}` and its organization twin | Imports the file: every row or none. Takes an `Idempotency-Key` |

```http
GET /api/v1/exports/projects

200
Content-Type: text/csv; charset=utf-8
Content-Disposition: attachment; filename="projects-2026-12-25.csv"
Link: </api/v1/exports/projects?cursor=MjAyNi0x…>; rel="next"

name,id,created_at
"'=HYPERLINK(""https://example.com"";""open"")","0b9f6c1e-4a57-4d2b-9a55-3f1c2e7d8a10",2026-12-01T09:30:00+00:00
"Apollo","5d1a9b7c-2f38-4c61-8e0a-91b6d2c4f7a3",2026-11-30T08:00:05.120000+00:00
```

`Link` is there only when the list holds more rows than this file. The file begins with a byte order mark, and its lines end with CRLF.

```http
POST /api/v1/imports/projects/check
{"text": "name,owner\r\nApollo,ops\r\n,ops\r\n\r\nVega,ops\r\n"}

200
{"rows": 3, "delimiter": ",", "columns_ignored": ["owner"], "error_count": 1,
 "errors": [{"row": 3, "column": "name", "message": "A value is required."}]}
```

A row is numbered as a spreadsheet numbers it: the header is row 1, an empty row counts, and a cell with line breaks is one row. `errors` holds the first 100; `error_count` counts them all.

```http
POST /api/v1/imports/projects
Idempotency-Key: <a new UUID for each file you mean to import once>
{"text": "name\r\nApollo\r\nVega\r\n"}

201
{"kind": "projects", "created": 2}
```

**Refusals.**

- `400` `INVALID_REQUEST`: a file with errors ("The file has 1 error: check it to see them."), a cursor that is none, or a body that cannot be read.
- `401`, and `403` `FORBIDDEN` for a session that someone else started (impersonation) or a role without a permission it needs.
- `404`: a kind that no module declares, a kind that is only exported (for a check or an import), or an organization the caller is not in.
- `409`: the same `Idempotency-Key` while the first request is still running.
- `413`: a body past `MAX_REQUEST_BODY_BYTES`.
- `422`: a body outside its schema, or a key used before for another file.
- `429` with `Retry-After`: past the caller's limit, or no free place for one more file (then `Retry-After: 1`).
- A row that the module refuses **while writing**, say a name that must be unique, answers with the module's own status and code, and its sentence after the row's number (`Row 700: …`). Nothing was written.

### From a module of your own

A module says what its file holds with one `RowFormat` in its `Contribution`: a kind, a label, the columns, the use case that pages through its rows, and, where a file can be imported, the check of one row and the create. The contract is `app/kernel/row_formats.py`.

**A module made with `pnpm new:module <name>` has all of it** ([Adding a feature](../architecture.md#adding-a-feature)): the service's `file_rows` and `row_format`, the line in `module.py`, the two buttons on its panel, and tests in the module's test file and the panel's. Keep the columns in step with the fields you add.

**For a module written by hand**, add to its service (here a module `tasks`, whose rows have a title, a due date and a tick; `TASK_READ`, `TASK_CREATE` and `clean_title` are its own, in its `domain.py`):

```python row-format
from app.kernel.pagination import PageCursor
from app.kernel.row_formats import Column, Row, RowFormat
from app.kernel.tenancy import TenantContext


class TasksService:
    # Beside the service's ``list`` and ``create``:

    def file_rows(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> tuple[Row, ...]:
        """A page of ``list``, as the rows of a file."""
        return tuple(
            Row(
                {"title": t.title, "due": t.due, "done": t.done, "id": str(t.id), "created_at": t.created_at},
                PageCursor(t.created_at, t.id),
            )
            for t in self.list(ctx, limit, after)
        )

    def row_format(self) -> RowFormat:
        return RowFormat(
            kind="tasks",
            label="Tasks",
            columns=(
                Column("title", "string", required=True),
                Column("due", "date"),
                Column("done", "boolean"),
                Column("id", "string", exported_only=True),
                Column("created_at", "datetime", exported_only=True),
            ),
            read_permission=TASK_READ,
            page=self.file_rows,
            create_permission=TASK_CREATE,
            check=lambda values: clean_title(values["title"]),
            # One value for each column an import reads, None for an empty cell.
            create=lambda ctx, values: self.create(ctx, values["title"], values["due"], bool(values["done"])),
        )
```

and one line to the `Contribution` in `module.py`:

```python
        row_formats=[service.row_format()],
```

That is the whole of it: the routes, the file, the check, the limits and the pages are the pack's. Three rules make it safe; `tests/row_format_rules.py` asks the first two of every format, and the third is yours to keep:

- **`page` is the module's list use case**, with its authorization and its tenant predicates, and `create` its create use case. The pack holds no SQL. So a file holds only what the caller may list, and a row from a file is the row a request would have made, with the same events, audit entries and limits of the create.
- **`create` writes through the caller's transaction only** (the module's `as_tenant`), so that an import that fails at a later row undoes it. A second connection, or `release()`, is not undone: `release()` is refused while rows are imported.
- **`check` is the pure part of the create's validation** (it raises a `DomainError` and changes nothing), so that the check finds the rows the create would refuse for their values. What only the database can tell (a name that must be unique) is found while writing, and refuses the whole import.

A format without `create`, `check` and `create_permission` is exported only. The test of a module of yours, as the generator writes it:

```python
ROWS = row_format_rules.Rows(
    kind="tasks",
    column="title",
    listed="GET /api/v1/tasks",
    created="POST /api/v1/tasks",
    event="tasks.created",
    add=add_row,  # creates a task with this title over the module's own route
)


def test_an_export_holds_only_what_the_caller_may_list(harness: Harness) -> None:
    row_format_rules.assert_an_export_holds_only_what_the_caller_may_list(harness, ROWS)
```

and one test for each of the other four: `assert_the_format_asks_what_the_routes_ask`, `assert_an_import_makes_each_row_with_the_create`, `assert_an_import_that_fails_writes_nothing` and `assert_an_export_can_be_imported_again`. `apps/api/tests/integration/test_import_export_projects.py` is the model.

The types of a column, as a file writes them and as an import reads them:

| Type | `page` gives, `check` and `create` take | Written as | Read from |
|---|---|---|---|
| `string` | `str` | Text in quotes; an empty text as `""` | The text as it is, without characters that hide or reorder it |
| `integer` | `int` | `42` | A whole number without separators, as `42` or `-5` |
| `number` | `page`: `int`, `float` or `Decimal`; the others: `Decimal` | `3.5`, never in scientific notation | A number with a point, without separators: `1,000` and `1e3` are errors |
| `boolean` | `bool` | `true`, `false` | `true`, `false`, `yes`, `no`, `1`, `0`, in any letter case |
| `date` | `date` | `2026-12-31` | `2026-12-31`; a day that does not exist is an error |
| `datetime` | `datetime` with a time zone (in UTC from a file) | `2026-12-31T13:45:00+00:00`, in UTC | An ISO 8601 time with its offset (`Z` or `+01:00`) |

`check` and `create` get None where a cell is empty; a required column always has a value. A number comes as large as the file wrote it (a whole number within 64 bits, a `Decimal` of up to 10,000 characters): `check` refuses what your table cannot hold, or the database's refusal is a `500`. No value is an empty cell, and reads back as no value. So does an empty text, written as `""`: it comes back as no value, which a required column refuses. The startup refuses a declaration that breaks a rule: a kind that is not a lower-case word of at most 40 characters or that is declared twice, a label that is not one line of 1 to 40 characters, more than 50 columns or a name twice, a name that is not a lower-case word, an exported-only column that is required, an importable format without a column an import reads, and `create`, `check` and `create_permission` not given together.

### In the UI

On a list, one line:

```tsx
<ImportExportButtons orgId={orgId} kind="tasks" onImported={list.restart} retryFocus={headingRef} />
```

`retryFocus` is an element of the list that stays, its heading as a rule (with `tabIndex={-1}`): where the buttons could not be read, the keyboard goes there when **Try again** is pressed.

It shows what `row-formats` says the caller may do: **Export CSV** saves the file (and offers **Download the next file** while there are more rows), **Import CSV** opens a dialog. In the dialog a person chooses a file, reads what the check says (the rows that are ready, or the problems in a table by row and column), and presses **Import N rows**. The page `/import-export`, in the Tools menu, lists every kind with its columns, what each holds, and **Download an empty file**: the header row of the columns an import reads.

| Part | Where (under `apps/web/src/`) | What it is |
|---|---|---|
| `ImportExportButtons` | `features/import-export` | The two buttons of one list, and the dialog |
| `ImportExportPanel` | `features/import-export` | The page `/import-export` |
| `api.rowFormats`, `api.exportRows`, `api.checkImport`, `api.importRows` | `lib/api/client.ts` | The typed calls. `orgId` is null for the personal workspace |
| `csvBody`, `rowFile` | `lib/api/row-files.ts` | Reads an export's answer: a success that is no CSV is never saved |

The browser refuses, before anything is sent: a file that is not UTF-8 (a wrong byte is refused, not replaced), UTF-16 text, a text that holds a NUL, a spreadsheet's own file (`.xlsx`, `.xls`, `.ods`, `.numbers`), and a file over 4 MB; a smaller file that the API still finds too large (`413`) is met with the advice to split it. One press sends one import, with one `Idempotency-Key` for the same file, so that pressing again after a timeout does not import it twice; Escape does not close the dialog while the rows are written, and a browser that closes it anyway, at a repeated press, finds it opened again. An export is saved by a link to the bytes the browser holds: the Content Security Policy is unchanged.

### Opening the file in a spreadsheet

- **Letters.** The file is UTF-8 with a byte order mark, which tells a spreadsheet so.
- **Separators.** The file uses commas. A spreadsheet set to a locale that writes decimals with a comma may show each row in one cell: open it through the spreadsheet's text import and choose the comma. Saved from such a spreadsheet, the file may use semicolons: an import takes commas, semicolons and tabs.
- **Numbers and dates.** A spreadsheet may rewrite what it saves in its own locale (`1,5`, `31.12.2026`) or a long number in scientific notation. The check names each such cell. Importing the file into the spreadsheet with those columns as text keeps them as written.
- **The apostrophe.** A cell that starts with `=`, `+`, `-`, `@`, a tab or a line break, or with their full-width forms (`＝`, `＋`, `－`, `＠`), could be run as a formula, which can send a sheet's data elsewhere or run a command ([OWASP, CSV Injection](https://owasp.org/www-community/attacks/CSV_Injection), read on 2026-12-25). Such a text is written with an apostrophe in front, which shows: `'-5 degrees`, `'+49 30 1234567`. Spaces, characters that show nothing and apostrophes before such a character do not hide it. The same is done after a `;`, a tab or a line break inside a text, where a spreadsheet set to another separator starts a cell, and there a quote does not hide it either. An import takes exactly those apostrophes away. **Excel may remove the protection when a file is saved and opened again** (OWASP's warning): do not save and reopen in Excel a file that holds other people's text.

With LibreOffice 26.8 (2026-12-25, formula evaluation on, comma, semicolon and tab as the separator), no cell of an export was taken for a formula; the same texts without the apostrophes gave formulas. Saved again by LibreOffice and imported, every value came back, except that a carriage return inside a text came back as a line feed. Excel and Numbers were not run.

## Take it elsewhere

**In a new app**, keep it when you create the app: `pnpm init-template --with import-export`. <!-- pack:template -->

**In an app made from this template**, the pack's files and lines come in with the template's update: see [the features index](README.md#take-a-feature). `pnpm --silent pack:show import-export --summary`, in a clone of this repository, lists every file and every line of the shared ones. <!-- pack:template -->

**In another codebase**, copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/application/__init__.py
  apps/api/app/kernel/application/outbox.py
  apps/api/app/kernel/application/rate_limit.py
  apps/api/app/kernel/authorization.py
  apps/api/app/kernel/errors.py
  apps/api/app/kernel/events.py
  apps/api/app/kernel/pagination.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/row_formats.py
  apps/api/app/kernel/spreadsheet.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/import_export/__init__.py
  apps/api/app/modules/import_export/domain.py
  apps/api/app/modules/import_export/ports.py
  apps/api/app/modules/import_export/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/spreadsheet_values.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_import_export_domain.py
  apps/api/tests/unit/test_import_export_row_formats.py
  apps/api/tests/unit/test_import_export_service.py
  apps/api/tests/unit/test_spreadsheet.py
packages:
  pytest>=9.1,<10
web files:
  apps/web/src/features/import-export/read-file.ts
web tests:
  apps/web/src/features/import-export/read-file.test.ts
web packages:
  vitest@5.1.2
```

`pytest tests/unit` runs these tests with no database and no fixture of the template. `domain.py` is the file reading and writing, alone: it takes the columns and a check, and nothing of the template but the errors and the text rules. `service.py` is the three actions over the formats. `read-file.ts` is the browser's reading of a chosen file, with no import.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/import_export/routes.py` (under `apps/api/app/`) | `AuthDeps`, `requires`, `errors`, `StrictInput`, `IdempotentCreates`, FastAPI | Your routes over `service.export(ctx, kind, cursor)`, `service.check(ctx, kind, text)` and `service.import_rows(ctx, kind, text)`, with your authentication giving a `TenantContext`. Answer an export as a download (`text/csv`, `Content-Disposition: attachment`, a name of the server's), and the next file in `Link` |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500`: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| `modules/import_export/adapters.py` | `Database`, `keeping_the_request_transaction` of `kernel/infrastructure/db.py` | A `RowWrites` whose `every_row_or_none(ctx)` commits everything written inside it or nothing, whatever exception ends it, and lets nothing commit early |
| `modules/import_export/module.py`, `modules/import_export/settings.py` | `Kernel`, `Contribution`, the settings | `formats = RowFormats()`, `formats.register(…)` with the formats of every module, then `ImportExportService(formats, writes, limiter, clock, max_import_rows=1000, max_export_rows=10000, imports_per_user_per_hour=10, checks_per_user_per_minute=20, exports_per_user_per_minute=6, max_concurrent_runs=2)` |
| The limiter `service.py` asks | `RateLimiter(tx, clock)` over `Transactions[KernelStore]` | Keep `rate_limit.py` and give it a `tx.as_system()` whose `.repo.increment_counter(bucket_key, window_start) -> int` counts in a store all your instances share, and whose `.repo.prune_counters(older_than, limit) -> int` drops the old counts when `prune(60)` runs, once a day. Or write a class with `hit(bucket, limit, window_seconds) -> None` that raises `RateLimitedError(retry_after_seconds=…)` and change the one import in `service.py` |
| A format in each module that has rows | The module's list and create | `RowFormat(kind="tasks", label="Tasks", columns=(…), read_permission=TASK_READ, page=…, create_permission=TASK_CREATE, check=…, create=…)`, as [above](#from-a-module-of-your-own) |

| Web files, under `apps/web/src/` | Needs | In their place |
|---|---|---|
| `features/import-export/` (but `read-file.ts`), `app/import-export/page.tsx` | React and Next.js; `lib/save-file.ts`; the typed API client; `useApi`, `useResource`, `useAction`, `TenantScope`, `PanelBoundary`, the state views and the classes of `globals.css` | Your own buttons and dialog over your client. Keep what the tests name: a file that is not UTF-8 never leaves the browser, an import is sent only after a check without errors and once for a press, the errors are a table by row and column, and a saved file is made of the answer's bytes |
| `lib/api/row-files.ts` | `ApiError` of `lib/api/errors.ts` | Two functions of your client: a success that is no `text/csv` is an error, and the next cursor comes from `Link`. A web on another origin than its API needs `Access-Control-Expose-Headers: Link, Content-Disposition`, or no next file is offered and nothing says so |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/row_format_rules.py`, `tests/integration/test_import_export_projects.py` | The app harness, the database under forced row-level security, and the module whose rows are written | For each format: a file holds no row of another user or organization; an import makes each row as one create does, with its events; an export imports again |
| `tests/integration/test_import_export_export.py`, `tests/integration/test_import_export_import.py` | The app harness and PostgreSQL | A row refused while writing leaves nothing; a key sent twice imports once; a member removed during an import; the export's headers and the next file |
| `tests/unit/test_import_export_contract.py` | The template's contract of the OpenAPI document | The export declares `text/csv` and its name |
| `tests/unit/test_import_export_composition.py` | The template's composition root | A kind declared twice, and a permission your application does not have, stop its startup |
| `lib/api/row-files.test.ts`, `features/import-export/*.test.tsx`, `ui/modal-dialog.testing.ts` | The template's client and web kit; the stub of `<dialog>` that jsdom lacks | Every state of the dialog and the page, and the bytes of a saved file |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). The pack calls no provider and holds no secret: what applies is the row about owners and row-level security, and the one about request bodies.

## How it works

1. **At startup** the composition root registers every module's `Contribution.row_formats` in one `RowFormats`. A kind declared twice stops startup, as does a permission that no module registers.
2. **An export** checks `rows:export`, the kind, then what the list asks; takes one of the places; counts itself; and writes the header, then page after page of the module's list (at most 100 rows a page, until a page is empty) until the file holds 10,000 rows or 4,000,000 bytes. Where rows are left, `Link` names the next file, which starts after the last row written: a row added or deleted meanwhile puts no other row into two files and skips none, and a row added meanwhile, newer than the cursor, is in none of them.
3. **A check** reads the file, as it was sent: the separator that splits the header row into the most of the format's names (of equals, the one that needs no tab taken off a name, then the comma); the header's names matched whatever their case and the spaces around them; each row by its column's types; then `check` of the module for each row without an error. It reads to the end, or to the first row past the bound, or to a row the reader cannot read, and writes nothing.
4. **An import** reads the file the same way. With one error, it is refused before anything is written. Then it calls `create` row by row, all in the request's one transaction: any failure rolls back every row, the event of each, and the audit entries with them. The first row locks the caller’s membership until the import commits, so a removal that arrives meanwhile waits for the whole import.
5. **With an `Idempotency-Key`**, an import sent again within 24 hours answers as the first did, and writes nothing; while the first is running, the second is refused (`409`).

An import of 1,000 rows is 1,000 creates in one transaction: a few statements and one event each. That is why a file is bounded, and why a larger set is imported in parts.

## Edge cases handled

| Case | What happens | Proved by |
|---|---|---|
| A text that begins with `=`, `+`, `-`, `@`, a tab, a line break or a full-width form, or has one where a cell could begin | Written with an apostrophe; no cell a spreadsheet reads starts a formula; taken away on import | `test_a_cell_a_spreadsheet_would_evaluate_gets_an_apostrophe`, `test_no_cell_a_spreadsheet_reads_starts_a_formula` |
| An apostrophe before a formula that was there before the export | Kept: one more is written, one is taken away | `test_the_apostrophes_are_taken_away_exactly_as_they_were_put` |
| Quotes, separators, line breaks and apostrophes in any place of a value | Written and read back the same | `test_what_is_written_is_read_back_the_same`, `test_every_type_written_is_read_back_the_same` |
| A number column that holds text | A bug of the module (`TypeError`), never written | `test_a_value_that_is_not_of_its_column_s_type_is_a_bug_never_written` |
| An empty file; a header alone | An error; no row and no error | `test_an_empty_file_is_an_error`, `test_a_file_of_only_a_header_has_no_rows_and_no_errors` |
| A byte order mark; CRLF, LF or CR | Read alike | `test_a_byte_order_mark_and_any_line_end_are_read` |
| Semicolons or tabs, and a comma in a quoted cell | The separator of the header; the comma stays in its cell | `test_the_delimiter_is_the_one_that_names_the_most_columns`, `test_a_semicolon_file_keeps_its_commas_and_quoted_semicolons` |
| Tabs, and an empty first name (a table written with its index) | Read by its tabs; the index is named as a column without a name | `test_a_table_written_with_its_index_is_split_by_its_tabs`, `test_a_table_written_with_its_index_reads_its_names_and_names_the_index` |
| A quote that never closes, text after a closing quote, a huge cell | One error of the pack's own words, at the row | `test_a_row_the_reader_cannot_read_is_named_in_words_of_our_own` |
| Line breaks inside a cell, empty rows | Rows numbered as a spreadsheet numbers them; empty rows skipped | `test_rows_are_numbered_as_a_spreadsheet_numbers_them`, `test_rows_are_numbered_from_the_first_line_of_the_file_that_was_sent`, `test_empty_rows_before_the_header_are_counted`, `test_empty_rows_are_skipped` |
| A column named twice, unknown, missing or unnamed; a header of none of them | Named: an error for twice, a required one missing or none; ignored and reported for the unknown and the unnamed | `test_a_header_that_cannot_be_used_is_an_error`, `test_an_unknown_column_and_an_exported_only_one_are_ignored_and_named`, `test_a_column_without_a_name_that_holds_data_is_named_by_its_place`, `test_a_header_that_names_no_column_to_read_is_an_error` |
| A row too long or too short | Too long is an error; too short has empty cells | `test_a_row_longer_than_the_header_is_an_error_a_shorter_one_is_not` |
| More than 1,000 rows or 50 names | Reading stops, and says so | `test_more_rows_than_the_limit_stop_the_reading`, `test_more_than_fifty_names_are_refused` |
| A cell of more than 10,000 characters (an export's apostrophes not counted) | An error at its row and column; the other rows are still read | `test_a_cell_longer_than_10_000_characters_is_an_error`, `test_a_text_at_the_bound_is_read_back_from_its_own_export_whatever_apostrophes_it_adds` |
| A megabyte of one cell, of quotes, of separators or of line ends | Read in linear time | `test_the_largest_file_of_any_shape_is_read_in_linear_time` |
| A NUL, as a UTF-16 file without its byte order mark holds | Refused: the dialog says how to save the file; the API answers `422` | `read-file.test.ts`, `test_a_file_that_holds_nul_is_refused` |
| Characters that hide or reorder text | Removed | `test_hidden_characters_are_removed_and_line_breaks_stay_as_written` |
| `1,000`, `1e3`, `2026-02-30`, a time without an offset | Errors that say what to write | `test_a_value_of_the_wrong_form_is_named_by_row_and_column` |
| A name the module refuses | An error at its row, in the check and before any import | `test_the_check_of_a_row_refuses_it_by_row` |
| A row refused while writing (row 700 of a thousand) | Nothing written, no event; the answer names row 700 with the module's status | `test_a_row_refused_while_it_is_written_undoes_every_row`, `test_an_import_of_projects_that_fails_writes_nothing` |
| A create that would commit early | Refused: nothing is written | `test_a_create_that_commits_early_fails_the_import_and_writes_nothing` |
| A caller removed from the organization before or during an import | `404` and nothing written before; a removal during it waits for the whole import | `test_a_caller_removed_after_the_request_resolved_them_imports_nothing`, `test_a_removal_that_arrives_between_two_rows_waits_for_the_whole_import` |
| A permission lost between the check and the import | `403`, nothing written | `test_a_permission_lost_between_the_check_and_the_import_imports_nothing` |
| The same file sent twice | With one key, imported once; without one, twice | `test_one_key_imports_a_file_once`, `test_the_same_file_sent_twice_at_once_with_one_key_is_imported_once`, `test_without_a_key_the_same_file_is_imported_each_time_it_is_sent` |
| The eleventh import of an hour | Refused before the file is read | `test_the_eleventh_import_of_an_hour_is_refused_before_its_file_is_read` |
| Too many files at once | `429` with `Retry-After: 1` | `test_only_so_many_files_are_worked_on_at_once` |
| An export of no rows, or of more rows than a file | The header alone; cut, with the next file in `Link`, and every row once over the files | `test_an_export_of_nothing_is_the_header`, `test_a_list_longer_than_a_file_is_split_and_each_file_links_to_the_next`, `test_a_row_deleted_between_two_files_loses_no_other_row` |
| Another user's or organization's rows | In no file | `test_an_export_holds_only_what_the_caller_may_list` |
| A kind that nobody declares; one that is only exported | `404`; exported and never imported | `test_a_kind_no_module_declares_is_not_found`, `test_a_kind_without_a_create_is_exported_and_never_imported` |
| The answer of an export | A file to save: `attachment`, named after the kind and the day, with the headers against sniffing and no shared cache | `test_an_export_is_a_file_to_save_never_a_page_to_show`, `test_an_export_names_its_file_by_the_kind_and_the_day` |
| A chosen file that is not UTF-8, or a spreadsheet's own | Refused in the browser, with what to do | "refuses a byte that is not UTF-8 wherever it is, rather than reading it as U+FFFD" |
| A press of Import while one is under way | One request | "checks the file as text, then imports it on one press, once" |
| A failed import pressed again | The same key | "shows why the import was refused and sends the same key when it is pressed again" |

The contract's tests are in `apps/api/tests/unit/test_import_export_row_formats.py`; startup's in `tests/unit/test_import_export_composition.py`; the file's in `tests/unit/test_import_export_domain.py`; the actions' in `tests/unit/test_import_export_service.py` and `tests/integration/test_import_export_export.py` and `test_import_export_import.py`; the rules of every format in `tests/row_format_rules.py`, run for projects in `tests/integration/test_import_export_projects.py` and for each generated module in its own test. The web's are beside the feature, in `lib/api/row-files.test.ts` and `client.test.ts`, and in `a11y-states.test.tsx`.

## Extend it

- **Another kind** is a format of the module that owns the rows: [From a module of your own](#from-a-module-of-your-own). It appears on the page by itself.
- **A column that is exported only** is `Column("updated_at", "datetime", exported_only=True)` with its value in `page`'s cells. An import does not read it, and reports it as not read.
- **An export for admins only** is one line in `app/modules/import_export/domain.py`: `ROWS_EXPORT = Permission("rows:export", personal=True, org_roles=ADMIN_ONLY)`. A person still exports their personal rows; in an organization, admins alone.
- **A set larger than the bounds** goes in parts. An export offers the next file. For an import, split the file, each part with the header row, and check every part before importing any: each part is all or nothing on its own. To take more at once, raise `IMPORT_EXPORT_MAX_IMPORT_ROWS` and `MAX_REQUEST_BODY_BYTES`, and measure how long a request takes.
- **Updating rows that are already there** needs a key to match them by and a rule for a row changed meanwhile: a module's own decision, in its own create or a use case of its own.
- **A job in the background**, for files of a hundred thousand rows, can use the same formats: a job that pages `page` or calls `create` per row, with its own notice when done.

## Limits and cost

- An import: at most 1,000 rows, a megabyte (`MAX_REQUEST_BODY_BYTES`), 50 columns and 10,000 characters a cell (the apostrophes an export adds not counted); 10 an hour for each user.
- An export file: at most 10,000 rows and 4,000,000 bytes, read 100 rows a query; 6 a minute for each user.
- A check: 20 a minute for each user.
- Files read or written at once per API instance: 2.
- An export file can hold more than an import takes (10,000 rows against 1,000, 4,000,000 bytes against a megabyte of request): split it before importing it.
- An import holds one transaction for the time of its creates, and the outbox delivers one event a row.

## What it does not do

- A spreadsheet's own format (`.xlsx`, `.ods`): save it as CSV UTF-8. Reading such files is the `files` pack's work, under its bounds.
- Updating rows that are there: an import only creates. Importing an export again makes each row once more.
- Matching columns of other names: the header's names must be the columns' names, in any letter case.
- A job in the background, progress, or a partial import.
- Refusals that only the database can tell are found while writing, not by the check.
- It is no backup: it holds the columns a module names, not related rows or files.

## Evidence

`mocked` and `local`: there is no provider. The unit tests run without a database; the routes, the formats and the refusals run against PostgreSQL 17 on this machine, as the runtime role under forced row-level security; the buttons, the dialog and the page are tested in jsdom, with axe on every state. The export was opened with LibreOffice 26.8 on this machine, as under [Opening the file in a spreadsheet](#opening-the-file-in-a-spreadsheet). Not run: a signed-in browser with Clerk, Excel and Numbers, and a deployment.
