# Files

Upload files from a page or from your own code, straight to an S3-compatible store (AWS S3, Cloudflare R2, Supabase Storage or another), with a folder on your machine as the mock. The text of a file is read in the background and kept for other modules. Pack `files` (aliases `uploads`, `documents`), requirements FILE-01 to FILE-13 (§10.5 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

Take this to store files and to read the text that is in them.
For the rows of a list in and out as CSV, take [Import and export of rows](import-export.md). <!-- pack:import-export -->
For text from scans and pictures, add [Reading scans](ocr.md). <!-- pack:ocr -->
To ask questions of the text, add [A knowledge base](rag.md). <!-- pack:rag -->

**Whoever holds a signed address can use it until it expires** (10 minutes by default). Do not log or share one.

## What it does

- A page, `/files`, in the Tools menu: choose or drop files, watch each upload with a progress bar (cancel, retry, retry all), see every file with its size and state, read its text, download it, delete it. With `FILES_MODE=disabled` the page says what to set in place of the upload area, offers no download, and keeps what is stored listed.
- An upload in three steps (declare, send the bytes to the store, complete) under `POST /api/v1/files`, and the same under `/api/v1/orgs/{org_id}/files` in an organization.
- Text from PDF, Word, PowerPoint, Excel, OpenDocument (text, spreadsheet, presentation), EPUB, RTF, email (`.eml`), HTML, text, CSV and JSON files, in labelled parts (pages, sheets, slides, sections, chapters; an email's headers, body and attachments' names).
- With [reading scans](ocr.md), the text of a scanned PDF and of a picture too, each page a part. <!-- pack:ocr -->
- An EPUB gives a part for each chapter, in the order of the book, without the chapters' `<title>`s and the readings written over words (ruby); an OpenDocument file gives what the Word, Excel or PowerPoint reader would (sections; a part for each sheet; `Slide 1`, `Slide 2`, …); an RTF file its text, footnotes and endnotes. An email gives its subject, sender, recipients and date as they are written, its body (the plain text if there is any, else the HTML as text), the messages inside it and the names of its attachments, which are never read.
- A spreadsheet's cells read as their sheet shows them: a decimal to the 15 digits Excel keeps (`19.99`, not `19.989999999999998`; a formula's total `1072.11`, not `1072.1100000000001`), and a date, a time or a percentage by the cell's style (`2026-12-31`, `14:30`, `2.5%`), in either of Excel's calendars.
- `FileService` and the events `files.file_ready`, `files.file_failed` and `files.file_deleted` for your own modules.
- A file that cannot be read (`unsupported` or `failed`) tells the person who uploaded it: a notice of the kind `files.file_failed`, "A file could not be read", with the name and the reason in the page's words, that links to `/files`. A file that is read tells nobody: it takes seconds, and its page shows it. The notice goes through the kernel's `Notifier` port (`app/kernel/notices.py`), so an app that stores no notices tells nobody.
- The tools `list_files` and `read_file` for the assistant's model. Under each file read the chat names the file (AST-10). <!-- pack:assistant -->
- The search over the app's rows finds a file by its name, for whoever may list it: `FileService.search_source` ([Search over the app's rows](app-search.md)). <!-- pack:app-search -->
- A check on `/integrations` and in `pnpm check:setup`.

A file belongs to a user or to an organization, and the database enforces it (row-level security, forced). In an organization every member may list, read and upload; an administrator may delete any file, a member only what they uploaded.

## Use it

### Settings

| Variable | Default | What it is |
|---|---|---|
| `FILES_MODE` | `mock` | `mock` keeps files in a folder on this machine and calls nothing. `sandbox` and `live` use your store: `mock` and `sandbox` are refused in production, `live` outside it. `disabled`: uploading and downloading answer `503`; files already read can still be listed, read and deleted, and the list says `available: false`; an upload still to be read waits, and is read if files are on again within a week |
| `FILES_S3_ENDPOINT` | | `sandbox` and `live`: the store's address without the bucket. `https`, except on this machine, where the server calls the store directly, never through a proxy of the environment (`HTTP_PROXY`, `ALL_PROXY`) |
| `FILES_S3_REGION` | `auto` | The store's region (`auto` for R2) |
| `FILES_S3_BUCKET` | | A private bucket |
| `FILES_S3_ACCESS_KEY_ID`, `FILES_S3_SECRET_ACCESS_KEY` | | A key for that bucket |
| `NEXT_PUBLIC_FILES_ORIGIN` | | **Web app**, `sandbox` and `live` only: the origin of the store (`scheme://host[:port]`, of `FILES_S3_ENDPOINT`), so that the page's Content Security Policy lets the browser send to it. `https`, except on this machine. The build fails without it. The mock needs nothing |
| `FILES_MAX_BYTES` | `20000000` | The largest file, 1,024 to 100,000,000. Reading a file's text holds it in memory |
| `FILES_MAX_TOTAL_BYTES_PER_OWNER` | `1000000000` | All files of one user or organization together, unfinished uploads included |
| `FILES_UPLOADS_PER_USER_PER_MINUTE` | `20` | Uploads a user declares a minute, 1 to 1,000 |
| `FILES_UPLOADS_PER_USER_PER_DAY` | `500` | Uploads a user declares a day, 1 to 100,000. One counts even when it is refused later (no space, say) or deleted |
| `FILES_URL_TTL_SECONDS` | `600` | How long an upload or download address works, 60 to 3,600 |
| `FILES_MAX_CONCURRENT_STORE_CALLS` | `8` | Completions waiting for the store at once per API instance, 1 to 64 |
| `FILES_EXTRACT_SECONDS` | `60` | For reading one file's text, 1 to 240. Keep it at least 120 under the longest a function may run (180 or less where that is 300 s): the reading starts up to 60 seconds after the response and also waits for the store |
| `FILES_LOCAL_DIR` | | `mock` only: the folder. Empty: one under the system's temporary folder |

