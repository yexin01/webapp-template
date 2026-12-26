# Public site

What a visitor reads before signing in, for you to write. The pack is `site` (aliases `marketing`, `landing`, `legal`). It has no API, no table, no provider and no key: every page it adds is written when the web app is built.

Take this for what a visitor reads before signing in: sections of the home page, terms, privacy, a footer.
To be found by search engines and shown as a card when shared, take [Public pages for search engines](seo.md). <!-- pack:seo -->

Requirements: SITE-01 to SITE-06 ([specification §10.22](../../dev-docs/engineering-implementation-plan.md)).

## What it does

- Adds three sections to the home page: what a customer gets, how it works, and common questions.
- Adds `/terms` and `/privacy`, open to anyone, and a footer on every page that links them.
- With the search-engine pack, `/terms` and `/privacy` are described to a search engine and a link preview: each has a canonical address and the site's card, is in the sitemap, and may be indexed in a production build and in no other ([public pages for search engines](seo.md)). <!-- pack:seo -->
- Serves `/manifest.webmanifest`: the app's name and icon where someone installs it or keeps a shortcut to it.

All its words about your product are placeholders in square brackets, starting `[Placeholder:`. The legal pages are not legal advice, and say at the top that they are placeholders for as long as one is left.

## Use it

### Settings

None.

### Write your text

After `pnpm init-template`, `pnpm check:placeholders` (a step of `pnpm verify`) fails and names these four files until no placeholder is left in the first three and the last has a headline of yours. It reads every other page under `apps/web/src/app` for `[Placeholder:` too, so a page you copy from a legal page does not ship with its placeholders:

| File | What to write |
|---|---|
| `apps/web/src/features/site/landing-sections.tsx` | The home page's benefits, steps and questions. Delete a section you do not want |
| `apps/web/src/app/terms/page.tsx` | Your terms of service, one section at a time, with advice for where you and your customers are |
| `apps/web/src/app/privacy/page.tsx` | Your privacy policy; [the data inventory](../data-inventory.md) lists what the app holds and where |
| `apps/web/src/app/page.tsx` | The headline and the sentence under it (`LEAD`): both describe the template |

Once you have a headline of your own, nothing checks the sentence under it.

### Add a public page

A page needs sign-in by existing. To open one to anyone, add its path to `PUBLIC_PAGES` (`apps/web/src/lib/page-access.ts`) and its route to `EXPECTED_PUBLIC_ROUTES` (`apps/web/src/lib/app-routes.testing.ts`), and give it a title and a description.
Give it both with `pageMetadata`, or no search engine may show it: [Make a page public and found](seo.md#make-a-page-public-and-found). <!-- pack:seo -->

With the search-engine pack, a public page's `metadata` comes from `pageMetadata` as well, as the two legal pages do, or a test fails ([make a page public and found](seo.md#make-a-page-public-and-found)). <!-- pack:seo -->

## Take it elsewhere

**In a new app**, keep it when you create the app: `pnpm init-template --with site`. <!-- pack:template -->

**In an app made from this template**, the pack's files and lines come in with the template's update: see [the features index](README.md#take-a-feature). `pnpm --silent pack:show site --summary`, in a clone of this repository, lists every file and every line of the shared ones. <!-- pack:template -->

**In another codebase** (a Next.js app router one), copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
web files:
  apps/web/src/features/site/landing-sections.tsx
  apps/web/src/features/site/legal-page.tsx
  apps/web/src/features/site/manifest.ts
  apps/web/src/features/site/site-footer.tsx
  apps/web/src/features/site/site.module.css
web tests:
  apps/web/src/features/site/legal-page.test.tsx
web packages:
  next@16.5.1
  @testing-library/react@16.3.3
  jsdom@30.1.3
  vitest@5.1.2
```

The test needs a DOM: it names `jsdom` as its environment.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `app/layout.tsx` (under `apps/web/src/`) | | `SiteFooter` after your `main` element |
| `app/page.tsx`, `app/terms/page.tsx`, `app/privacy/page.tsx` | `features/site/index.ts` | `LandingSections` on your home page; your two legal pages |
| `app/manifest.ts`, `features/site/manifest.ts` | `app/icon.svg`, which the manifest names | One line that exports `siteManifest` as the default; your app's name and icon |
| `site.module.css` | The colour variables of `app/globals.css` (`--border`, `--surface`) and its `card` and `notice` classes | Your own |
| What guards your pages (`proxy.ts` or middleware) | The one list of public pages, `lib/page-access.ts` | Let `/terms`, `/privacy` and `/manifest.webmanifest` through without a sign-in |
| Routes and their errors | Nothing: the pack adds no route and raises no `DomainError`, so it needs none of the error answers, authentication or database that [the index lists](README.md#what-the-template-does-around-every-feature) | Nothing |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `features/site/manifest.test.ts` | It reads this app's root layout | The manifest's name is your app's, and its icon is there |
| `features/site/components.test.tsx`, `app/public-pages.test.tsx`, `apps/web/e2e/site.spec.ts` | This app's routes, its accessibility helper and its browser harness | One `h1` a page, named regions and links, no axe finding, desktop and mobile |

## How it works

1. `/terms` and `/privacy` are pages of `src/app` listed in `PUBLIC_PAGES`, which the proxy and the page gate both read, so neither asks for a sign-in.
2. A legal page is a list of sections in the page's own file. `LegalPage` looks for the placeholder mark in them and shows its notice while it finds one.
3. The root layout renders the footer after the page, outside the gate that hides a page until the visitor is known.
4. `app/manifest.ts` is a Next.js metadata file. It reads no request, so `next build` writes it once, like a page (`pnpm build:check` fails otherwise), and Next.js links it from every page.

## Edge cases handled

| Case | What happens | Proved by |
|---|---|---|
| A legal page half written | It still says it is a placeholder | "says that it is a placeholder, and no legal advice, while one paragraph still is one" (`legal-page.test.tsx`) |
| A renamed app with a placeholder left | `pnpm check:placeholders` fails and names the file | `scripts/tests/site-placeholders.test.mjs` |
| A renamed app that kept the template's headline | The check fails and says that the sentence under it describes the template too | "the template's own headline on the home page fails a renamed project, and so does a placeholder there" (`site-placeholders.test.mjs`) |
| A legal page copied to make another, placeholders and all | The check fails and names the new page | "a placeholder in any other page of the app fails a renamed project, and a test that quotes one does not" (`site-placeholders.test.mjs`) |
| An app renamed by hand in one place of two | The test fails: the manifest and the root layout call it by two names | "calls the app what the root layout's title calls it" (`manifest.test.ts`) |

The browser tests (`apps/web/e2e/site.spec.ts`, desktop and mobile) read what the production build serves: the sections, the legal pages, the footer's links and the manifest.

## Extend it

- **More sections or pages**: components in `features/site`, with styles in `site.module.css`.
- **A pricing page** is not built. If you write one, read the prices from the payment provider at build or in the browser, so that they cannot drift, and add the page as under "Add a public page", with the marker of the pack that owns it.

## Limits and cost

Nothing runs per request: the pages are static, and cost what static files cost.

## What it does not do

- No pricing page: prices live in the payment provider, and a copy would drift.
- No blog, no changelog, no contact form.
- No translations.
- No `security.txt`: it expires, and nothing would renew it. `SECURITY.md` names the contact.
- It does not check what you wrote: only that the placeholders are gone.

## Evidence

`mocked` and `local`: no provider takes part.
In this repository: [dev-docs/evidence/2026-12-26-integrations-round.md](../../dev-docs/evidence/2026-12-26-integrations-round.md). <!-- pack:template -->
