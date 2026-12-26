# Public site

What a visitor sees before signing in, and what a search engine or a link preview reads. The pack is `site` (aliases `marketing`, `landing`, `seo`). It has no API, no table, no provider and no key: every page and file it adds is written when the web app is built.

Requirements: SITE-01 to SITE-10 ([specification §10.14](../../dev-docs/engineering-implementation-plan.md)).

## What it does

- Adds three sections to the home page: what a customer gets, how it works, and common questions.
- Adds `/terms` and `/privacy`, open to anyone, and a footer on every page that links them.
- Gives every page a description and a preview image, and the public pages a canonical address and leave to be listed. **Every other page is marked `noindex`**, the pages you add later too, and so is every page of a preview or staging deployment (`APP_ENV=preview`).
- Serves `/robots.txt`, `/sitemap.xml` (the public pages only) and `/manifest.webmanifest`.

All its words about your product are placeholders in square brackets, starting `[Placeholder:`. The legal pages are not legal advice, and say at the top that they are placeholders for as long as one is left.

## Use it

### Settings

None of its own. The absolute addresses in the sitemap, `robots.txt`, the canonical links and the preview image come from `APP_BASE_URL`'s origin, which preview and production already require ([one exception on Vercel previews](#limits-and-cost), for the preview image). **It is fixed when the web app is built**: build again after changing it.

### Write your text

After `pnpm init-template`, `pnpm check:placeholders` (a step of `pnpm verify`) fails and names these five files until no placeholder is left in the first four and the last has a headline of yours. It reads every other page under `apps/web/src/app` for `[Placeholder:` too, so a page you copy from a legal page does not ship with its placeholders:

| File | What to write |
|---|---|
| `apps/web/src/features/site/product.ts` | The one sentence under your product's name in a search result and a link preview (the name is written by `init-template`) |
| `apps/web/src/features/site/landing-sections.tsx` | The home page's benefits, steps and questions. Delete a section you do not want |
| `apps/web/src/app/terms/page.tsx` | Your terms of service, one section at a time, with advice for where you and your customers are |
| `apps/web/src/app/privacy/page.tsx` | Your privacy policy; [the data inventory](../data-inventory.md) lists what the app holds and where |
| `apps/web/src/app/page.tsx` | The headline and the sentence under it (`LEAD`): both describe the template |

Also yours, and checked by nothing: the sentence under the headline (`LEAD`), once you have written a headline of your own, and the preview image (`apps/web/src/app/opengraph-image.png`, 1200 by 630, with its words in `opengraph-image.alt.txt`).

### Add a public page

A page needs sign-in by existing. To open one to anyone and to search engines, do all of:

1. Add its path to `PUBLIC_PAGES` (`apps/web/src/lib/page-access.ts`) and to `EXPECTED_PUBLIC_ROUTES` (`apps/web/src/lib/app-routes.testing.ts`). The sitemap lists it from there.
2. Spread `indexedPage` into its metadata. The argument is its path:

```tsx
export const metadata: Metadata = { title: "Changelog", ...indexedPage("/changelog") };
```

`features/site/indexing.test.ts` fails when you do one without the other. A path of `PUBLIC_PAGES` that ends in `/*` is never listed.

Do not set `openGraph` or `twitter` in a page's metadata: Next.js replaces that key whole, and the preview image goes with it (the same test refuses it on a listed page).

## Take it elsewhere

**In a new app**, keep it when you create the app: `pnpm init-template --with site`. <!-- pack:template -->