`mock` needs no account at a provider: run `pnpm dev`, open `/files` and upload. The mock's signed addresses point at the web app's own origin (`APP_BASE_URL`), whose `/api/v1/…` rewrite hands them to the API, so no store origin is needed.
Where scans are read, a call to the recognizer follows the reading of a scan, within the same run of the function: leave room for it too ([its limits](ocr.md#limits-and-cost)). <!-- pack:ocr -->

**In an app as shipped, run the job `drain-outbox` every minute** (or every few minutes) if your plan allows it. Reading a file, and deleting a deleted one's object, are slow events of the outbox ([which events wait for which](../operations.md#outbox)): after a response they run when one of the four places for slow events on that instance is free. One left over is taken by a run that is going, by a later request that records an event, or by the job, which takes slow events after every other. Until then the file stays `processing`, as it does when a reading failed and waits for its retry. As shipped the job runs once a day, so a file can stay like that for a day; from ten minutes after it was added, its row says that reading is taking longer than usual, that it is tried again by itself and that nothing has to be done ([Scheduled jobs](../operations.md#scheduled-jobs)). On a laptop: `cd apps/api && uv run python -m app.cli job drain-outbox`.

### Set up a store

You need: a **private** bucket, a key for it that can put, get, delete and list, where the store has such a setting a CORS rule that lets your web app's origin `PUT` to it, the variables above, then the checks. The page sends one header with the upload, `Content-Type`, and no credentials, so this is all a CORS rule has to allow. Downloads are plain links and need no CORS.

On AWS S3 and Cloudflare R2 the rule belongs to the bucket:

```json
[
  {
    "AllowedOrigins": ["https://app.example.com"],
    "AllowedMethods": ["PUT"],
    "AllowedHeaders": ["Content-Type"],
    "MaxAgeSeconds": 3600
  }
]
```

List the exact origins of your web app (production, and each other one you use, such as `http://localhost:3000` for a local build against a real store). Do not use `*`.

What follows was read on 2026-12-22 in the stores' documentation and, where it says so, in their source code. **None of it was tried against a store**: the adapter's tests are `mocked`, and a live check is `NOT RUN` (see [Evidence](#evidence)).

| | AWS S3 | Cloudflare R2 | Supabase Storage | MinIO |
|---|---|---|---|---|
| A key for one bucket only | yes (IAM) | yes | **no** | yes (policy) |
| CORS for your origin | a rule of the bucket | a rule of the bucket | **not configurable** | for the whole server |
| `FILES_S3_REGION` | the bucket's | `auto` | the project's | any, unless the server is configured with one |
| A copy conditional on the object's ETag | yes | yes | yes | yes |
| A download address can ask for `attachment` | yes | **not documented** | yes (source) | yes (source) |
| A kept object says `attachment` itself | yes | yes | **no** (source, read 2026-12-25) | yes (source, read 2026-12-25) |

**AWS S3.** Create a bucket and leave public access blocked. Put the JSON above in the bucket's CORS setting (the console takes JSON only). Make an IAM access key with this policy, for this bucket only:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow", "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"], "Resource": "arn:aws:s3:::YOUR_BUCKET/*" },
    { "Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::YOUR_BUCKET" }
  ]
}
```

`s3:ListBucket` is needed: without it, asking for an object that is not there answers `403` instead of `404`, which reads as a refused key, and the check of the store fails. The copy that completes an upload needs `s3:GetObject` on the source and `s3:PutObject` on the target. The region is the bucket's own (`auto` is not an AWS region): `FILES_S3_ENDPOINT=https://s3.<region>.amazonaws.com`, `FILES_S3_REGION=<region>`, `NEXT_PUBLIC_FILES_ORIGIN=https://s3.<region>.amazonaws.com` (the adapter puts the bucket in the path). Sources: [CORS](https://docs.aws.amazon.com/AmazonS3/latest/userguide/ManageCorsUsing.html), [HeadObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_HeadObject.html), [CopyObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_CopyObject.html), [GetObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObject.html).

**Cloudflare R2.** Create a bucket (private by default). In the dashboard: R2 object storage, the bucket, Settings, CORS Policy, Add, the JSON tab; paste the rule above. Create an API token with **Object Read & Write** for that one bucket, and use its Access Key ID and Secret Access Key. Then `FILES_S3_ENDPOINT=https://<account-id>.r2.cloudflarestorage.com` (a jurisdictional bucket uses its jurisdiction's address), `FILES_S3_REGION=auto`, `NEXT_PUBLIC_FILES_ORIGIN=https://<account-id>.r2.cloudflarestorage.com`. Sources: [CORS](https://developers.cloudflare.com/r2/buckets/cors/), [tokens](https://developers.cloudflare.com/r2/api/tokens/), [S3 compatibility](https://developers.cloudflare.com/r2/api/s3/api/).

**Supabase Storage.** Create a private bucket. In the project's Storage settings turn on the S3 connection and generate S3 access keys. **Those keys open every bucket of the project and pass row-level security**, and they cannot be limited to one: give the files a Supabase project of their own. Then `FILES_S3_ENDPOINT=https://<project-ref>.storage.supabase.co/storage/v1/s3`, `FILES_S3_REGION=<the project's region>`, `NEXT_PUBLIC_FILES_ORIGIN=https://<project-ref>.storage.supabase.co`. Its CORS cannot be configured, and whether it lets a browser on your origin upload to this address is **NOT VERIFIED**: try one upload first, and use another store if the browser reports a CORS error. Sources: [authentication](https://supabase.com/docs/guides/storage/s3/authentication), [compatibility](https://supabase.com/docs/guides/storage/s3/compatibility), [the server's source](https://github.com/supabase/storage).

**MinIO, for tries on your own machine only.** Its community repository was archived on 2026-04-25 and is read-only, so it gets no more fixes: do not keep an app's files in it. The server refuses a CORS rule for a bucket; `MINIO_API_CORS_ALLOW_ORIGIN` sets it for the whole server, and its default allows **every** origin. Make a private bucket and a key whose policy allows the four actions of the AWS example on it. Then `FILES_MODE=sandbox`, `FILES_S3_ENDPOINT=http://localhost:9000` (plain `http` is accepted on this machine only) and `NEXT_PUBLIC_FILES_ORIGIN=http://localhost:9000`. Source: [the repository](https://github.com/minio/minio).

### Check it

1. `pnpm check:setup` (it contacts a store only when `FILES_MODE` is `sandbox`) or `/integrations` when signed in: the check writes, reads, copies and deletes a small object, verifies that a copy conditional on an ETag is refused for another object, reads its object back through a signed download address and fails when the answer is not an attachment, and reads a small text in the process that reads files.
2. In the app, upload one file and then **download it**: the browser must save it, not open it. The object that is kept says `application/octet-stream` and `Content-Disposition: attachment` itself, and a download address asks for both once more (`response-content-type`, `response-content-disposition`, with the file's name), so a store that ignores what an address asks still sends an attachment, without the name. One store keeps no `Content-Disposition` on the copy (Supabase Storage, in the table above): there the object's `application/octet-stream` and what the address asks make it a download.

### HTTP

Declare the file:

```http
POST /api/v1/files
Authorization: Bearer <Clerk session token>
Content-Type: application/json
Idempotency-Key: <a new UUID for each file>

{"name": "notes.txt", "media_type": "text/plain", "size_bytes": 17}
```

`name` has at most 255 characters and no path, control or invisible character. `media_type` is one of the types text can be read from, or `application/octet-stream` when the browser does not know it. An email has no bytes that say it is one: declare `message/rfc822`, or it is read as the plain text it is (the page does this for a `.eml` file). `size_bytes` is exactly how many bytes will be sent. The answer (`201`):

```json
{
  "file": {
    "id": "0f8fad5b-d9cb-469f-a165-70867728950e",
    "name": "notes.txt",
    "media_type": "text/plain",
    "size_bytes": 17,
    "status": "pending",
    "code": null,
    "detected_type": null,
    "characters": null,
    "created_at": "2026-12-22T10:00:00Z",
    "organization_scoped": false,
    "can_delete": true
  },
  "upload": {
    "method": "PUT",
    "url": "https://<store>/<bucket>/staging/user/<id>/<file id>?X-Amz-Signature=…",
    "headers": {"Content-Type": "text/plain"},
    "expires_at": "2026-12-22T10:10:00Z"
  }
}
```

Send the bytes to `upload.url` with `upload.method` and exactly `upload.headers` (no cookies, no `Authorization`), then complete:

```http
POST /api/v1/files/{id}/complete
```

The answer is the file (`200`), now `processing`. Read it again until it is `ready`, `unsupported` or `failed`. The rest: `GET /files` (newest first, `limit`, `cursor`, with `can.create`, `can.delete` and `available`, false with `FILES_MODE=disabled`), `GET /files/{id}`, `GET /files/{id}/text` (parts of a ready file, `cursor`, `limit`), `POST /files/{id}/download` (answers `{url, expires_at}`), `DELETE /files/{id}`.

| Status | `code` | When |
|---|---|---|
| `400` | `INVALID_REQUEST` | The name, type or size breaks a rule: the message says which |
| `401`, `403` | | Not signed in; the role does not allow it |
| `404` | `NOT_FOUND` | No such file for this user or organization |
| `409` | `CONFLICT` | No space left; 50 uploads under way; the bytes have not arrived, the address expired, or what arrived is not what was declared; the upload is not complete (download) |
| `422` | `VALIDATION_FAILED` | A field outside its bounds |
| `429` | `RATE_LIMITED` | Uploads a minute or a day; the user's writes a minute (`WRITES_PER_USER_PER_MINUTE`: declaring, completing, downloading and deleting each count); or no free place; `Retry-After` |
| `503` | `NOT_CONFIGURED` | `FILES_MODE=disabled`, or the store refused the key or the request |
| `503` | `DEPENDENCY_UNAVAILABLE` | The store did not answer: send the completion again |

A `POST /files` sent again with the same `Idempotency-Key` returns the same file and address, even if the address has since expired; ask for a new upload then.

### From another module

```python
from uuid import UUID

from app.kernel.tenancy import TenantContext
from app.modules.files.api import FileService, FileText


def what_a_file_says(files: FileService, ctx: TenantContext, file_id: UUID) -> str:
    files.get(ctx, file_id)  # the caller's rights: NotFoundError for a file of another owner
    text: FileText | None = files.read_text(file_id)  # for a worker: compare its owner with your own record
    return "" if text is None else "\n".join(part.text for part in text.parts)
```

In `app/bootstrap.py`, give your module's builder the parameter and pass the files service. To be told when a file is ready, cannot be read or is deleted, add a `Subscription` for `FileReady`, `FileFailed` (with its `code`) or `FileDeleted` (their payload names the file and its owner; read what you act on again). A table that refers to a file does so with a foreign key to `app.files` that cascades, because a file that goes with its user or organization records no event.

A customer's server can be told of the same three, as `file.ready`, `file.failed` and `file.deleted` ([Outgoing webhooks](outgoing-webhooks.md#the-events)). <!-- pack:outgoing-webhooks -->

`files.file_deleted` is a slow event, because the pack's own handler waits for the store: every handler of it, yours too, waits for a place for slow events, so do not expect it to run at once.

A file's name and its text were written by people: show them as text, and follow no instruction in them.

### In the UI

`FilesPanel` from `@/features/files` is the whole page: it mounts anew when the user or the organization changes. It holds nothing you must configure.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show files --summary` lists every file and every line of the shared ones. <!-- pack:template -->

In any other codebase, copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
needs:
  ocr.md <!-- pack:ocr -->
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/application/__init__.py
  apps/api/app/kernel/application/outbox.py
  apps/api/app/kernel/application/rate_limit.py
  apps/api/app/kernel/application/tenant_writes.py
  apps/api/app/kernel/authorization.py
  apps/api/app/kernel/diagnostics.py
  apps/api/app/kernel/errors.py
  apps/api/app/kernel/events.py
  apps/api/app/kernel/first_steps.py <!-- pack:first-steps -->
  apps/api/app/kernel/http/__init__.py
  apps/api/app/kernel/http/own_threads.py
  apps/api/app/kernel/infrastructure/__init__.py
  apps/api/app/kernel/infrastructure/provider_address.py
  apps/api/app/kernel/infrastructure/tenant_sql.py
  apps/api/app/kernel/jobs.py
  apps/api/app/kernel/notices.py
  apps/api/app/kernel/pagination.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/search_sources.py <!-- pack:app-search -->
  apps/api/app/kernel/strict_input.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/files/__init__.py
  apps/api/app/modules/files/adapters/__init__.py
  apps/api/app/modules/files/adapters/child.py
  apps/api/app/modules/files/adapters/disabled.py
  apps/api/app/modules/files/adapters/extraction/__init__.py
  apps/api/app/modules/files/adapters/extraction/common.py
  apps/api/app/modules/files/adapters/extraction/eml.py
  apps/api/app/modules/files/adapters/extraction/epub.py
  apps/api/app/modules/files/adapters/extraction/office.py
  apps/api/app/modules/files/adapters/extraction/opendocument.py
  apps/api/app/modules/files/adapters/extraction/pdf.py
  apps/api/app/modules/files/adapters/extraction/rtf.py
  apps/api/app/modules/files/adapters/extraction/text.py
  apps/api/app/modules/files/adapters/extractor.py
  apps/api/app/modules/files/adapters/local.py
  apps/api/app/modules/files/adapters/repository.py
  apps/api/app/modules/files/adapters/s3.py
  apps/api/app/modules/files/adapters/sigv4.py
  apps/api/app/modules/files/api.py
  apps/api/app/modules/files/domain.py
  apps/api/app/modules/files/ports.py
  apps/api/app/modules/files/probe.py
  apps/api/app/modules/files/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/deadlines.py
  apps/api/tests/files_documents.py
  apps/api/tests/files_s3_stub.py
  apps/api/tests/frozen_clock.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_files_domain.py
  apps/api/tests/unit/test_files_extraction.py
  apps/api/tests/unit/test_files_extractor.py
  apps/api/tests/unit/test_files_formats.py
  apps/api/tests/unit/test_files_local.py
  apps/api/tests/unit/test_files_probe.py
  apps/api/tests/unit/test_files_s3.py
  apps/api/tests/unit/test_own_threads.py
  apps/api/tests/unit/test_provider_address.py
  apps/api/tests/unit/test_text.py
packages:
  anyio
  cryptography
  httpcore>=1.0.9,<2
  httpx>=0.29,<0.30
  psycopg[binary]>=3.3,<3.4
  pydantic>=2.14,<3
  pypdf>=7.3.1,<8
  pytest>=9.1,<10
web files:
  apps/web/src/features/files/use-leave-warning.ts
web packages:
  react@19.3.1
```

`pytest tests/unit` runs these tests with no database, no store and no fixture of the template: the S3 adapter is checked against a stand-in on this machine. The child process that reads a file is `python -m app.modules.files.adapters.child`, so change that path in `adapters/extractor.py` if you move the package. `use-leave-warning.ts` asks before the page is left during an upload, with React alone. `cryptography` is for pypdf: many PDFs that only forbid copying are encrypted and open with no password, and without it such a file is refused as encrypted.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/files/settings.py` (under `apps/api/app/`) | `CoreSettings`, `Mode`, `mode_problems`, `secret`, `key_problems`, `Reservation` | Your configuration with the same fields. Refuse to start with `mock` or `sandbox` in production, with `live` outside it, and without the endpoint, bucket and keys in `sandbox` or `live`. Refuse a `FILES_S3_ENDPOINT` that is not `https` (`http` only to this machine: `localhost`, `127.0.0.0/8` or `::1`) or holds credentials, a query or a fragment: the files and their signed addresses would cross the network in the clear. Refuse a bucket, region or key ID with a slash or a space: each is part of an address |
| `modules/files/module.py` | `Kernel`, `Contribution`, `pick`, `Job`, `Subscription`, `AuthDeps`, `API_PREFIX` | `store = S3FileStore(endpoint=…, region=…, bucket=…, access_key_id=…, secret_access_key=…, clock=clock)` (`LocalFileStore(directory=…, public_url=…, clock=clock)` for `mock`, with `public_url` the address the browser reaches its route at; `DisabledFileStore()` for `disabled`, and then `available=False` to `FileService`), then `FileService(tx, store, ChildProcessExtractor(timeout_seconds=…), limiter, clock, FileLimits(…), NoopNotifier(kinds))`. `NoopNotifier`, of `app/kernel/notices.py`, tells nobody; it takes `kinds = NoticeKinds()` with `kinds.register([FILE_FAILED_NOTICE])`. Hand in your own `notify(Notice)` instead to tell an uploader of a file that cannot be read. Run `service.sweep` once a day and close the S3 store at shutdown |
| `modules/files/routes.py` | `AuthDeps`, `errors`, the idempotency dependencies, the page cursors, `request_context`, FastAPI and `anyio` | Your router. A completion waits for the store, so run it on `OwnThreads`, as `build_completion_router` does. For `mock` the router also takes the upload, up to `FILES_MAX_BYTES`, and serves the download: the `PUT` and the `GET` on the address `LocalFileStore` signs |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| The queue | `tx.record(event)` and a `Subscription` | A queue that retries and calls `service.extract(delivered)` for each `FileUploaded`, `service.delete_objects(delivered)` for each `FileDeleted` and `service.tell_failed(delivered)` for each `FileFailed`, where `delivered.event` is that event and `delivered.attempts` counts the tries, this one included. `FileLimits.outbox_max_attempts` is the number your queue stops at: on that try a file that still cannot be read is marked failed. A `PutOffError` (files are turned off) is no try: run the handler again at its `until`. The first two wait for the store: keep them off your request threads |
| The transactions and `supabase/migrations/20261222000200_files.sql` | `adapters/repository.py` asks a psycopg connection; the migration names the template's users, organizations, roles and `app.ctx_*()` functions | `tx.as_tenant(ctx)` and `tx.as_system()`, each giving `repo = PgFileRepository(conn)` with `record(event)`, `audit(entry)` and `lock_my_role(org_id)`, the first under row-level security as the caller. Your tables under the same rule: the owner filters every query |
| `has_owner` in `adapters/repository.py`, which you copy, for the reading of scans | `app.users` and `app.organizations`, each with `id` and `deleted_at`: a file whose owner is marked deleted is sent to no provider | Tables or views with those columns, or your own query in it | <!-- pack:ocr -->
| The limiter | `RateLimiter(tx, clock)` | A `hit(bucket, limit, window_seconds)` that raises `RateLimitedError(retry_after_seconds=…)`, or `rate_limit.py` with a store of counters your instances share, and `prune(60)` of it once a day, or the counts pile up |
| `modules/files/tools.py` | `StrictInput` through `kernel/http/schemas.py` and the model tools of `kernel/model_tools.py`, which the assistant pack brings | If no model calls tools, leave it out, with its test `tests/integration/test_files_model_tools.py` and the lines of `module.py` marked `pack:assistant` | <!-- pack:assistant -->

The lines to add in files you have already:
(`pnpm --silent pack:show files <path>` prints them.) <!-- pack:template -->

- `apps/web/src/lib/api/client.ts`: the seven calls `listFiles`, `createFile`, `getFile`, `completeFile`, `downloadFile`, `fileText` and `deleteFile`. The page does not type-check without them; their types come from the API's document (`pnpm contracts`).
- `.env.example`: the `FILES_*` lines and `NEXT_PUBLIC_FILES_ORIGIN`.
- `vercel.json`: the daily cron `/api/v1/jobs/sweep-files`, or your own scheduler for the job `sweep-files`. Without it, abandoned uploads and objects that could not be deleted at once stay in the store.
- API: `app/kernel/diagnostics.py` is copied with the list; `app/kernel/http/app.py` and `app/kernel/http/body_limit.py` carry `upload_limits`, so that the mock store's route takes a body of up to `FILES_MAX_BYTES`: give your server the same exception.
- Web: the `Files` line of `ui/tools-menu.tsx`; `filesOrigin` in `lib/csp.ts`, `lib/env.server.ts` and `next.config.ts`, so that the browser may send to your store; and, for `mock`, `filesThroughApp` in `lib/env.server.ts` with the `proxyClientMaxBodySize` lines of `next.config.ts`, without which an app with a `proxy.ts` cuts an upload over 10 MB short.

The web part, apart from `use-leave-warning.ts`:

| Files under `apps/web/src/` | Needs | In their place |
|---|---|---|
| `features/files/upload.ts`, `upload-queue.ts`, `describe.ts` and `xhr.testing.ts` | The generated types, `ApiError`, `hasCode` and `formErrors`; `upload.ts` uses `XMLHttpRequest` alone, for progress | Your types and error type: `upload-queue.ts` needs only the calls of its port |
| `lib/api/use-processing-refresh.ts`, a hook of the core that `/files` asks with | `useApi` and `hasCode` | Your own asking again while a file is read |
| The rest of `features/files/` and `app/files/page.tsx` | React, `next/link` and `usePathname`; `isWebAddress` of `ui/outside-link.tsx`; `useApi`, `useAction`, the paged list, the list panel, focus and state helpers, `PanelBoundary`, `TenantScope`, `presentError`, `signInUrlFor`, the shared classes | Your own list and calls |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/unit/test_files_settings.py` | Builds the template's configuration | Each refusal of the settings row, among them a plain `http` endpoint of another machine |
| `tests/unit/test_files_notice_words.py` | Reads the words of the page in `apps/web/src/features/files/describe.ts` | The notice says why in the words of your page |
| `tests/integration/test_files_*.py` | The app harness and the database | The quota and the limit of uploads under way, two declarations at once, a completion twice, an upload address that cannot change a completed file, another owner's file that is not found, and an uploader told once of a file that cannot be read |
| `tests/integration/test_packs_together.py` | The app harness and five other packs; an app without one of them has no such file | One run through your product, from an upload to what reads the file |
| `features/files/files-panel.test.tsx`, `features/files/upload.test.ts`, `features/files/upload-queue.test.ts` | The template's web kit and generated types | A few uploads at once, each declared when its turn comes; a create tried again keeps its `Idempotency-Key`; the bytes go to the signed address with the API's headers and nothing else; each file offers only what its state allows |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). Two rows are different here: the limit on a request body has one exception, the mock store's upload route; and nothing may log a signed address, which lets its holder use it until it expires.

## How it works

1. `POST /files` checks the name, the declared type and size, the user's rate (a minute and a day), the number of uploads under way and the owner's quota, stores a `pending` row and signs an address for a **staging** key, fixed to that size and type.
2. The browser sends the bytes to the store. They never pass through the API: the platform limits a request body to 4.5 MB.
3. `POST /files/{id}/complete` compares what arrived with what was declared and copies exactly that object, conditional on its ETag, to a new final key that no signed address can write, as `application/octet-stream` with `Content-Disposition: attachment` (the declared type stays in the row). An address still valid cannot change the file, and two completions make one file.
4. The completion records `files.uploaded`; its handler reads the file in a child process (no settings or secrets in its environment, killed after `FILES_EXTRACT_SECONDS`, memory-limited where the system can) and stores the text in parts. The type comes from the bytes, but for an email, which is text that its declared type names. Where no child can be started the file is retried and ends as `processing_failed`: it stays stored and can be downloaded.
5. A file that ends as `unsupported` or `failed`, by the reader or because the sweep found its processing dead, records `files.file_failed` in the same transaction, so that a crash loses neither the state nor the telling of it. That handler reads the row again and tells the uploader, with the event's ID in the notice's key. A file deleted by then, or whose uploader's account is deleted, tells nobody.
6. Deleting a row, by a cascade too, queues the object's deletion in the same transaction. A handler deletes it after the response, on a place for slow events; reading an upload clears a few deletions that are due; and the daily job `sweep-files` deletes what is left, batch after batch, with the uploads nobody completed.

The page: a queue (`upload-queue.ts`, no React) declares, sends and completes each file, three at once at most, and knows what a failure leaves behind: a lost connection keeps the row and its address for a retry, an expired address is replaced, a lost completion answer only completes again, and an upload removed after a failed completion has its row listed, because the server may have the file. The list polls the files still being read, not while the tab is hidden.

The longer version: [architecture](../architecture.md#files-upload-text-and-deletion).

## Edge cases handled

API tests are under `apps/api/tests/`. A web test is a name in `apps/web/src/features/files/`: `files-panel.test.tsx` (panel), `upload-queue.test.ts` (queue) or `upload.test.ts` (upload).

| Case | What happens | Test |
|---|---|---|
| A plain `http` endpoint of another machine | The settings stop the start, and the store given one raises `ValueError` | `unit/test_files_s3.py`: `test_the_store_sends_nothing_in_the_clear_to_another_machine` |
| Too large a file | Refused at declaration, before a byte is sent | panel: "refuses a file that is too large before anything of it is sent"; `unit/test_files_domain.py`: `test_an_empty_or_too_large_file_is_refused` |
| The quota, or the 50 uploads under way | The page shows the API's message for that file, and goes on with the rest | panel: "says for each file what the API refused it for"; `integration/test_files_api.py`: `test_an_owner_over_the_quota_is_refused`, `test_a_user_has_at_most_fifty_uploads_under_way` |
| An upload refused because the session ended | The row says to sign in again, with the link there | panel: "has the way to sign in beside a file refused because the session ended" |
| Uploads declared and never sent | They count toward the 50 only while their address takes bytes, so an expired one makes room | `integration/test_files_api.py`: `test_an_upload_whose_address_expired_is_no_longer_under_way` |
| Files declared and deleted over and over | At most 500 declarations a user a day, so the bytes their addresses take are bounded | `integration/test_files_api.py`: `test_a_user_declares_at_most_the_days_number_of_uploads` |
| A key on AWS without `s3:ListBucket` | The check of the store says which permission is missing, and a missing object is never taken for gone | `unit/test_files_probe.py`: `test_a_key_without_list_bucket_is_told_so`; `integration/test_files_api.py`: `test_a_key_without_list_bucket_is_named_and_nothing_is_taken_for_gone` |
| Two declarations at once taking the last of the quota | Only one gets it | `integration/test_files_api.py`: `test_two_declarations_at_once_cannot_both_take_the_last_of_it` |
| The same file twice | Not added while it is uploading; added again once it failed or is done | queue: "does not add the same file twice, and adds it again once it has failed or is done"; panel: "does not take the same file twice" |
| An empty file | Not added | queue: "does not add a file that is empty" |
| A text file with a stray byte, or a last character cut off | Read as UTF-8 with that byte shown as `�`; a file that mostly is not UTF-8 is read as Windows-1252, or as an HTML page declares | `unit/test_files_extraction.py`: `test_text_is_read_in_the_encoding_its_bytes_show` |
| A date, a time, a percentage or a price in a spreadsheet | Read as its sheet shows it, by the cell's style (`xl/styles.xml`, read within the same bounds); without a style to go by, the number as stored, a decimal to 15 digits | `unit/test_files_extraction.py`: `test_a_number_reads_as_its_sheet_shows_it`, `test_a_total_that_a_formula_worked_out_reads_as_it_is_meant`, `test_without_a_style_to_go_by_a_number_is_read_as_it_is`, `test_more_styles_than_a_workbook_has_are_not_kept_and_the_work_grows_with_the_text` |
| A drop of a folder, or of text | Said; the files beside a folder are taken | panel: "takes the files of a drop, and says that a folder in it cannot be uploaded" |
| No store (`FILES_MODE=disabled`) | The page says who sets what instead of offering an upload; what is stored stays listed, with its text and Delete; a file still to be read says that its text is read once files are on again, and the page does not ask about it | panel: "says so where files would be added", "keeps what is stored listed", "says of a file still to be read what would get it read"; `integration/test_files_api.py`: `test_disabled_refuses_what_needs_the_store_and_keeps_the_rest` |
| A file dropped outside the zone | The browser does not open it in the page's place | panel: "keeps a file dropped beside the zone from being opened in the page's place" |
| The connection lost in the middle | The row and its address stay; Retry sends again | panel: "keeps an upload whose connection was lost in the middle, to retry it" |
| An address expired before the upload began | A new one is asked for | panel: "asks for a new address when the one it got had expired before the upload began" |
| An upload that stops moving | Given up after 60 s without progress | upload: "gives up an upload that stops moving, and keeps one that does not" |
| A cancelled upload | Aborted, and its row deleted | panel: "cancels an upload, deletes its row, and leaves focus on the page's controls" |
| Leaving the page during an upload | Asked first, for a reload, a close or a link inside the app; after the page is gone, no more requests | panel: "asks before a reload or a close, and only while something is being uploaded", "asks before a link to another page of the app, and stays when told to", "stops the uploads once the page is gone, and asks the API for nothing more" |
| A screen reader | Progress is announced at most every 5 seconds, an old percentage is not said again, a failure is read with the name of its file, and a further upload of one name says which it is | panel: "tells a screen reader how far the uploads are, every few seconds at most", "does not repeat an old percentage when a failed upload is tried again", "says for each file what the API refused it for", "says a second upload of one name differently, so that it is read too" |
| A declaration refused for what the file is (name, type, size) | No Retry: it would be refused again | panel: "offers no retry for a file the API will never take"; queue: "offers no retry for a declaration refused for what the file is" |
| Several uploads that failed (the minute's limit, a lost network) | Retry all, three at once at most; nothing is retried by itself. When a file dropped again leaves one failure, the keyboard goes to its Retry | panel: "offers to retry everything once two or more uploads can be tried again", "keeps the keyboard's place when a dropped file leaves only one upload to try again"; queue: "retries everything that can be tried again, three at once at most, and no more" |
| Removed after a completion that failed | The server may have the file, so its row is listed, where it can be deleted | panel: "lists the file that a removed upload may have left behind, and says so", "lists it as it was declared when it cannot be looked up, so that it can be deleted", "lists nothing when there is no such file" |
| The store is slow or busy (408, 429) | Said as it is; the address is kept for Retry | upload: "does not say the address expired after a %i, which keeps it" |
| A switch of organization or user during uploads | They are aborted, nothing more is asked, and no name of the previous one stays | panel: "stops the uploads and shows no name of theirs after a switch of %s" |
| A reading that failed once and waits for its retry | Ten minutes after the file was added, its row says that it is taking longer than usual and that nothing has to be done | panel: "says, ten minutes after it was added, that it takes longer than usual and needs nothing done" |
| Two files of one name | Buttons are described by the size; the question before a deletion gives size and date | panel: "tells two files of one name apart, by their size on the buttons and in the question" |
| A file name that is markup | Shown as text | panel: "names a file as text, never as markup" |
| A name that is a path, has control or reordering characters, or shows nothing (a combining mark alone, the blank braille pattern) | Refused | `unit/test_files_domain.py`: `test_a_name_that_could_mislead_or_escape_is_refused` |
| A page, a sheet or a whole document of which nothing can be seen (joiners, accents with no letter, the blank braille pattern) | The page or sheet is no part and counts no characters; a file of nothing else is `unsupported` with `no_text`, as a scanned PDF is where nothing reads scans | `unit/test_files_extraction.py`: `test_a_text_of_which_nothing_is_seen_is_unsupported`, `test_a_part_of_which_nothing_is_seen_is_not_kept_or_counted` |
| An upload address still valid after completion | Cannot change the file | `integration/test_files_api.py`: `test_an_upload_address_that_is_still_valid_cannot_change_a_completed_file` |
| A file, or a list of files, longer than one result of the assistant's tools | `read_file` gives a portion of at most 18,000 characters as JSON, never cutting a letter from its marks, and says where to go on in `next_part` and `next_character`; `list_files` lists the newest that fit and says `has_more` | `integration/test_files_model_tools.py`: `test_a_file_is_read_to_its_end_with_nothing_skipped_and_nothing_twice`, `test_what_the_tools_return_is_never_more_than_the_assistant_keeps` | <!-- pack:assistant -->
| The object replaced between the check and the copy | Not taken | `integration/test_files_api.py`: `test_an_object_replaced_between_the_check_and_the_copy_is_not_taken` |
| Completing twice | One completion | `integration/test_files_api.py`: `test_completing_twice_is_one_completion` |
| A hostile document: a bomb, entity expansion, a macro | `unsupported` or `failed` with a code, within the bounds | `unit/test_files_extraction.py`: `test_a_zip_bomb_stops_at_the_decompression_bound`, `test_xml_with_a_document_type_or_entities_is_refused`, `test_a_macro_document_is_unsupported` |
| A ZIP that says it is an EPUB or OpenDocument file and also holds Word parts | The `mimetype` entry decides; a `vbaProject.bin` anywhere in a ZIP makes it `macros`, whatever the entry says | `unit/test_files_formats.py`: `test_a_zip_with_an_epub_mimetype_and_office_parts_is_an_epub`, `test_a_zip_of_another_mimetype_is_read_as_the_office_document_it_holds`, `test_a_package_with_office_macros_is_refused_whatever_its_mimetype_says` |
| An EPUB chapter's `<title>`, CDATA sections, prefixed names and ruby | The title is no words of the book (a page of pictures has none); CDATA reads as its text, a prefixed name as its local name; the readings over words are left out | `unit/test_files_formats.py`: `test_the_title_of_a_document_of_a_book_is_no_part_of_its_words`, `test_a_chapter_is_read_as_the_xhtml_it_is`, `test_a_heading_of_a_book_is_read_without_the_readings_over_it` |
| An EPUB that encrypts anything but its fonts (DRM) | `unsupported` with `encrypted`; obfuscated fonts are no obstacle | `unit/test_files_formats.py`: `test_a_book_that_encrypts_anything_but_its_fonts_is_encrypted`, `test_encrypted_data_that_names_no_file_is_encrypted` |
| An EPUB whose spine names a file that is not there or leads out of the book, or one file twice | `failed` with `damaged`; a file is read once | `unit/test_files_formats.py`: `test_a_spine_that_names_a_file_the_book_does_not_hold_is_damaged`, `test_the_same_document_named_twice_is_read_once` |
| An EPUB of more than 2,000 chapters, a manifest longer than any archive holds, a chain of stand-ins that goes on or round | `too_large`; a chain is followed 32 items | `unit/test_files_formats.py`: `test_a_book_of_more_chapters_than_any_has_is_too_large`, `test_a_manifest_that_lists_more_than_an_archive_can_hold_is_too_large`, `test_a_long_chain_of_fallbacks_is_followed_only_so_far`, `test_a_fallback_chain_that_goes_round_ends` |
| An OpenDocument file with a password or with macros, and one written as a single XML file (`.fodt`) | `encrypted`, `macros`; a single XML file declared as itself is refused at `POST /files`, and sent as `application/octet-stream` it is `unsupported_type` | `unit/test_files_formats.py`: `test_an_opendocument_file_with_a_password_is_encrypted`, `test_an_opendocument_file_with_macros_is_unsupported`, `test_a_flat_opendocument_file_is_unsupported`, `test_what_is_not_read_is_refused_under_its_own_type_and_unsupported_under_none` |
| A sheet with rows or cells repeated by the million | Read as often as they are shown, and counted before they are made | `unit/test_files_formats.py`: `test_repeated_cells_and_rows_are_read_as_often_as_they_are_shown`, `test_repeats_past_the_character_bound_stop_early` |
| RTF with binary data, a code page Python does not have, a group that never closes, a megabyte of braces | The data is passed over; read as Windows-1252; `damaged` | `unit/test_files_formats.py`: `test_binary_data_is_passed_over_as_it_is_written`, `test_bytes_are_read_in_the_code_page_of_the_document`, `test_a_group_that_never_closes_is_damaged` |
| An email with no body, only HTML, a charset that is wrong, headers folded over a thousand lines | Its headers; the HTML as text; read as UTF-8 or Windows-1252; on one line | `unit/test_files_formats.py`: `test_an_email_without_a_body_is_its_headers`, `test_the_body_is_the_plain_text_if_there_is_any_else_the_html`, `test_a_body_is_read_in_the_charset_that_is_named_when_it_can_be`, `test_a_header_folded_over_a_thousand_lines_is_read_in_one_line`, `test_the_title_of_an_html_body_is_no_part_of_it` |
| A charset, named in a header or in markup, that is none (`unicode_escape`, `punycode`), a parameter written in both forms of RFC 2231, a transfer encoding with white space after it | The charset is not used; the parameter is passed over, and the rest is read; the body is decoded | `unit/test_files_formats.py`: `test_a_charset_named_in_markup_is_one_that_reads_text`, `test_a_parameter_written_in_both_forms_of_rfc_2231_is_passed_over`, `test_a_header_value_is_kept_without_the_white_space_around_it` |
| An email with attachments, one of them an email | Named, never read; an email within an email is read, to 5 deep | `unit/test_files_formats.py`: `test_attachments_are_named_and_never_read`, `test_an_email_that_is_attached_is_named_and_not_read`, `test_messages_inside_messages_are_read_to_a_bound` |
| An encrypted email (PGP/MIME, S/MIME), a clear-signed one (`multipart/signed`), and one signed opaquely (`application/pkcs7-mime`, `smime-type=signed-data`) | `encrypted`; read; its headers and the name of the signed part, since the words are inside the signature | `unit/test_files_formats.py`: `test_an_encrypted_email_is_encrypted_and_a_signed_one_is_read`, `test_a_message_signed_with_its_words_inside_the_signature_is_named_and_not_read` |
| A file made to take work out of proportion to its size | Read in time that grows with it. In HTML (files, EPUB chapters, email bodies), tags and comments that never end take time that grows with the square on older 3.12 releases (3.12.7 measured; 3.12.13 and 3.12.16 are linear), up to the time bound (`too_slow`) | `unit/test_files_formats.py`: `test_an_encryption_file_nested_on_itself_is_looked_at_once`, `test_a_body_under_many_alternatives_is_looked_at_once`, `test_a_file_has_only_so_many_charsets_looked_up`, `test_a_number_that_names_no_code_page_is_not_looked_up` |
| A PDF whose character map is built to take memory | `too_large`. pypdf counts a map's entries before it splits a line (7.2) or cuts the map at every `<` (7.3.1) | `unit/test_files_extraction.py`: `test_a_line_of_millions_in_a_character_map_is_not_split_whole`, `test_a_character_map_is_counted_before_it_is_cut` |
| A PDF over 75 MB with a broken cross-reference table | `failed`: pypdf repairs a table only up to 75 MB, so the file is damaged or too large, by how its table is broken. Only `FILES_MAX_BYTES` above 75,000,000 lets such a file in | `unit/test_files_extraction.py`: `test_a_pdf_without_its_table_is_repaired_only_up_to_75_mb` |
| Memory that runs out while a file is read, also where a library catches it and goes on | `too_large`, never read with a part missing. On Linux so is a reading that came within 4 MiB of its memory limit, whether or not anything said so | `unit/test_files_extractor.py`: `test_memory_that_runs_out_and_is_caught_is_still_too_large`; on Linux `test_a_file_that_takes_more_memory_than_the_child_may_use_is_too_large` and `test_a_reading_that_came_to_the_memory_limit_is_too_large_though_nothing_was_raised` |
| No process can read a file | Retried, then `processing_failed`; the file stays | `integration/test_files_api.py`: `test_where_no_child_can_be_started_the_file_waits_and_is_then_marked_failed` |
| The store is down | A completion answers `503`; reading and deleting are retried | `integration/test_files_api.py`: `test_a_store_that_fails_leaves_the_upload_to_be_completed_again`, `test_a_deletion_while_the_store_is_down_is_retried_soon` |
| A `404` that names no missing object (an endpoint with the wrong path, a proxy) | Refused, never taken for gone: a deletion stays queued and is tried again | `unit/test_files_s3.py`: `test_a_404_that_names_no_missing_key_is_not_taken_for_gone` |
| Another user's or organization's file | `404`, and no row is visible to the database role | `integration/test_files_api.py`: `test_one_owners_files_are_not_found_by_another`; `integration/test_files_rls.py`: `test_a_request_reads_its_own_owners_files_and_text_only` |
| A download | An attachment with a safe name; the page follows only `http(s)` addresses | `unit/test_files_s3.py`: `test_a_download_address_downloads_and_never_displays`; panel: "follows no address that is not a web one" |
| A download address that arrives after the page was left, another workspace chosen, or a sign-out | No download starts | panel: "starts no download whose address arrives after %s" |
| A store that ignores what a download address asks | The object itself says `attachment`; the check of the store fails where a download is not one | `unit/test_files_s3.py`: `test_the_kept_copy_is_a_download_even_where_an_address_cannot_say_so`; `unit/test_files_probe.py`: `test_a_download_that_is_not_an_attachment_fails_the_check` |
| Names, addresses or contents in logs | In none | `integration/test_files_api.py`: `test_names_addresses_and_contents_stay_out_of_the_logs` |
| A file that cannot be read, also one the sweep marks | Its uploader is told why, in the page's words; a file that is read tells nobody | `integration/test_files_notices.py`: `test_an_unsupported_file_tells_its_uploader_the_reason_and_links_to_the_page`, `test_a_processing_the_sweep_marks_failed_tells_the_uploader`, `test_a_file_that_is_read_tells_nobody`; `unit/test_files_notice_words.py`: `test_a_notice_says_why_in_the_words_of_the_page` |
| Deleted before its notice, or its uploader's account deleted | Nobody is told, and nothing fails | `integration/test_files_notices.py`: `test_a_file_deleted_before_its_notice_is_told_of_nothing`, `test_a_file_whose_uploaders_account_is_deleted_tells_nobody`, `test_a_file_deleted_with_its_account_tells_nobody_and_raises_nothing` |
| The uploader left the organization | Not told about its file, and nothing fails; the notice handled twice is one | `integration/test_files_notifications.py`: `test_an_uploader_who_is_no_longer_there_is_told_nothing_and_nothing_fails`, `test_the_notice_run_twice_is_one_notification` | <!-- pack:notifications -->
| A name longer than a notice has room for, or with characters that reorder text | On one line, without them, cut so that the reason still shows | `integration/test_files_notices.py`: `test_a_name_is_shown_on_one_line_without_hidden_characters_and_leaves_room_for_the_reason` |

## Extend it

- **Another store:** any S3-compatible one needs no code. A different kind: a class with the methods of `FileStore` (`ports.py`), a mode or a provider setting in `settings.py`, and a branch in `_store` in `module.py`, where `describe` and the closing at shutdown know the S3 store alone. The browser sends to it with a `PUT` and the headers `upload_url` gives (`UploadTarget` in `routes.py`); name its origin in `NEXT_PUBLIC_FILES_ORIGIN`.
- **Another file type:** its declared type in `DECLARED_TYPES` (`domain.py`), a reader in `adapters/extraction/` and its branch in `extract` (that folder's `__init__.py`), which chooses by the file's bytes, not by the declared type (an email, which has none that say what it is, is the exception), with hostile-file tests. A browser names some files by another type than the API knows: `declaredType` in the web's `features/files/upload-queue.ts`.
- **Another limit:** a setting in `settings.py` with its line in `.env.example`, passed to `FileLimits` in `module.py`, and the check in `service.py` before the address is signed.
- **Using files elsewhere:** subscribe to `FileReady` and read with `FileService.read_text` in your handler.

## Limits and cost

The defaults bound one file to 20 MB, one owner to 1 GB, and one user to 50 uploads under way in each space (their own, and each organization) and 500 declarations a day over all of them. An address takes its bytes even when its file was deleted before they arrived, and those count in no quota until `sweep-files` removes them: at most 500 times `FILES_MAX_BYTES` for each person and day. The store charges for storage, requests and downloads: watch it and set the provider's alerts. Reading text costs CPU and memory on the API's instances: one child process for each file, and an instance reads up to five at once (the four places for slow events, and one more in a drain). On Linux each gets at most 320 MiB of address space, and a file that needs more is `too_large`.

## What it does not do

- It does not scan files for malware.
- It does not write a spreadsheet's currency signs and thousands separators, and does not round a number to the decimals its format shows: `$1,234.50` reads as `1234.5`. A CSV file is read as it is written.
- The child process that reads a file bounds time and memory and gets no secret in its environment, but it is **not a sandbox**: it runs as the same user as the API.
- A `POST /files` answered again from the idempotency store does not sign a new address: it can have expired, and the client then asks for a new upload, as the page does.
- Deleting an account in Clerk only marks the user deleted, as for projects (DEC-004): their files, texts and objects stay until an operator erases the row.
- It does not preview files (no images, no PDF viewer), and its readers read no text of a scan or a picture.
  [Reading scans](ocr.md) does that, where it is on. <!-- pack:ocr -->
- It does not read the older binary formats (`.doc`, `.xls`, `.ppt`), OpenDocument drawings, templates and single XML files (`.fodt`), or Outlook's `.msg`: declared as itself, such a file is refused at `POST /files` (400); sent as `application/octet-stream` (or as `application/vnd.ms-excel`, as Windows calls a `.xls`), it ends `unsupported` with `unsupported_type`. It does not read an email's attachments (upload each as a file of its own), the pictures and drawings of an EPUB, or the headers, footers and comments of a document.
- A chapter of an EPUB is labelled by its first heading (`h1` to `h6`), else `Chapter N`: the book's table of contents is not read, so a book whose titles are styled paragraphs (LibreOffice's export is one) gets numbers.
- It does not resume an upload after the page is closed, and does not split a large file into parts.
- The page warns before leaving during an upload, but not before the browser's Back button or a switch of organization.
- The API does not tell the page the size limit, so a file that is too large is refused when it is declared, not when it is chosen.

## Evidence

On 2026-12-22, on one machine: the API's tests and the web app's tests of the feature (`local`; the S3 adapter `mocked`, against a loopback stub that checks its signatures and AWS's published examples). The notice of a file that cannot be read: `local`, with the port stood in for in `test_files_notices.py`. The page was exercised in a browser against the mock store (`local`). On 2026-12-25 the readers of EPUB, OpenDocument, RTF and email were tested with documents the tests make (`local`), and tried once on files written on one machine by LibreOffice 26.8 (ODT, ODS, ODP, RTF, EPUB), by macOS's `textutil` (ODT, RTF) and by Python's `email` package (`.eml`); no file from Microsoft Office, an e-book shop or a mail program was read (`NOT RUN`). **No store was called** (a live check is `NOT RUN`): AWS, R2, Supabase Storage and MinIO are **NOT VERIFIED**, their CORS rules included.
