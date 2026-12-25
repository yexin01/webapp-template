# Public pages for search engines

A search engine is shown the public pages of the web app and asked to leave the rest alone, and a link to one of them shows as a card. Pack `seo` (aliases `sitemap`, `robots`, `open-graph`), requirements SEO-01 to SEO-05 (§10.15 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

**`robots.txt` and `noindex` ask a crawler to stay out; they keep nobody out.** What is behind the sign-in is kept there by the sign-in, which this pack does not change.

## What it does

- `/robots.txt`: a production build lets a crawler fetch the public pages and what draws them, asks it to leave everything else alone, and names the sitemap. Any other build asks it to leave the whole site alone.
- `/sitemap.xml`: the public pages meant to be found (a section of pages by its root alone), as whole addresses of your site.
- Every page says `noindex, nofollow`, from the root layout. A public page takes that back with `pageMetadata`, in a production build.
- A public page's title, description, canonical address, and Open Graph and Twitter tags, with a card of 1200 by 630 drawn from the app's name and one line when the app is built.
- `Organization` and `WebSite` structured data (JSON-LD) on the home page.

In the template the public pages are `/`, `/sign-in` and `/sign-up`. The home page is in the sitemap and may be indexed. The sign-in and sign-up forms have a title, a description and a card, but are neither listed nor indexed.

It adds no API route, no table and no setting, collects nothing, and adds nothing to the Content Security Policy.

## Use it

### Settings

| What | Where it is set | Default |
|---|---|---|
| The site's address | `APP_BASE_URL`, an origin: every address the pack writes begins with it. Required when `APP_ENV` is `preview` or `production`, and `https` in production | `http://localhost:3000` |
| Whether the site may be indexed | `APP_ENV`: only `production`. On Vercel it comes from `VERCEL_ENV`, and a project that is not launched yet may set `preview` on the Production scope | `local` |
| The app's name | `title.default` of the root layout's `metadata`, where `pnpm init-template` puts your product's name | |
| The card's second line | `CARD.line` in `apps/web/src/features/seo/card.tsx` | `Sign in to get started.` |

The web build fixes all four: after a change, build (deploy) again.

The card is drawn with the font that `next/og` ships. For a character the font lacks, in the name or the line, `next/og` asks Google Fonts while it draws, a fetch that SEO-04 rules out. `apps/web/src/app/seo-card.test.tsx` draws the card from your app's name and fails on any fetch.

### What a crawler gets

The three addresses answer without a sign-in: the proxy's matcher skips what ends in `.txt`, `.xml` or `.png`. `GET /robots.txt` of a production build at `https://app.example.com`:

```text
User-Agent: *
Allow: /$
Allow: /?
Allow: /opengraph-image
Allow: /sign-in$
Allow: /sign-in?
Allow: /sign-in/
Allow: /sign-up$
Allow: /sign-up?
Allow: /sign-up/
Allow: /_next/
Allow: /icon.svg
Allow: /favicon.ico
Allow: /sitemap.xml
Disallow: /

Sitemap: https://app.example.com/sitemap.xml
```

`GET /sitemap.xml`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url>
<loc>https://app.example.com/</loc>
</url>
</urlset>
```

`GET /opengraph-image/card.png` is the card.

### In your pages

```tsx
import { pageMetadata, StructuredData } from "@/features/seo";

export const metadata = pageMetadata({ title: "Pricing", description: "What it costs.", path: "/pricing" });

export default function PricingPage() {
  return (
    <section>
      <h1>Pricing</h1>
      <StructuredData data={{ "@context": "https://schema.org", "@type": "FAQPage", mainEntity: [] }} />
    </section>
  );
}
```

`absoluteUrl` puts your site's origin before a path of this application and refuses anything else (`//host`, a scheme, a backslash, a control character, a `..` segment). `pageMetadata` builds its addresses with it, and also refuses a query or a fragment in the page's path.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show seo --summary` lists every file and every line of the shared ones. <!-- pack:template -->

In any other Next.js (App Router) codebase, copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
web files:
  apps/web/src/app/opengraph-image.tsx
  apps/web/src/app/robots.ts
  apps/web/src/app/sitemap.ts
  apps/web/src/features/seo/address.ts
  apps/web/src/features/seo/card.tsx
  apps/web/src/features/seo/index.ts
  apps/web/src/features/seo/indexing.ts
  apps/web/src/features/seo/json-ld.ts
  apps/web/src/features/seo/metadata.ts
  apps/web/src/features/seo/robots.ts
  apps/web/src/features/seo/sitemap.ts
  apps/web/src/features/seo/structured-data.tsx
  apps/web/src/lib/env.ts
  apps/web/src/lib/page-access.ts
  apps/web/src/seo.build.ts
web tests:
  apps/web/src/features/seo/address.test.ts
  apps/web/src/features/seo/indexing.test.ts
  apps/web/src/features/seo/metadata.test.ts
  apps/web/src/features/seo/site.testing.ts
  apps/web/src/features/seo/sitemap.test.ts
  apps/web/src/features/seo/structured-data.test.tsx
web packages:
  @testing-library/react@16.3.3
  next@16.4.6
  react@19.3.1
  react-dom@19.3.1
  vitest@5.0.5
```

The files import each other through `@/`, which stands for `src/`: give your TypeScript and test configuration that alias. The tests of the sitemap and of the structured data need a DOM: add `jsdom` (30.1.3 here) as a development dependency. The list leaves it out, because no file imports it.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `lib/env.ts` | The template's public settings. The file imports nothing, so it can be copied as it is where you have none of that name | `publicEnv` with `appEnv` (`production` in the production build alone), `siteOrigin` (your site's origin) and `siteName`. Where you have a settings module, add the three to it |
| `lib/page-access.ts` | The one list of public pages, which the template's proxy and page gate read | `PUBLIC_PAGES` (`/x/*` is a section) and `isPublicPage`. Let your own sign-in gate read the same list |
| `next.config.ts` | `loadServerEnv`, which validates `APP_BASE_URL` | In its `env` block, `NEXT_PUBLIC_APP_ENV`, `NEXT_PUBLIC_SITE_ORIGIN` (an origin: no path) and `NEXT_PUBLIC_SITE_NAME`, which `siteNameFromLayout` of `seo.build.ts` reads from your root layout |
| `app/layout.tsx` | `title: { default, template }` in `metadata` | Merge what `rootMetadata` returns into your `metadata`, with `Object.assign`. Its `title` needs that form: `{ default: "Your app", template: "%s · Your app" }` |
| Each public page | | `export const metadata` from `pageMetadata`, with the page's title, description and path. On the home page, `StructuredData` with `siteStructuredData` |
| What guards your pages (`proxy.ts` or middleware) | Clerk's middleware | Let `/robots.txt`, `/sitemap.xml` and `/opengraph-image/card.png` through without a sign-in, or a crawler is sent to sign in |
| Routes of your own that fill a public page | Nothing: the pack has no API module | A refusal raised as `DomainError` needs the handlers of [What the template does around every feature](README.md#what-the-template-does-around-every-feature) |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `app/seo-pages.test.ts` | It walks the template's routes (`lib/app-routes.testing.ts`) | Every page but your public ones is `noindex` in every environment, and each public page has a title, a description, a canonical address and its cards |
| `app/seo-card.test.tsx` | It loads the template's proxy and mocks Clerk | The card is a PNG of 1200 by 630 drawn with nothing fetched, and what guards your pages lets its address through |
| `seo.build.test.ts` | It reads the template's root layout | `siteNameFromLayout` reads your layout |
| `features/seo/robots.test.ts` | It names the template's signed-in pages | No page behind your sign-in, and no API address, may be fetched under the rules |

## How it works

1. `next.config.ts` hands the pages two public values when it builds: `NEXT_PUBLIC_SITE_ORIGIN`, the origin of `APP_BASE_URL` as `lib/env.server.ts` validates it, and `NEXT_PUBLIC_SITE_NAME`, which `seo.build.ts` reads from the root layout. `next start` does not read the layout again: the build holds both.
2. The root layout merges `rootMetadata` into its own: `metadataBase`, `noindex, nofollow`, and the site's card.
3. A public page's `pageMetadata` adds the rest, and says `index, follow` when the build is a production one, the page is public and it is not in `UNLISTED_PUBLIC_PAGES`. Next.js merges a page's metadata into its layouts' one level deep: a page that sets `robots`, `openGraph` or `twitter` replaces the whole object, so `pageMetadata` writes each whole.
4. `app/robots.ts` and `app/sitemap.ts` call `robotsRules` and `sitemapEntries`, which read `PUBLIC_PAGES`; the build writes both files once.
5. `app/opengraph-image.tsx` draws the card when the app is built. `generateImageMetadata` gives it the id `card.png`, so its address ends in `.png`, which the proxy's matcher skips. The metadata names that address with the site's origin: for the image file alone, Next.js would put a Vercel preview deployment's own address before it.
6. `StructuredData` writes its block into the HTML that the server sends, and keeps it when React takes the page over. A client-side navigation gets none.

**Why `robots.txt` allows a list and disallows the rest.** Anyone can read the file: a line for each signed-in page would tell them what the app holds. A section `/x/*` allows `/x`, `/x?…` and everything below `/x/`; an exact page allows `/x`, `/x?…` and its card under `/x/opengraph-image`. The longest rule that matches wins ([RFC 9309](https://www.rfc-editor.org/rfc/rfc9309), §2.2), so `Disallow: /` gives way to each.

**Why a block of structured data passes the Content Security Policy.** The browser never runs a `<script type="application/ld+json">`, so `script-src` does not apply to it (that policy allows inline scripts anyway, for Next.js). What protects the page is `serializeJsonLd`: it writes `<`, `>`, `&`, U+2028 and U+2029 as `\uXXXX`, so that no value can end the element or open a comment. React writes a script element that it creates in the browser through `innerHTML`, which the report-only Trusted Types policy of `lib/csp.ts` watches; so the element is only ever the server's.

What it does was built from the documentation of the installed Next.js 16.4.6 (`apps/web/node_modules/next/dist/docs/01-app/`): `03-api-reference/03-file-conventions/01-metadata/` (`robots.md`, `sitemap.md`, `opengraph-image.md`), `03-api-reference/04-functions/` (`generate-metadata.md`, with `metadataBase` and merging, and `generate-image-metadata.md`) and `02-guides/json-ld.md`.

## Edge cases handled

Tests are under `apps/web/src/`.

| Case | What happens | Test |
|---|---|---|
| A local, test or preview build | `robots.txt` disallows everything and names no sitemap; every page is `noindex` | `features/seo/robots.test.ts`: "%s: disallows everything and names no sitemap"; `app/seo-pages.test.ts`: "every page is as indexable as it may be" |
| `APP_ENV` unset, or written another way (`Production`) | Read as `local`: not indexed | `features/seo/indexing.test.ts`: "an unset or unknown environment is local" |
| A new page behind the sign-in | `noindex` without a line of its own | `app/seo-pages.test.ts` |
| A public page without a title, a description or a canonical address | The test names the page and what it lacks | `app/seo-pages.test.ts`: "finds what is wrong with a page that breaks the rules" |
| A page made public, or no longer public | The sitemap follows `PUBLIC_PAGES` | `features/seo/sitemap.test.ts`: "follows the list of public pages" |
| A public page that is in neither the sitemap nor `UNLISTED_PUBLIC_PAGES` | A test fails | `app/seo-pages.test.ts` |
| Sign-in and sign-up: public, not to be found | `noindex` and not in the sitemap, but crawlable, so that the `noindex` is read | `features/seo/metadata.test.ts`: "never indexes a public page that is not meant to be found"; `features/seo/robots.test.ts`: "lets a crawler fetch the public pages" |
| `pageMetadata` given the path of a page that is not public | Still `noindex` | `features/seo/metadata.test.ts`: "never indexes a page that is not public" |
| A path that is not one of this application | Refused with an error | `features/seo/address.test.ts`: "refuses %j", and generated paths that never leave the site |
| A preview deployment | Canonical addresses and cards name `APP_BASE_URL`, never the deployment's own address; nothing is indexed | `features/seo/metadata.test.ts`: "keeps the site's addresses", "Next.js would put a Vercel preview's own address" |
| `&` in a path of the sitemap | Escaped: the XML stays well formed | `features/seo/sitemap.test.ts`: "stays well-formed XML" |
| `</script>`, `<!--`, quotes, U+2028 or any script in structured data | Escaped, and read back unchanged | `features/seo/structured-data.test.tsx`: "writes %j", "holds that for any value" |
| A client-side navigation | No block is created in the browser | `features/seo/structured-data.test.tsx`: "is not created by the browser" |
| A crawler that is signed out | `robots.txt`, the sitemap and the card are not sent to sign in | `app/seo-card.test.tsx`: "is named card.png" |
| A name the card's font cannot draw | The test fails: `next/og` would fetch a font | `app/seo-card.test.tsx`: "drawn from the app's own name" |
| The app renamed (`pnpm init-template`) | The name is read from the layout; there is no second copy | `seo.build.test.ts` |
| A root layout without a `title.default` written out as a string | The build stops and says what to write | `seo.build.test.ts`: "is asked for in %j with what to write" |
| `APP_BASE_URL` with capitals, a default port or a final slash | Written in its one form, the origin | `lib/env.server.test.ts`: "is the origin of %j" |

## Extend it

### Make a page public and found

1. Add its path to `PUBLIC_PAGES` (`apps/web/src/lib/page-access.ts`): `/pricing`, or `/docs/*` for a section. The proxy and the page gate read the same list.
2. Add its route to `EXPECTED_PUBLIC_ROUTES` (`apps/web/src/lib/app-routes.testing.ts`): `lib/page-access.test.ts` fails until the two agree.
3. In its `page.tsx`, export `metadata` from `pageMetadata`, with the page's own path. A client component cannot export metadata: keep `page.tsx` a server component that renders it.
4. `robots.txt` and the sitemap need nothing: both read `PUBLIC_PAGES`. The sitemap lists a section by its root alone, so the root must be a page, and each page below it that a search should find needs an entry of its own (`/docs/install`).
5. Check it (below).

### A page that is public and must not be found

Add its entry of `PUBLIC_PAGES` to `UNLISTED_PUBLIC_PAGES` (`apps/web/src/features/seo/indexing.ts`), with the reason. It stays out of the sitemap and keeps `noindex`; it still needs its title and description, and `robots.txt` still lets it be fetched, or a crawler could not read the `noindex`.

### Pages made from data

For a route such as `/blog/[slug]`: add `/blog/*` to `PUBLIC_PAGES`; give the route `generateStaticParams`, since `pnpm build:check` fails a page rendered on demand, and `generateMetadata` that returns `pageMetadata` with the slug's own path; and in `app/sitemap.ts` return `sitemapEntries([...PUBLIC_PAGES, ...slugs.map((slug) => "/blog/" + slug)])`. Extend `app/seo-pages.test.ts`: it stops at a page that computes its metadata, and says so.

### A card of a page's own

Copy `app/opengraph-image.tsx` into the page's folder and draw what you want there, keeping the id `card.png`. Then pass `card: { path: "/pricing/opengraph-image/card.png", alt: "…" }` to `pageMetadata`: without it the page shows the site's card. A route group `(…)` or a parallel route in the path adds a suffix to the address, so read it in the build's route table.

### More structured data

`StructuredData` writes any plain value (no functions, no class instances: it crosses from a server component to a client one), such as a schema.org `Article`, `Product` or `FAQPage`. Nothing here checks it against schema.org.

### Check the result

```bash
pnpm --filter web exec vitest run src/features/seo src/app/seo-pages.test.ts src/app/seo-card.test.tsx \
  src/seo.build.test.ts src/lib/page-access.test.ts src/app/layout.test.tsx
pnpm build:check
```

The build's route table marks `/robots.txt` and `/sitemap.xml` as static, and lists `/opengraph-image/card.png` as prerendered. That build's environment is `local`, so its `robots.txt` disallows everything: the production answers are what the tests assert. On a deployed site, fetch the three addresses and read the `<head>` of a public page.

## Limits and cost

- Nothing is called, stored or sent, and no dependency is added.
- One sitemap file, without `lastModified`: it lists `PUBLIC_PAGES` and what you add. Google's limit is 50,000 addresses in one; past that, Next.js's `generateSitemaps` splits it.
- The card is drawn once per build, so its address does not change when the name or the line does: a service that keeps a copy of a card shows the old one until it fetches it again.

## What it does not do

It writes no landing, pricing or legal pages: those are each product's words. It adds no analytics, no consent banner, no `hreflang` for translations, no submission to a search engine and no structured data beyond the home page's.

## Evidence

`local`: the tests named above, and one production build of the web app with `APP_ENV=local`, served on this machine. No search engine or social network was asked about any page (`NOT RUN`), and the answers of a production build are asserted by tests alone.

```bash
pnpm --filter web exec vitest run src/features/seo src/app/seo-pages.test.ts src/app/seo-card.test.tsx src/seo.build.test.ts
```
