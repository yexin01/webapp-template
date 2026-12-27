# Features

What this code can already do. Each row is finished work: its rules, API, page, settings, tests and documentation. Apart from Clerk, no account of a provider is needed to try one: what calls a provider uses its mock, or is off, until you set its mode.
To see them all in a browser first, signed in and with sample data, run `pnpm demo` in a clone of the template ([the demo](../../tools/demo/README.md)). <!-- pack:template -->

| Feature | Where | In the app | Reach it from code | Guide |
|---|---|---|---|---|
| Sign-in, organizations and roles, with Clerk | core | `/sign-in`, `/sign-up`, the header | `AuthDeps` and `TenantContext` in a route, `authorize()` in a use case | [Clerk](../integrations.md#clerk), [Request lifecycle](../architecture.md#request-lifecycle) |
| Data that belongs to a user or an organization, isolated by the database too | core | `/dashboard`: projects, the example | `pnpm new:module <name>` generates the API, the migration, the page and their tests | [Adding a feature](../architecture.md#adding-a-feature) |
| Work after a request, retried until it succeeds | core | | `tx.record(event)` and a `Subscription` in the module's `Contribution` (`slow=True` for one that waits for someone else or works for seconds) | [Domain events and the outbox](../architecture.md#domain-events-and-the-outbox) |
| Scheduled jobs | core | | a `Job` in the module's `Contribution` | [Jobs](../architecture.md#jobs) |
| Rate limits, daily budgets, creates that can be repeated safely | core | | `kernel.rate_limiter.hit(...)`, `kernel.limit_writes(auth)`, `kernel.idempotent_creates` | [API conventions](../architecture.md#api-conventions) |
| Requests to an address that a user, a model or a document named, kept off your own network | core | | `PublicHttp(user_agent).get(url, ...)` | [Requesting an address somebody else named](../architecture.md#requesting-an-address-somebody-else-named) |
| A page that shows every integration's state and tests it live | core | `/integrations` | an `IntegrationProbe` in the module's `Contribution` | [Checking an integration](../integrations.md#checking-an-integration) |
| What is stuck: the outbox's dead events, each job's last run and the migrations, for operators | pack `backoffice` | `/backoffice`, `GET /api/v1/backoffice/outbox` | `python -m app.cli outbox dead` and `outbox retry` | [Operators' console](backoffice.md) | <!-- pack:backoffice -->
| Subscriptions, a customer portal and a paywall, with Stripe | pack `stripe` | `/billing`, `/pro` | `BillingService.require_feature(ctx, feature)` (`app.modules.billing.api`), `<Paywall>` | [Stripe](../integrations.md#stripe) | <!-- pack:stripe -->
| Error monitoring, with Sentry | pack `sentry` | | the `ErrorReporter` port, `reportError()` | [Sentry](../integrations.md#sentry) | <!-- pack:sentry -->
| Product analytics, with PostHog | pack `posthog` | | the `Analytics` port, `track()` | [PostHog](../integrations.md#posthog) | <!-- pack:posthog -->
| Transactional email, with Resend | pack `resend` | | `EmailService.send(message, idempotency_key=...)` | [Resend](../integrations.md#resend) | <!-- pack:resend -->
| Language models: chat with tools and structured output, embeddings, a token budget per day | pack `llm` | the check card on `/dashboard`; `UsagePanel` for your page | `LanguageModelService` and `EmbeddingService` (`app.modules.llm.api`) | [Language models](llm.md) | <!-- pack:llm -->
| A knowledge base: documents in, passages and cited answers out, on PostgreSQL with pgvector | pack `rag` | `/knowledge` | `KnowledgeService.search(ctx, query)`, `.answer(ctx, question)` | [A knowledge base](rag.md) | <!-- pack:rag -->
| Web search, with Tavily, Brave or Exa | pack `websearch` | `/web-search`, `POST /api/v1/websearch` | `WebSearchService.search(ctx, WebSearch(query=...))` | [Web search](websearch.md) | <!-- pack:websearch -->
| A web page a user names, as Markdown, and the pages of a site, with `direct` fetching or Firecrawl | pack `scrape` | `/scrape` | `ScrapeService.read(ctx, url)` | [Reading web pages](scrape.md) | <!-- pack:scrape -->
| File uploads to an S3-compatible store, and each file's text | pack `files` | `/files`, `POST /api/v1/files` | `FileService.get(ctx, file_id)` for a caller's file; `read_text(file_id)` checks no rights, so compare the owner it returns; the events `FileReady`, `FileFailed` and `FileDeleted` | [Files](files.md) | <!-- pack:files -->
| Read-only access for AI agents outside the app, over MCP: tools, resources and prompts | pack `mcp` | `POST /api/v1/mcp` | an `AgentTool`, `AgentResource` or `AgentPrompt` in the module's `Contribution` | [MCP clients](../integrations.md#mcp-clients-optional) | <!-- pack:mcp -->
| A chat that answers from what the user may read, with read-only tools, as the answer is written | pack `assistant` | `/assistant`, `/api/v1/assistant/conversations` | `RunService.prepare` and `events`; a `ModelTool` in the module's `Contribution` | [Assistant](assistant.md) | <!-- pack:assistant -->
| Read-only tools of other systems, for the assistant: the servers an operator names, over the Model Context Protocol | pack `connectors` | the assistant's runs (no route of its own) | a `ModelToolSource` in the module's `Contribution` | [Tools of other systems](connectors.md) | <!-- pack:connectors -->
| Notifications inside the app: a bell, a list, read and unread, preferences | pack `notifications` | the header bell, `/notifications` | `kernel.notifier.notify(Notice(...))` from a handler or a job | [Notifications](notifications.md) | <!-- pack:notifications -->
| The audit log, read by an organization's administrators and exported | pack `audit` | `/audit-log` | your `t.audit(...)` and `guarded_write` entries show in it | [Audit log](audit.md) | <!-- pack:audit -->
| Sections on the home page and legal pages for you to write, a footer on every page and a web manifest | pack `site` | `/`, `/terms`, `/privacy` | - | [Public site](site.md) | <!-- pack:site -->
| Your app's events sent to your customers' servers, signed as Standard Webhooks describes | pack `outgoing-webhooks` | `/webhooks` | `Contribution.public_events` | [Outgoing webhooks](outgoing-webhooks.md) | <!-- pack:outgoing-webhooks -->
| Passages in the order of how well each answers a question, with Cohere, Voyage, Jina or a server of your own | pack `rerank` | `/rerank`, `POST /api/v1/rerank` | `RerankService.rerank(ctx, query, documents)` | [Reranking](rerank.md) | <!-- pack:rerank -->
| Scholarly works, with OpenAlex, Crossref or Semantic Scholar: a search, a lookup by DOI, and citations as BibTeX, RIS, CSL-JSON or APA | pack `scholar` | `/scholar`, `POST /api/v1/scholar/search` | `ScholarService.search(ctx, WorkSearch(query=...))`, `citations(works, style)` | [Scholarly works](scholar.md) | <!-- pack:scholar -->
| Search over the app's own rows: one box on every signed-in page finds what the person may list, in every module | pack `app-search` | the header's Search button and its key (⌘K, Ctrl+K), `/search`, `POST /api/v1/search` | a `SearchSource` in the module's `Contribution` | [Search over the app's rows](app-search.md) | <!-- pack:app-search -->
| A text summarized, sorted into labels, read for fields or translated by the language model, each answer checked; and redacted by patterns, without a model | pack `nlp` | `/text-tools`, `POST /api/v1/nlp/summarize` | `TextService.summarize(ctx, text)`, `.classify`, `.extract`, `.extract_as`, `.translate`; `redact(text)` | [Text tools](nlp.md) | <!-- pack:nlp -->
| Public pages that search engines find and that show as a card when shared, with crawlers asked to leave what is behind the sign-in alone | pack `seo` | `/robots.txt`, `/sitemap.xml`, the cards of the public pages | `pageMetadata({ title, description, path })` and `<StructuredData data={…} />` (`@/features/seo`) | [Public pages for search engines](seo.md) | <!-- pack:seo -->
| A feature turned on for one user, one organization or a growing share of users, without a deploy | pack `feature-flags` | `/feature-flags`, `GET /api/v1/feature-flags` | `kernel.flags.enabled(ctx, FLAG)`, `kernel.requires_flag(FLAG, auth.personal)`, `<FlagGate flag="...">` | [Feature flags](feature-flags.md) | <!-- pack:feature-flags -->
| What a new user or organization does first: a list on the dashboard, each step done while the thing exists | pack `first-steps` | the dashboard's card, `/first-steps`, `GET /api/v1/first-steps` | a `FirstStep` in the module's `Contribution` | [First steps](first-steps.md) | <!-- pack:first-steps -->
| A list's rows as a CSV file, and a CSV file imported through the module's own create: checked first, every row or none, no text taken for a formula | pack `import-export` | **Export CSV** and **Import CSV** on the projects list, `/import-export`, `GET /api/v1/exports/{kind}` | a `RowFormat` in the module's `Contribution` | [Import and export of rows](import-export.md) | <!-- pack:import-export -->
| Keys that let a user's program read the app's API with their rights, in one context, changing nothing | pack `api-keys` | `/api-keys`, `/api-keys/reference`, `POST /api/v1/api-keys` | `requires(PERMISSION, accepts_api_key=True)` on a route | [API keys](api-keys.md) | <!-- pack:api-keys -->
| A scanned PDF or a picture read as text, page by page, through Mistral OCR, when it is uploaded | pack `ocr` | `/files`, `GET /api/v1/ocr` | `OcrService.recognize(ctx, data, page_count=...)` (`app.modules.ocr.api`) | [Reading scans](ocr.md) | <!-- pack:ocr -->
| Running the whole app in containers, without Vercel: two images, the database, the migrations and the scheduled jobs | pack `docker` | | `docker compose -f docker/compose.yaml up --build --wait` | [Containers](docker.md) | <!-- pack:docker -->

A **core** feature is in every app. A **pack** can be left out, and its lines in shared files carry its marker, `pack:<name>`, so `git grep -n "pack:<name>"` shows all of it that is not in files of its own ([Packs](../architecture.md#packs)).

<!-- pack:template:start -->
## Combine features

Asked for a product that needs more than one of them, such as a chat with your documents? [The recipes](recipes.md) say which to keep, what already works together, what is left to write and how to test it; [one worked example](worked-example.md) has all its code.

This table as data, with each feature's settings, pages, API paths and commands: [`catalog.json`](../../catalog.json) at the repository's root, readable without a clone. As tools of a coding agent, `search_features` and `get_feature`, which reads a guide one part at a time: [the toolkit's MCP server](../../README.md#choose-your-integrations).
<!-- pack:template:end -->

<!-- pack:template:start -->
## Take a feature

You are asked to "build <feature>" with this repository as the reference. Take the first way that fits:

1. **A new app.** Keep the features you want when you create it; what they need comes with them:

   ```bash
   git clone https://github.com/yexin01/webapp-template.git your-product && cd your-product &&
   pnpm init-template --name "Your Product" --slug your-product --with <names>
   ```

   The command removes every trace of the rest. The full command, and what comes after it: [README.md](../../README.md#quick-start).

2. **An app that was made from this template.** The app has the template's code as it was then, and a newer feature may need what the core has gained since: copied file by file, it may not even import. Instead, apply to the app what the template did since the app was made, and commit that as your own work.

   Work in the app's folder, on the branch you deploy, with everything committed. `../template` is an up-to-date clone of this repository with its whole history (`git clone https://github.com/yexin01/webapp-template.git ../template`). Step b makes two more, `../base` and `../update`: neither may exist yet (where one does, use another name throughout), and you delete both at the end. You need what the [quick start](../../README.md#quick-start) needs. Run `pnpm verify` before you start and keep its table: what fails then is not the update's doing. If you paste the blocks into a terminal's zsh, run `setopt interactivecomments` first: they hold comments.

   **a. What the app is.** `AGENTS.md`, "Integrations in this app", names the features the app has (the line `<!-- packs: ... -->`) and `<commit>`, the template's commit it was made from.

   ```bash
   git status --short
   git switch -c take-update &&
   sed -n '/<!-- packs:/,/<!-- packs:end -->/p' AGENTS.md &&
   git -C ../template cat-file -e '<commit>^{commit}'
   ```

   The first command must print nothing: what is in no commit can be lost. So must the last.

   An `AGENTS.md` without that section belongs to an app that is older than the choice of integrations, or that kept all of the template: ask your owner for the features; the commands below find the commit. If the last command prints an error, the record names a commit of the app itself (GitHub's "Use this template", or commits made before `init-template`). `<commit>` is then what this prints (the first line finds it for an app that began as a clone); if it prints nothing, ask your owner:

   ```bash
   git fetch -q ../template HEAD && git merge-base HEAD FETCH_HEAD ||
     git -C ../template log --format='%h %T' | awk -v tree="$(git rev-parse "$(git rev-list --max-parents=0 HEAD | tail -1)^{tree}")" '$2 == tree { print $1; exit }'
   ```

   **b. The template twice: as this app was made, and as it would be made now.** Read the options of `init-template` from the app's files:

   ```bash
   grep '^API_TITLE' apps/api/app/bootstrap.py
   grep -m1 '"name"' package.json
   grep 'privately to' SECURITY.md
   grep 'maintainers at' CODE_OF_CONDUCT.md
   grep -m1 '^/' .github/CODEOWNERS
   grep ':5432' docker-compose.yml
   ```

   In that order they hold `--name` (without the " API"), `--slug`, `--security-contact`, `--conduct-contact`, `--code-owners` (what follows the path) and `--db-port` (the number before `:5432`).

   Give both runs the same options: only `--with` differs, and without `--with` every feature comes in. Where the first run stops at `Unknown option`, the app is older than that option: leave it out of that run only. Where a `grep` prints nothing, because you rewrote the file, any value will do, the same in both. If the app has `scripts/check-packs.mjs`, it kept the template's material: add `--keep-template-material` to both. Run this as one block, so that nothing runs after a step that failed, or in the wrong folder. If it stops, delete the folders it made, and none that was there before, then run it again. `init-template` ends by saying what comes next for a new app: that is not for these two.

   ```bash
   address=$(git -C ../template remote get-url origin) &&
   git clone -q ../template ../base && (cd ../base && git remote set-url origin "$address" && git checkout -q <commit> &&
     pnpm init-template <options> --with <the features the app has> &&
     git add -A && git commit -qm "The template at <commit>, as this app was made") &&
   git clone -q ../template ../update && (cd ../update && git remote set-url origin "$address" &&
     pnpm init-template <options> --with <the features the app has>,<the new ones> &&
     git add -A && git commit -qm "The template at $(git rev-parse --short HEAD), for this app")
   ```

   **c. Check `<commit>`, then apply the difference.** First see how the app differs from the template as it was made:

   ```bash
   git fetch -q ../base HEAD && git branch -f take-base FETCH_HEAD &&
   git diff --name-status take-base HEAD
   git diff --raw --no-abbrev --diff-filter=AM take-base HEAD | while read -r _ _ _ blob _ file; do
     if [ -s "$file" ] && git -C ../template cat-file -e "$blob" 2>/dev/null; then echo "not yours: $file"; fi
   done
   ```

   **Read this before you go on.** A line `not yours` is the template's own file from another commit: nobody wrote it here. The list should hold your app's own work, and it may hold the record in `AGENTS.md`, lockfiles, generated files, and migrations that an earlier update renumbered, with the files that name them. **On a line `not yours`, or a file that nobody changed in this app, stop and ask your owner**: `<commit>`, an option or a name in `--with` is wrong, and the next commands would undo work without a conflict. `git diff take-base HEAD -- <file>` shows what differs.

   ```bash
   git fetch -q ../update HEAD &&
   newer=$(git commit-tree 'FETCH_HEAD^{tree}' -p take-base -m "$(git log -1 --format=%s FETCH_HEAD)") &&
   git branch -q -D take-base &&
   git cherry-pick --no-commit "$newer"
   ```

   Where both you and the template wrote, it says `could not apply`, and `git status` lists the places:

   | Conflict in | What to do |
   |---|---|
   | `packages/contracts/openapi.json`, `apps/web/src/lib/api/schema.d.ts` | Both are generated: `git checkout --theirs <file>`. Step d writes them anew |
   | `apps/api/uv.lock`, `pnpm-lock.yaml` | `git checkout --theirs <file>`. Step d adds your own packages to it |
   | `package.json`, `apps/web/package.json`, `apps/api/pyproject.toml` | By hand: keep both sides' entries, and where both changed one version, the higher |
   | A list that both added to, such as `apps/api/app/bootstrap.py` or `apps/web/src/lib/api/client.ts` | Keep both sides' lines. Step d formats and sorts the imports |
   | The record in `AGENTS.md`, between the `packs` lines | Take the other side's lines, with the template's address from yours if theirs name none |
   | A text or a page you wrote where the template wrote too, such as the README | Keep your words and add the other side's about the new features |
   | A file you deleted (*deleted by us*) | `git rm <file>` |
   | A file you changed and the template removed (*deleted by them*) | Move your change to where the template has that code now, then `git rm <file>` |
   | A file both added (*both added*), such as a module of yours with a new feature's name | Give up (`git add -A && git reset --merge`), rename yours in a commit of its own, and do step c again |

   `git add` each file you resolved.

   **d. Bring it in line.**

   ```bash
   pnpm install && pnpm api:lock && pnpm bootstrap && pnpm format && pnpm contracts &&
   (cd apps/api && uv run ruff check --fix app tests) &&
   git add -A
   git show HEAD:apps/api/app/kernel/http/app.py | grep '^API_VERSION'
   grep '^API_VERSION' apps/api/app/kernel/http/app.py
   ```

   `ruff check --fix` sorts the imports of lists that both sides added to. The last two lines print the API's version: yours, then the merged one. If yours was the higher of the two versions, put it back and run `pnpm contracts` again: a client must never see the version go down. Your own packages were resolved anew: look in `git diff --cached -- pnpm-lock.yaml apps/api/uv.lock` for versions you did not mean to change. The template's new decision records in `dev-docs/adr/` came too: give a record of yours that now shares a number the next free one.

   **e. Number the new migrations after yours.** `pnpm db:migrate` refuses a file numbered before one the database has applied, and the template's are numbered by the day they were written.

   ```bash
   from=HEAD
   git ls-tree --name-only $from supabase/migrations/ | tail -1
   git diff --cached --no-renames --name-only --diff-filter=A $from -- supabase/migrations
   git diff --cached --no-renames --name-only --diff-filter=M $from -- supabase/migrations
   ```

   They print your latest migration, those that came, and those that came changed. On a second run, after the commit, `from` is the branch you merged, such as `main`: here and in the next block.

   A database refuses a file it has applied if its text changed. Put each that came changed back as it was: `git checkout HEAD -- <file>`. The next update's list then calls it `not yours`, and may.

   If one that came has a lower number than the latest, give all that came later numbers, in their order, before any database applies one of them. Their names also stand in `scripts/lib/packs.mjs` and in the features' guides, which change with them:

   ```bash
   from=HEAD
   last=$(git ls-tree --name-only $from supabase/migrations/ | tail -1 | sed 's:.*/::; s:_.*::')
   next=$(date -u +%Y%m%d%H%M%S); [ "$next" -gt "$last" ] || next=$((last + 1))
   for file in $(git diff --cached --no-renames --name-only --diff-filter=A $from -- supabase/migrations); do
     old=$(basename "$file" | cut -d_ -f1)
     git mv "$file" "supabase/migrations/${next}_$(basename "$file" | cut -d_ -f2-)"
     git grep -l "$old" -- . ':!dev-docs' | xargs perl -pi -e "s/$old/$next/g"
     next=$((next + 1))
   done
   git add -A
   ```

   If Stripe's came, one more step: the migration lint excuses its old file by name. Take the `billing_reconciliation` line out of `.squawk.toml`, and put `-- squawk-ignore prefer-bigint-over-int` above the line of `attempts` in that migration.

   The new numbers are of this minute. If another branch's later migration reaches a database first, `pnpm db:migrate` refuses these: merge that branch, run the block again and commit. Your local database has the old numbers by then: `pnpm db:reset --yes` makes it anew. That deletes your local data: ask first.

   Your own machine may not show any of this: where `docker-compose.yml` changed the database's image and volume, as pgvector did, `pnpm db:up` starts an empty database, which takes any order. The old volume stays, with its rows (`docker volume ls`). A database that holds your data is not empty.

   **f. Check, then commit.**

   ```bash
   git diff --cached --no-renames --name-only --diff-filter=D
   grep '<!-- packs: ' AGENTS.md
   pnpm db:up && pnpm db:migrate
   pnpm check:setup
   pnpm verify
   ```

   The first command lists what goes: nothing you wrote, and no whole feature (a file or two may have moved). The second must name every feature the app had, and the new ones.

   What fails here and did not fail before is for you to fix: your own code and the newer template meet for the first time. Until you commit, `git add -A && git reset --merge` gives you the app back as it was. Then commit, your fixes with it:

   ```bash
   git add -A && git commit -qm "Take what the template did since the app was made"
   ```

   It is an ordinary commit: bring its branch into the one you deploy as any other, by a squash or a rebase too. Delete the two clones you made in step b.

   **Before you deploy.** New settings stand in `.env.example`; your `.env` was not touched. On your machine their defaults are mocks, which need no key. A deployment needs each new `*_MODE` set (production refuses the default, `mock`; the values are in [integrations.md](../integrations.md#modes)), what [deployment.md](../deployment.md) lists for the new features, and its database migrated after the merge and before the new code is promoted ([how](../deployment.md#hosted-database-and-migrations)). That is your owner's step; `pnpm db:migrate --plan --allow-remote` against that database says beforehand what would be refused.

   **The next feature, or the template's next fixes,** come the same way, from step a: `git -C ../template pull` first, two new clones in step b, and another name for the branch if `take-update` is still there.

   **Copying by hand** fits an app whose core is at the same commit as `../template` (its record names what `git -C ../template rev-parse HEAD` prints), and shows what a feature consists of. In `../template`:

   ```bash
   pnpm --silent pack:show <name> --summary
   pnpm --silent pack:show <name> <path>
   ```

   The first says what to copy, and which lines of shared files to merge; the second prints one shared file's regions, with their text. Add `--json` for data. Copy the files, merge the regions and entries, add the name to the line `<!-- packs: ... -->` in `AGENTS.md`, then run `pnpm install`, `pnpm api:lock`, `pnpm format`, `(cd apps/api && uv run ruff check --fix app tests)` (merged imports may not be in order), `pnpm contracts` and `pnpm verify`.

3. **Any other codebase**, with Python 3.12 or newer (tested with 3.12). Read the feature's guide in this folder. Its section *Take it elsewhere* has one block marked `take`: the files to copy as they are, the tests that run there with them, and the packages both need. Tables after it name what you write yourself. A test of this repository holds every such block to what its files import.

   From a clone of this repository, one command takes them, with what each block needs:

   ```bash
   pnpm pack:take <name ...> --to <folder> --dry-run
   ```

   With `--dry-run` it says what it would copy; run it again without. API files go to `<folder>/api/` and web files to `<folder>/web/` (`--api-dir` and `--web-dir` name other folders inside `<folder>`). A file that is already there is left and named; nothing is written outside `<folder>`, or inside this repository. It ends with the packages to install and what the guides say is left to write (`--json` for data, run as `pnpm --silent pack:take`, so that pnpm adds no lines of its own). A relative `<folder>` is meant from where you run the command. Without Node, these commands copy one guide's block:

   ```bash
   take() {
     awk -v part="apps/$1/" '/^```take$/{on=1;next} /^```$/{on=0} on && index($0,"  " part)==1 {sub(/ *<!--.*/,""); print substr($0,length(part)+3)}' \
       "<clone>/docs/features/<name>.md" |
       while IFS= read -r file; do
         if [ -e "$2/$file" ]; then
           cmp -s "<clone>/apps/$1/$file" "$2/$file" || echo "yours is left, compare it: $file"
         else
           mkdir -p "$2/$(dirname "$file")" && cp "<clone>/apps/$1/$file" "$2/$file"
         fi
       done
   }
   take api "<your-api>"
   take web "<your-web>"
   ```

   `<your-api>` is the folder of your API, which holds `app/`, and `<your-web>` the folder of your web app, which holds `src/`; the last line copies nothing where the block has no web files. A file you already have at one of these paths is left as it is, and named: compare it with ours, since the copied code imports names from ours. Where a block says `needs:`, do the same with that guide first. Then install the packages, write what the tables name, and run `pytest tests/unit`. For the routes you write, the ranges of FastAPI and the rest that this repository is tested with are in [apps/api/pyproject.toml](../../apps/api/pyproject.toml).

   Two things come with the copy:

   - **The licence.** The code is under the Apache License 2.0 ([LICENSE](../../LICENSE)). Keep that text with your copy, keep the notices in the files, and say in a file you changed that you changed it.
   - **The package's name.** Every file imports `app.…`. Your project may have an `app` of its own: a package with a `kernel` or a `modules`, or a module `app.py`. Then give `take` an empty folder, rename there, and move the result into your project. After `pnpm pack:take`, the folder that holds `app` is `<folder>/api`, so go there instead:

     ```bash
     cd "<the empty folder>" && mv app toolkit &&
       perl -pi -e 's/\bapp\.(kernel|modules)\b/toolkit.$1/g' $(grep -rlE 'app\.(kernel|modules)' . --include='*.py')
     ```

     The database's schema is also called `app`, and keeps its name.

Whichever way you take, keep what makes the feature safe: its limits, its row-level security, its checks of what comes from outside. The guide's *Edge cases handled* lists them, each with its test.

## Write a guide

A new feature's guide is `docs/features/<pack>.md`, written for a coding agent that has never seen this repository, with these sections: **What it does**; **Use it** (settings, HTTP, from another module, in the UI); **Take it elsewhere**; **How it works**; **Edge cases handled**, each with its test; **Extend it**; **Limits and cost**; **What it does not do**; **Evidence**. The pack owns the file, and adds its row to the table above. **Take it elsewhere** has one block marked `take`, with the headings `needs`, `files`, `tests`, `packages`, `web files`, `web tests` and `web packages`; `apps/api/tests/unit/test_feature_guides.py` says what it holds them to. After a change to a guide or a pack, `pnpm catalog` writes [`catalog.json`](../../catalog.json) again; a test fails when it is stale. How to make the pack: [Keeping the packs honest](../architecture.md#keeping-the-packs-honest).
<!-- pack:template:end -->

## What the template does around every feature

A feature's files rely on a few things that sit around them. An app made from this template has them; in any other codebase, add the ones it lacks. A guide says where its feature differs.

| What | Where it is here | In an app that lacks it |
|---|---|---|
| A request body is at most 1 MB (`MAX_REQUEST_BODY_BYTES`) | `kernel/http/body_limit.py` | Copy that file, with its test `tests/unit/test_body_size_limit.py` (starlette alone; the test, `pytest` and `anyio` too), and `app.add_middleware(BodySizeLimitMiddleware, max_bytes=1_000_000)` inside CORS. Or set a limit in your proxy: uvicorn has none. A field's own bound is checked only after the whole body is in memory |
| A refusal is answered with its status, code and message | `kernel/http/problem.py` | Add the two handlers below. Without the first, the routes you write answer `500` to every refusal a feature raises |
| A `422` says where and why, never FastAPI's `input` | `kernel/http/problem.py` | Add the second handler below: FastAPI's own answer repeats the input |
| A request body refuses unknown fields and NUL characters, and loses the spaces around its text | `StrictInput` (`kernel/strict_input.py`), the base of the request models | Copy that file: it needs pydantic alone |
| Slow work runs on threads of each feature's own, and past their number the caller gets `429` | `OwnThreads` (`kernel/http/own_threads.py`) | Copy that file (with `kernel/errors.py`; it needs `anyio`). Without it a slow provider takes every request thread |
| `httpx` and `httpcore` write warnings only | `configure_logging` (`kernel/infrastructure/observability.py`) | `logging.getLogger(name).setLevel(logging.WARNING)` for both. Below that they write the address or the host of each request, which can be one a person typed |
| A provider's `mock` and `sandbox` modes are refused in production, and `live` outside it | `mode_problems` (`kernel/infrastructure/config.py`) | Refuse to start. A mock in production answers real people with made-up data |
| No secret of the server is in the browser's bundle | Only `NEXT_PUBLIC_*` variables are built into it; `scripts/check-bundle-secrets.mjs` searches the bundle for the values of the secrets it names, so add a new one there, and for the shapes of providers' keys | Give no secret a name that starts with `NEXT_PUBLIC_`, and read it in server code only |
| A user's writes are bounded per minute | `kernel.limit_writes(auth)` on a router (`WRITES_PER_USER_PER_MINUTE`) | Limit `POST`, `PUT`, `PATCH` and `DELETE` per user |
| The rate limiter's old counters are deleted | The `prune-expired` job, daily at 05:00 UTC (`app/bootstrap.py`, `vercel.json`), which calls `RateLimiter.prune` (`kernel/application/rate_limit.py`) | Delete them on a schedule. Each window a limit was used in is a row, nothing else removes one, and the table only grows |
| A user and an organization are UUIDs, and each transaction says who it is for | `TenantContext` (`kernel/tenancy.py`); `PgDatabase` (`kernel/infrastructure/db.py`) starts each transaction as `app_api` or `app_worker` with the settings `app.user_id` and `app.org_id`, which the policies read through `app.ctx_*()` ([core_schema.sql](../../supabase/migrations/20261014000001_core_schema.sql), [Data access](../architecture.md#data-access)) | A copied table's `user_id` and `org_id` are `uuid`: an app whose IDs are numbers keeps a UUID beside each. Create the two roles and those functions, and set the role and both settings, local to the transaction, at the start of every one: with none set, a read finds no row, with no error, and a write is refused |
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
        # Where and why, never FastAPI's ``input``. A message may still name a wrong tag or a bad character.
        found = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in error.errors()[:20]]
        return JSONResponse({"code": "VALIDATION_FAILED", "errors": found}, status_code=422)
```