**In an app made from this template**, the pack's files and lines come in with the template's update: see [the features index](README.md#take-a-feature). `pnpm --silent pack:show site --summary`, in a clone of this repository, lists every file and every line of the shared ones. <!-- pack:template -->

**In another codebase** (a Next.js app router one), copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
web files:
  apps/web/src/features/site/landing-sections.tsx
  apps/web/src/features/site/legal-page.tsx
  apps/web/src/features/site/product.ts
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
| `features/site/seo.ts` (under `apps/web/src/`) | `publicEnv.siteOrigin` of `lib/env.ts`, which `next.config.ts` derives from `APP_BASE_URL`; `publicEnv.appEnv`, the deployment's `APP_ENV`; `PUBLIC_PAGES` of `lib/page-access.ts` | Your public origin, fixed at build time; which builds are previews, since a preview must say `noindex` and list nothing; and your list of public pages |
| `app/layout.tsx` | | The pack's metadata spread into the root layout's (`siteMetadata`), and `SiteFooter` after your `main` element |
| `app/page.tsx`, `app/terms/page.tsx`, `app/privacy/page.tsx` | The metadata of `indexedPage` | `LandingSections` on your home page; your two legal pages |
| `app/robots.ts`, `app/sitemap.ts`, `app/manifest.ts`, `app/opengraph-image.png`, `opengraph-image.alt.txt` | `features/site/index.ts`; `app/icon.svg`, which the manifest names | The files as they are, your own icon and image |
| `site.module.css` | The colour variables of `app/globals.css` (`--border`, `--surface`) and its `card` and `notice` classes | Your own |
| Routes and their errors | Nothing: the pack adds no route and raises no `DomainError`, so it needs none of the error answers, authentication or database that [the index lists](README.md#what-the-template-does-around-every-feature) | Nothing |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `features/site/indexing.test.ts` | It reads this app's pages and its public list | Load every page of yours, merge its metadata over its layouts', and fail for a signed-in page that is not `noindex` |
| `features/site/seo.test.ts`, `features/site/origin.test.ts` | `seo.ts` and `next.config.ts` of this app | The sitemap holds your public pages only, on your origin; a preview build lists nothing and says `noindex` |
| `features/site/guide.test.ts` | It reads this page beside `seo.ts` | Nothing |
| `features/site/components.test.tsx`, `app/public-pages.test.tsx`, `apps/web/e2e/site.spec.ts` | This app's routes, its accessibility helper and its browser harness | One `h1` a page, named regions and links, no axe finding, desktop and mobile |

## How it works

1. The root layout's metadata says `robots: noindex` for every page and sets what link previews share. Next.js merges a page's metadata over its layouts' key by key, so a page says nothing and stays out of search engines.
2. A public page spreads `indexedPage`, which replaces `robots` with `index, follow` and sets the canonical address. Built with `APP_ENV=preview` it stays `noindex, nofollow`, the sitemap is empty and `robots.txt` names none: nobody should find a staging copy, or a site before its launch, in a search.
3. `next.config.ts` passes `APP_BASE_URL`'s origin to the web app as `NEXT_PUBLIC_SITE_ORIGIN`. `metadataBase`, the sitemap and `robots.txt` use it.
4. `app/robots.ts`, `app/sitemap.ts` and `app/manifest.ts` are Next.js metadata files. They read no request, so `next build` writes each once, like a page (`pnpm build:check` fails otherwise). The preview image is a file in the repository, not one drawn by code.
5. `robots.txt` keeps crawlers out of `/api/` alone. A signed-in page is not disallowed there: a crawler kept out of a page never reads that it is `noindex`, and a signed-out request is redirected to sign-in anyway.

## Edge cases handled

| Case | What happens | Proved by |
|---|---|---|
| A page added later, under sign-in, that says nothing | It inherits `noindex` | "is not indexed when it says nothing about it" (`indexing.test.ts`) |
| A signed-in page, or a layout above it, that asks to be indexed | The test fails, naming the file | "fails the check when it needs sign-in and …" (`indexing.test.ts`) |
| A public page listed but not opted in, or opted in and not listed | The test fails | "fails the check when it is public, listed, and forgets to opt in", "fails the check when a public page opts in and no sitemap lists it" |
| A page that would lose the preview image | The test fails | "fails the check when a listed page would lose the preview image" |
| A preview or staging deployment, or a site before its launch, with an address anyone can open | Its pages say `noindex`, and its sitemap is empty | "asks not to be indexed, and names no page to a search engine, whatever pages are public" (`seo.test.ts`) |
| Sign-in and sign-up | Public, not listed, `noindex` | "lists the public pages with their addresses on the public origin, and no way of signing in" |
| Another pack's public page | In the sitemap exactly while `PUBLIC_PAGES` lists it | "is made from PUBLIC_PAGES: …" (`seo.test.ts`) |
| `APP_BASE_URL` written with capitals, a default port or a slash | The origin as a browser writes it | "is APP_BASE_URL's, as a browser writes an origin" (`origin.test.ts`) |
| A legal page half written | It still says it is a placeholder | "says that it is a placeholder, and no legal advice, while one paragraph still is one" |
| A renamed app with a placeholder left | `pnpm check:placeholders` fails and names the file | `scripts/tests/site-placeholders.test.mjs` |
| A renamed app that kept the template's headline | The check fails and says that the sentence under it describes the template too | "the template's own headline on the home page fails a renamed project, and so does a placeholder there" (`site-placeholders.test.mjs`) |
| A legal page copied to make another, placeholders and all | The check fails and names the new page | "a placeholder in any other page of the app fails a renamed project, and a test that quotes one does not" (`site-placeholders.test.mjs`) |

The browser tests (`apps/web/e2e/site.spec.ts`, desktop and mobile) read what the production build serves: the files, the tags of the public pages, and that every other prerendered page says `noindex`.

## Extend it

- **More sections or pages**: components in `features/site`, with styles in `site.module.css`.
- **A pricing page** is not built. If you write one, read the prices from the payment provider at build or in the browser, so that they cannot drift, and add the page as under "Add a public page", with the marker of the pack that owns it.
- **A preview image of its own for one page**: put an `opengraph-image.png` in that page's folder.

## Limits and cost

- Nothing runs per request: the pages and files are static, and cost what static files cost.
- The sitemap is a list of at most a few pages. It has no `lastmod`: the build knows no true date.
- A preview deployment serves the addresses of its own `APP_BASE_URL`. On Vercel, Next.js makes one exception: where the build has `VERCEL_ENV=preview`, the preview image's address (`og:image`, `twitter:image`) is the deployment's own (`VERCEL_BRANCH_URL`, else `VERCEL_URL`), while the sitemap, `robots.txt` and the canonical links keep `APP_BASE_URL`'s.
- A staging copy built with `APP_ENV=production` asks to be indexed as production does: the build cannot tell them apart. `noindex` asks a search engine and stops nobody, so keep a copy that no stranger should read behind a password.

## What it does not do

- No pricing page: prices live in the payment provider, and a copy would drift.
- No blog, no changelog, no contact form.
- No translations.
- No `security.txt`: it expires, and nothing would renew it. `SECURITY.md` names the contact.
- No structured data (JSON-LD): a script in the page would need a change to the Content Security Policy's handling.
- It does not check what you wrote: only that the placeholders are gone.

## Evidence

`mocked` and `local`: no provider takes part. No search engine and no link preview service has read these pages: that needs a deployment, and is `NOT RUN`.
In this repository: [dev-docs/evidence/2026-12-26-integrations-round.md](../../dev-docs/evidence/2026-12-26-integrations-round.md). <!-- pack:template -->
