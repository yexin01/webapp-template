# The demo

The whole application on your machine, signed in, with sample data, and without an account at any provider.

```bash
pnpm bootstrap && pnpm db:up && pnpm demo
```

`pnpm demo` takes about a minute to start, most of it for the production build of the web app. Then open http://localhost:3300/dashboard. You are Maya Lindholm, an administrator of Acme Studio and a member of Harbor Coffee: change between them at the top right, and see that neither shows the other's data. Sign out and in again with any address.

It runs until you stop it. Ctrl+C ends the demo and deletes its database. (`ELIFECYCLE  Command failed` is what pnpm says of every script that is ended so.)

| | |
|---|---|
| `pnpm demo --port 3400` | Another port than 3300 |
| `pnpm demo --empty` | No sample data |
| `pnpm test:demo` | Uses the demo in a browser and says whether it works. CI runs it |
| `pnpm demo:pictures` | Makes the pictures and the film of the [README](../../README.md) again, in `docs/media/` |

It has run on Linux only. It is written for macOS too, and for WSL on Windows, where nobody has tried it yet (`NOT RUN`). It builds the web app in `apps/web/.next`: a second demo in the same checkout is refused, and a build of your own beside it (`pnpm build`, `pnpm verify`) would take its files away. At the end it removes `BUILD_ID` there, so that `pnpm start` does not serve this build later.

## What is real, and what is not

| Part | In the demo |
|---|---|
| The web app, the API, the database with its row-level security | The application as it is. Nothing in `apps/` knows of the demo. One word of the page's security policy is taken out on the way to the browser, `upgrade-insecure-requests`: the demo has no https |
| Clerk's script and components | Clerk's own, as published: the script the web app has installed, and the components from the npm registry, one version with its checksum (`components.mjs`) |
| Clerk itself | A stand-in (`clerk.mjs`), below. The application cannot tell: its integrations page calls the session `Sandbox` |
| Every other provider | Mocked, or off (analytics and error reporting), as in `.env.example` |
| Your `.env`, and the settings in your shell | Not read: the app is given each setting with the value of `.env.example`, or with the demo's (`stack.mjs`). The exception is a language model, below |
| The people, the organizations and what they wrote | Made up (`people.mjs`, `seed.mjs`), and added through the API as those people |

### A model of your own

The assistant and the knowledge base answer with a mock, not a model. It says so and repeats your question, or it shows the raw result of a tool: ask "Which projects do we have?". In the knowledge base it adds `[1]`, where a model would name its source. To see real answers, name a model on the command line:

```bash
LLM_MODE=sandbox LLM_PROVIDER=openai_compatible LLM_BASE_URL=http://localhost:11434/v1 \
LLM_MODEL=<a chat model that supports tools> LLM_EMBEDDING_MODEL=<an embedding model> pnpm demo
```

The settings are those of [Language models](../../docs/features/llm.md#settings). On a machine without a graphics card an answer takes longer than the app allows: add `LLM_ANSWER_TIMEOUT_SECONDS=600 ASSISTANT_RUN_SECONDS=600`. The `LLM_*` settings and `ASSISTANT_RUN_SECONDS` are the only ones that the demo takes from your shell. With a provider's key instead, the sample documents and what you ask go to that provider, and cost what they cost.

## The stand-in for Clerk

The API and the web app check every session token as they always do: its signature with the public key in `CLERK_JWT_KEY`, its times and its origin. The demo weakens none of that. It makes a pair of keys when it starts, gives the application the public one, and signs tokens for its made-up people with the private one, which never leaves the memory of the process.

- `front.mjs` listens on `localhost:3300`, and refuses a request that names another host or comes from a page at another address, another port of `localhost` included. A link there may still open a page. It answers what is under `/__clerk` in Clerk's place and hands everything else to the web app, with the session of whoever is signed in. Clerk's script asks there because `NEXT_PUBLIC_CLERK_PROXY_URL`, a setting of Clerk's own SDK, says so.
- The API asks a second address, on the loopback interface, which organizations a person belongs to (`CLERK_API_URL`).
- It answers what the application needs (the session, its tokens, the organizations, signing in and out) and lists an organization's members. Nothing else in Clerk's own windows works: an invitation, another role or a change of the account needs an account at Clerk.
- Anyone who can open the port on this machine is Maya. It is for a demo, never for a deployment: an app made with `pnpm init-template` does not get this folder.

**When it breaks** after an update of Clerk's packages: `pnpm test:demo` names the page. Ask what the script wanted with `DEMO_LOG=1 pnpm demo`, and answer it in `clerk.mjs`. If the SDK moved to a newer version of the components, change `VERSION` and `INTEGRITY` in `components.mjs` (`npm view @clerk/ui@<version> dist.integrity`), to a version at least 15 days old (SEC-04).

## The pictures

They are pictures of the demo's pages, each in a light and a dark version, and the film is made of frames of the same pages with a pointer drawn on them. The waiting for an answer is cut. Nothing in them is painted over.

`pnpm demo:pictures` refuses to run on the mock model, whose words would show nothing. Look at each answer before you commit a picture of it: a model can be wrong. `--only <name>` makes one of them again.

`social-preview.png` is the card that GitHub can show with a link to the repository. GitHub takes it from no file: upload it at **Settings > General > Social preview**.
