# Features

What this code can already do. Each row is finished work: its rules, API, page, settings, tests and documentation. Apart from Clerk, no account of a provider is needed to try one: what calls a provider uses its mock, or is off, until you set its mode.

| Feature | Where | In the app | Reach it from code | Guide |
|---|---|---|---|---|
| Sign-in, organizations and roles, with Clerk | core | `/sign-in`, `/sign-up`, the header | `AuthDeps` and `TenantContext` in a route, `authorize()` in a use case | [Clerk](../integrations.md#clerk), [Request lifecycle](../architecture.md#request-lifecycle) |
| Data that belongs to a user or an organization, isolated by the database too | core | `/dashboard`: projects, the example | `pnpm new:module <name>` generates the API, the migration, the page and their tests | [Adding a feature](../architecture.md#adding-a-feature) |
| Work after a request, retried until it succeeds | core | | `tx.record(event)` and a `Subscription` in the module's `Contribution` (`slow=True` for one that waits for someone else or works for seconds) | [Domain events and the outbox](../architecture.md#domain-events-and-the-outbox) |
| Scheduled jobs | core | | a `Job` in the module's `Contribution` | [Jobs](../architecture.md#jobs) |
| Rate limits, daily budgets, creates that can be repeated safely | core | | `kernel.rate_limiter.hit(...)`, `kernel.limit_writes(auth)`, `kernel.idempotent_creates` | [API conventions](../architecture.md#api-conventions) |
| Requests to an address that a user, a model or a document named, kept off your own network | core | | `PublicHttp(user_agent).get(url, ...)` | [Requesting an address somebody else named](../architecture.md#requesting-an-address-somebody-else-named) |
| A page that shows every integration's state and tests it live | core | `/integrations` | an `IntegrationProbe` in the module's `Contribution` | [Checking an integration](../integrations.md#checking-an-integration) |
| Subscriptions, a customer portal and a paywall, with Stripe | pack `stripe` | `/billing`, `/pro` | `BillingService.require_feature(ctx, feature)`, `<Paywall>` | [Stripe](../integrations.md#stripe) | <!-- pack:stripe -->
| Error monitoring, with Sentry | pack `sentry` | | the `ErrorReporter` port, `reportError()` | [Sentry](../integrations.md#sentry) | <!-- pack:sentry -->
| Product analytics, with PostHog | pack `posthog` | | the `Analytics` port, `track()` | [PostHog](../integrations.md#posthog) | <!-- pack:posthog -->
| Transactional email, with Resend | pack `resend` | | `EmailService.send(message, idempotency_key=...)` | [Resend](../integrations.md#resend) | <!-- pack:resend -->
| Language models: chat with tools and structured output, embeddings, a token budget per day | pack `llm` | the check card on `/dashboard`; `UsagePanel` for your page | `LanguageModelService` and `EmbeddingService` (`app.modules.llm.api`) | [Language models](llm.md) | <!-- pack:llm -->
| A knowledge base: documents in, passages and cited answers out, on PostgreSQL with pgvector | pack `rag` | `/knowledge` | `KnowledgeService.search(ctx, query)`, `.answer(ctx, question)` | [A knowledge base](rag.md) | <!-- pack:rag -->
| Web search, with Tavily, Brave or Exa | pack `websearch` | `/web-search`, `POST /api/v1/websearch` | `WebSearchService.search(ctx, WebSearch(query=...))` | [Web search](websearch.md) | <!-- pack:websearch -->
| A web page a user names, as Markdown, and the pages of a site, with `direct` fetching or Firecrawl | pack `scrape` | `/scrape` | `ScrapeService.read(ctx, url)` | [Reading web pages](scrape.md) | <!-- pack:scrape -->
| File uploads to an S3-compatible store, and each file's text | pack `files` | `/files`, `POST /api/v1/files` | `FileService.read_text(file_id)`, the events `FileReady`, `FileFailed` and `FileDeleted` | [Files](files.md) | <!-- pack:files -->
| Read-only access for AI agents outside the app, over MCP | pack `mcp` | `POST /api/v1/mcp` | an `AgentTool` in the module's `Contribution` | [MCP clients](../integrations.md#mcp-clients-optional) | <!-- pack:mcp -->
| A chat that answers from what the user may read, with read-only tools, as the answer is written | pack `assistant` | `/assistant`, `/api/v1/assistant/conversations` | `RunService.prepare` and `events`; a `ModelTool` in the module's `Contribution` | [Assistant](assistant.md) | <!-- pack:assistant -->
| Notifications inside the app: a bell, a list, read and unread, preferences | pack `notifications` | the header bell, `/notifications` | `kernel.notifier.notify(Notice(...))` from a handler or a job | [Notifications](notifications.md) | <!-- pack:notifications -->
| Your app's events sent to your customers' servers, signed as Standard Webhooks describes | pack `outgoing-webhooks` | `/webhooks` | `Contribution.public_events` | [Outgoing webhooks](outgoing-webhooks.md) | <!-- pack:outgoing-webhooks -->

A **core** feature is in every app. A **pack** can be left out, and its lines in shared files carry its marker, `pack:<name>`, so `git grep -n "pack:<name>"` shows all of it that is not in files of its own ([Packs](../architecture.md#packs)).

<!-- pack:template:start -->
## Combine features

Asked for a product that needs more than one of them, such as a chat with your documents? [The recipes](recipes.md) say which to keep, what already works together, what is left to write and how to test it; [one worked example](worked-example.md) has all its code.
<!-- pack:template:end -->

<!-- pack:template:start -->
## Take a feature

You are asked to "build <feature>" with this repository as the reference. Take the first way that fits:

1. **A new app.** Keep the features you want when you create it; what they need comes with them:

   ```bash
   git clone <this repository> your-product && cd your-product
   pnpm init-template --name "Your Product" --slug your-product --with <names>
   ```

   The command removes every trace of the rest. The full command, and what comes after it: [README.md](../../README.md#quick-start).

2. **An app that was made from this template.** The app has the template's code as it was then, and a newer feature may need what the core has gained since: copied file by file, it may not even import. Bring the template's newer state in with one merge instead, which keeps what the app did since.

   Work in the app's folder, with everything committed. `../template` is an up-to-date clone of this repository (`git clone <repository-url> ../template`), and `../update` a second one that you delete afterwards. You need what the [quick start](../../README.md#quick-start) needs. Run `pnpm verify` before you start and keep its table: what fails then is not the merge's doing.

   **a. What the app is, and `<first>`.** `AGENTS.md`, "Integrations in this app", names the features the app has (the line `<!-- packs: ... -->`) and the template commit it was made from. `<first>` is the commit whose code the template and the app have in common.

   ```bash
   git switch -c take-update
   sed -n '/<!-- packs:/,/<!-- packs:end -->/p' AGENTS.md
   git log -1 --grep='^The template at ' --format=%h
   ```

   An `AGENTS.md` without that section belongs to an app older than the choice of integrations: these steps do not cover it, so ask your owner. If the last command prints a commit, you have done this before, and that is `<first>`: the second parent of your last such merge. If it prints nothing, `<first>` is the commit that holds the app as `init-template` left it:

   ```bash
   git log -G'^<!-- packs: ' --reverse --format=%h -- AGENTS.md | head -1
   git show --format= --name-only --diff-filter=A <first>
   ```

   The second command prints `dev-docs/evidence/README.md` or nothing. If it prints more, or you committed anything of your own together with what `init-template` wrote, do *Without such a commit* (below) first: the merge takes all that `<first>` holds for the template's, and silently removes or reverts it.

   **b. The template as the app would be made now.** Run `init-template` with the options of the first time, read from `<first>`, and name the features the app has and the new ones. Leave `--with` out and every feature comes in.

   ```bash
   git show <first>:apps/api/app/bootstrap.py | grep '^API_TITLE'   # --name, without the " API"
   git show <first>:package.json | grep -m1 '"name"'                # --slug
   git show <first>:SECURITY.md | grep 'privately to'               # --security-contact
   git show <first>:CODE_OF_CONDUCT.md | grep 'maintainers at'      # --conduct-contact
   git show <first>:.github/CODEOWNERS | grep -m1 '^/'              # --code-owners: what follows the path
   git show <first>:docker-compose.yml | grep ':5432'               # --db-port: the number before :5432
   git clone -q ../template ../update && cd ../update
   pnpm init-template --name "Your Product" --slug your-product \
     --security-contact security@your-product.example \
     --conduct-contact conduct@your-product.example \
     --code-owners "@your-org/your-team" --db-port 54329 \
     --with <the features the app has>,<the new ones>
   git add -A && git commit -qm "The template at $(git rev-parse --short HEAD), for this app"
   cd -
   ```

   If `git cat-file -e <first>:scripts/check-packs.mjs` succeeds, the app kept the template's material: add `--keep-template-material`.

   **c. Merge.**

   ```bash
   git fetch -q ../update HEAD
   git merge --no-ff --no-commit "$(git commit-tree 'FETCH_HEAD^{tree}' -p <first> -m "$(git log -1 --format=%s FETCH_HEAD)")"
   ```

   The commit that `git commit-tree` makes is the newer app without your work, as a child of `<first>`, so Git merges what you did since with what the template did since. A conflict is a place where both wrote (`git status` lists them):

   | Conflict in | What to do |
   |---|---|
   | `packages/contracts/openapi.json`, `apps/web/src/lib/api/schema.d.ts` | Both are generated: `git checkout --theirs <file>`. Step d writes them anew |
   | `apps/api/uv.lock`, `pnpm-lock.yaml` | `git checkout --theirs <file>`. Step d adds your own packages to it |
   | `package.json`, `apps/web/package.json`, `apps/api/pyproject.toml` | By hand: keep both sides' entries, and where both changed one version, the higher |
   | A list that both added to, such as `apps/api/app/bootstrap.py` or `apps/web/src/lib/api/client.ts` | Keep both sides' lines. Step d formats; `(cd apps/api && uv run ruff check --fix app tests)` sorts the imports |
   | The record in `AGENTS.md`, between the `packs` lines (after *Without such a commit*) | Take the other side's lines |
   | A text or a page you wrote where the template wrote too, such as the README; a file you deleted | Keep your words and add the other side's about the new features; delete a deleted file again (`git rm <file>`) |

   `git add` each file you resolved.

   **d. Bring it in line.**

   ```bash
   pnpm install && pnpm api:lock && pnpm bootstrap && pnpm format && pnpm contracts
   git show HEAD:apps/api/app/kernel/http/app.py | grep '^API_VERSION'
   grep '^API_VERSION' apps/api/app/kernel/http/app.py
   git add -A
   ```

   If yours was the higher of the two versions, put it back and run `pnpm contracts` again: a client must never see the version go down.

   **e. Number the new migrations after yours.** A database refuses a file numbered before one it has applied, and the template's are numbered by the day they were written.

   ```bash
   git ls-tree --name-only HEAD supabase/migrations/ | tail -1             # your app's latest
   git diff --cached --name-only --diff-filter=A -- supabase/migrations    # what came with the merge
   ```

   If one that came has a lower number than your latest, give all that came later numbers, in their order, before any database applies one of them. Their names also stand in `scripts/lib/packs.mjs` and in the features' guides, which change with them:

   ```bash
   last=$(git ls-tree --name-only HEAD supabase/migrations/ | tail -1 | sed 's:.*/::; s:_.*::')
   next=$(date -u +%Y%m%d%H%M%S); [ "$next" -gt "$last" ] || next=$((last + 1))
   for file in $(git diff --cached --name-only --diff-filter=A -- supabase/migrations); do
     old=$(basename "$file" | cut -d_ -f1)
     git mv "$file" "supabase/migrations/${next}_$(basename "$file" | cut -d_ -f2-)"
     git grep -l "$old" -- . ':!dev-docs' | xargs perl -pi -e "s/$old/$next/g"
     next=$((next + 1))
   done
   git add -A
   ```

   Your own machine may not show the problem: where `docker-compose.yml` changed the database's image and volume, as pgvector did, `pnpm db:up` starts an empty database, which takes any order. The old volume stays, with its rows (`docker volume ls`). A database that holds your data is not empty.

   **f. Check, then commit.**

   ```bash
   git diff --cached --name-only --diff-filter=D   # what the merge removes: none of it may be yours
   pnpm db:up && pnpm db:migrate
   pnpm check:setup
   pnpm verify
   git commit --no-edit
   ```

   What fails here and did not fail before is for you to fix before the commit: your own code and the newer template meet for the first time. Until that commit, `git merge --abort` gives you the app back as it was. Merge the branch `take-update` with a merge commit: a squash or a rebase loses the tie to the template, and the next time you are without such a commit.

   **Before you deploy.** New settings stand in `.env.example`; your `.env` was not touched. On your machine their defaults are mocks, which need no key. A deployment needs each new `*_MODE` set to `live` or `disabled` (production refuses the default, `mock`), what [deployment.md](../deployment.md) lists for the new features, and its database migrated. That is your owner's step; `pnpm db:migrate --plan --allow-remote` against that database says beforehand what would be refused.

   **The next feature, or the template's next fixes,** come the same way, from step a: `git -C ../template pull` first, a new `../update`, and another name for the branch if `take-update` is still there.

   **Without such a commit** (your own work was committed with what `init-template` wrote, or the history was squashed): make one from the template and tie it in. No file of yours changes.

   First find the template's commit: the one `AGENTS.md` names. If `git -C ../template cat-file -e '<that commit>^{commit}'` fails (GitHub's "Use this template" records the app's own first commit), take the template's commit with the same files (no commit named, or none found: ask your owner which it was):

   ```bash
   git -C ../template log --format='%h %T' | grep "$(git rev-parse '<that commit>^{tree}')"
   ```

   Then run `init-template` there with the options of step b, read from your files as they are, and name in `--with` the features the app has, without the new ones:

   ```bash
   git clone -q ../template ../base && cd ../base
   git checkout -q <the template's commit>
   pnpm init-template <the options of step b> --with <the features the app has>
   git add -A && git commit -qm "The template at $(git rev-parse --short HEAD), as this app was made"
   cd -
   git fetch -q ../base HEAD
   git merge -q -s ours --allow-unrelated-histories -m "Tie in the template as this app was made" FETCH_HEAD
   ```

   `<first>` is now what step a's `git log -1 --grep` prints. `git diff --stat <first> HEAD` lists what you changed since the app was made; the record in `AGENTS.md`, lockfiles and generated files may differ too. If it lists other files you never touched, that was not the commit the app was made from, and the merge would drop files without a conflict: take the tie back with `git reset --keep HEAD^1` and ask your owner. Delete `../base` and go on with step b.

   **Copying by hand** fits an app whose core is at the same commit as `../template` (its record names what `git -C ../template rev-parse HEAD` prints), and shows what a feature consists of. In `../template`:

   ```bash
   pnpm --silent pack:show <name> --summary   # what to copy, and which lines of shared files to merge
   pnpm --silent pack:show <name> <path>      # one shared file's regions, with their text
   ```

   Add `--json` for data. Copy the files, merge the regions and entries, then run `pnpm install`, `pnpm api:lock`, `pnpm contracts` and `pnpm verify`.

3. **Any other codebase**, with Python 3.12 or newer (tested with 3.12). Read the feature's guide in this folder. Its section *Take it elsewhere* has one block marked `take`: the files to copy as they are, the tests that run there with them, and the packages both need. Tables after it name what you write yourself. A test of this repository holds every such block to what its files import. These commands copy a block's files from a clone of this repository:

   ```bash
   take() {  # take <api|web> <your folder>
     awk -v part="apps/$1/" '/^```take$/{on=1;next} /^```$/{on=0} on && index($0,"  " part)==1 {print substr($0,length(part)+3)}' \
       "<clone>/docs/features/<name>.md" |
       while IFS= read -r file; do
         if [ -e "$2/$file" ]; then
           cmp -s "<clone>/apps/$1/$file" "$2/$file" || echo "yours is left, compare it: $file"
         else
           mkdir -p "$2/$(dirname "$file")" && cp "<clone>/apps/$1/$file" "$2/$file"
         fi
       done
   }
   take api "<your-api>"   # the folder of your API, which holds app/
   take web "<your-web>"   # the folder of your web app, which holds src/; copies nothing if the block has no web files
   ```

   A file you already have at one of these paths is left as it is, and named: compare it with ours, since the copied code imports names from ours. Where a block says `needs:`, do the same with that guide first. Then install the packages, write what the tables name, and run `pytest tests/unit`. For the routes you write, the ranges of FastAPI and the rest that this repository is tested with are in [apps/api/pyproject.toml](../../apps/api/pyproject.toml).

   Two things come with the copy:

   - **The licence.** The code is under the Apache License 2.0 ([LICENSE](../../LICENSE)). Keep that text with your copy, keep the notices in the files, and say in a file you changed that you changed it.
   - **The package's name.** Every file imports `app.…`. Your project may have an `app` of its own: a package with a `kernel` or a `modules`, or a module `app.py`. Then give `take` an empty folder, rename there, and move the result into your project:

     ```bash
     cd "<the empty folder>" && mv app toolkit &&
       perl -pi -e 's/\bapp\.(kernel|modules)\b/toolkit.$1/g' $(grep -rlE 'app\.(kernel|modules)' . --include='*.py')
     ```

     The database's schema is also called `app`, and keeps its name.

Whichever way you take, keep what makes the feature safe: its limits, its row-level security, its checks of what comes from outside. The guide's *Edge cases handled* lists them, each with its test.

## Write a guide

A new feature's guide is `docs/features/<pack>.md`, written for a coding agent that has never seen this repository, with these sections: **What it does**; **Use it** (settings, HTTP, from another module, in the UI); **Take it elsewhere**; **How it works**; **Edge cases handled**, each with its test; **Extend it**; **Limits and cost**; **What it does not do**; **Evidence**. The pack owns the file, and adds its row to the table above. **Take it elsewhere** has one block marked `take`, with the headings `needs`, `files`, `tests`, `packages`, `web files`, `web tests` and `web packages`; `apps/api/tests/unit/test_feature_guides.py` says what it holds them to. How to make the pack: [Keeping the packs honest](../architecture.md#keeping-the-packs-honest).
<!-- pack:template:end -->

## What the template does around every feature

A feature's files rely on a few things that sit around them. An app made from this template has them; in any other codebase, add the ones it lacks. A guide says where its feature differs.

| What | Where it is here | In an app that lacks it |
|---|---|---|
| A request body is at most 1 MB (`MAX_REQUEST_BODY_BYTES`) | `kernel/http/body_limit.py` | Copy that file, with its test `tests/unit/test_body_size_limit.py` (starlette alone; the test, `pytest` and `anyio` too), and `app.add_middleware(BodySizeLimitMiddleware, max_bytes=1_000_000)` inside CORS. Or set a limit in your proxy: uvicorn has none. A field's own bound is checked only after the whole body is in memory |
| A refusal is answered with its status, code and message | `kernel/http/problem.py` | Add the two handlers below. Without the first, the routes you write answer `500` to every refusal a feature raises |
| A `422` says where and why, never a value that was sent | `kernel/http/problem.py` | Add the second handler below: FastAPI's own answer repeats the input |
| A request body refuses unknown fields and NUL characters, and loses the spaces around its text | `StrictInput` (`kernel/strict_input.py`), the base of the request models | Copy that file: it needs pydantic alone |
| Slow work runs on threads of each feature's own, and past their number the caller gets `429` | `OwnThreads` (`kernel/http/own_threads.py`) | Copy that file (with `kernel/errors.py`; it needs `anyio`). Without it a slow provider takes every request thread |
| `httpx` and `httpcore` write warnings only | `configure_logging` (`kernel/infrastructure/observability.py`) | `logging.getLogger(name).setLevel(logging.WARNING)` for both. Below that they write the address or the host of each request, which can be one a person typed |
| A provider's `mock` and `sandbox` modes are refused in production, and `live` outside it | `mode_problems` (`kernel/infrastructure/config.py`) | Refuse to start. A mock in production answers real people with made-up data |
| No secret of the server is in the browser's bundle | Only `NEXT_PUBLIC_*` variables are built into it; `scripts/check-bundle-secrets.mjs` searches the bundle for the values of the secrets it names, so add a new one there, and for the shapes of providers' keys | Give no secret a name that starts with `NEXT_PUBLIC_`, and read it in server code only |
| A user's writes are bounded per minute | `kernel.limit_writes(auth)` on a router (`WRITES_PER_USER_PER_MINUTE`) | Limit `POST`, `PUT`, `PATCH` and `DELETE` per user |
| Every query made for a user names its owner, and the database enforces that too | A `TenantContext` in every such call; row-level security, forced, on every table of a user or an organization | Keep both the owner in the `WHERE` and the policy: the policy is what holds when a query forgets |

The two handlers, for an app that has none:

```python errors
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.kernel.errors import DomainError, RateLimitedError


def answer_errors(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    def refused(request: Request, error: DomainError) -> JSONResponse:
        headers = {"Retry-After": str(error.retry_after_seconds)} if isinstance(error, RateLimitedError) else {}
        body = {"code": error.code, "detail": error.public_message}
        return JSONResponse(body, status_code=error.status, headers=headers)

    @app.exception_handler(RequestValidationError)
    def invalid(request: Request, error: RequestValidationError) -> JSONResponse:
        # Where and why, never a value that was sent.
        found = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in error.errors()[:20]]
        return JSONResponse({"code": "VALIDATION_FAILED", "errors": found}, status_code=422)
```
