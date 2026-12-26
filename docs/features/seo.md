# Public pages for search engines

A search engine is shown the public pages of the web app and asked to leave the rest alone, and a link to one of them shows as a card. Pack `seo` (aliases `sitemap`, `robots`, `open-graph`), requirements SEO-01 to SEO-05 (§10.15 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

Take this to be found by search engines and shown as a card when shared. It writes no page of its own.
For sections on the home page and pages for terms and privacy, take [Public site](site.md). <!-- pack:site -->

**`robots.txt` and `noindex` ask a crawler to stay out; they keep nobody out.** What is behind the sign-in is kept there by the sign-in, which this pack does not change.

## What it does

- `/robots.txt`: a production build lets a crawler fetch the public pages and what draws them, asks it to leave everything else alone, and names the sitemap. Any other build asks it to leave the whole site alone.
- `/sitemap.xml`: the public pages meant to be found (a section of pages by its root alone), as whole addresses of your site.
- Every page says `noindex, nofollow`, from the root layout. A public page takes that back with `pageMetadata`, in a production build.
- A public page's title, description, canonical address, and Open Graph and Twitter tags, with a card of 1200 by 630 drawn from the app's name and one line when the app is built.
- `Organization` and `WebSite` structured data (JSON-LD) on the home page.

In the template the public pages are `/`, `/sign-in` and `/sign-up`. The home page is in the sitemap and may be indexed. The sign-in and sign-up forms have a title, a description and a card, but are neither listed nor indexed.
With the public site's pack, `/privacy` and `/terms` are public too, and are listed and may be indexed as the home page is. <!-- pack:site -->

It adds no API route, no table and no setting, collects nothing, and adds nothing to the Content Security Policy.

## Use it

### Settings

| What | Where it is set | Default |
|---|---|---|
| The site's address | `APP_BASE_URL`, an origin: every address the pack writes begins with it. Required when `APP_ENV` is `preview` or `production`, and `https` in production | `http://localhost:3000` |
| Whether the site may be indexed | `APP_ENV`: only `production`. Unset on Vercel, it comes from `VERCEL_ENV`, so a Production deployment is indexed ([a project that is not launched yet](#a-project-that-is-not-launched-yet)) | `local` |
| The app's name | `title.default` of the root layout's `metadata`, where `pnpm init-template` puts your product's name | |
| The card's second line | `CARD.line` in `apps/web/src/features/seo/card.tsx` | `Sign in to get started.` |

The web build fixes all four: after a change, build (deploy) again.

The card is drawn with the font that `next/og` ships. For a character the font lacks, in the name or the line, `next/og` asks Google Fonts while it draws (for an emoji, the jsDelivr CDN), a fetch that SEO-04 rules out. `apps/web/src/app/seo-card.test.tsx` draws the card from your app's name and fails on any fetch.

### A project that is not launched yet

Write the home page's headline and the sentence under it first (`LEAD` in `apps/web/src/app/page.tsx`): the sentence is also the page's description, which search results and the cards of its links show. Both describe the template until you change them, and no check reads the sentence.
`pnpm check:placeholders` names the headline while it is the template's. <!-- pack:site -->

A Vercel Production deployment is a production build: its home page may be indexed as soon as it answers. `APP_ENV=preview` on the Production scope stops that, and changes much more with it. Its integrations run `sandbox` or `mock` ([modes](../integrations.md#modes)): `live` is refused, and so is a live Clerk key, so people sign in on a development instance. `APP_BASE_URL` and `API_ORIGIN` may be `http`. The API serves its OpenAPI document at `/api/v1/openapi.json`, the `/integrations` checks are on by default for the operators that `DIAGNOSTICS_OPERATOR_IDS` names, a sign-in refused for its address says which origin to add, and what the app reports about itself is tagged `preview`. Set it for a staging project only ([environments](../deployment.md#environments)).

To keep a Production deployment out of search and change nothing else, write `apps/web/src/app/robots.ts` like this until the launch:

```ts
import type { MetadataRoute } from "next";

/** Not launched yet: every crawler is asked to fetch nothing. At the launch, return robotsRules() again. */
export default function robots(): MetadataRoute.Robots {
  return { rules: { userAgent: "*", disallow: "/" } };
}
```

A crawler that follows `robots.txt` then fetches no page, as with a preview build. It may still list the bare address of a page that something links to ([what it does not do](#what-it-does-not-do)).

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
  jsdom@30.1.3
  next@16.5.1
  react@19.3.1
  react-dom@19.3.1
  vitest@5.1.2
```

The files import each other through `@/`, which stands for `src/`: give your TypeScript and test configuration that alias. In an app without a `src` folder, put them beside `app/`, where `@/` stands for the app's own folder. The tests of the sitemap and of the structured data run in `jsdom`, as their first line says, so it is a development dependency.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `lib/env.ts` | The template's public settings. The file imports nothing, so it can be copied as it is where you have none of that name | `publicEnv` with `appEnv` (`production` in the production build alone), `siteOrigin` (your site's origin) and `siteName`. Where you have a settings module, add the three to it |
| `lib/page-access.ts` | The one list of public pages, which the template's proxy and page gate read | `PUBLIC_PAGES` (`/x/*` is a section) and `isPublicPage`. The copied list is the template's: leave only the pages you have, since the sitemap names each of them. Let your own sign-in gate read the same list. The copied files name the template's sign-in paths: where yours differ, key `UNLISTED_PUBLIC_PAGES` (`indexing.ts`) by yours, and change `/sign-in/*` and `/sign-up/*` in `indexing.test.ts` and `sitemap.test.ts` |
| `app/not-found.tsx` | Its `metadata` merges `rootMetadata` | Do the same, and write the page if you have none: a 404 page whose metadata names no card gets the one of `app/opengraph-image.tsx`, on a Vercel preview at the preview's own address |
| `next.config.ts` | `loadServerEnv`, which validates `APP_BASE_URL` | In its `env` block, `NEXT_PUBLIC_APP_ENV`, `NEXT_PUBLIC_SITE_ORIGIN` (an origin: no path) and `NEXT_PUBLIC_SITE_NAME`, which `siteNameFromLayout` of `seo.build.ts` reads from your root layout |
| `app/layout.tsx` | `title: { default, template }` in `metadata` | Merge what `rootMetadata` returns into your `metadata`, with `Object.assign`. Its `title` needs that form: `{ default: "Your app", template: "%s · Your app" }` |
| Each public page | | `export const metadata` from `pageMetadata`, with the page's title, description and path. On the home page, `StructuredData` with `siteStructuredData` |
| What guards your pages (`proxy.ts` or middleware) | Clerk's middleware | Let `/robots.txt`, `/sitemap.xml` and `/opengraph-image/card.png` through without a sign-in, or a crawler is sent to sign in |
| Routes of your own that fill a public page | Nothing: the pack has no API module | A refusal raised as `DomainError` needs the handlers of [What the template does around every feature](README.md#what-the-template-does-around-every-feature) |

The copied `PUBLIC_PAGES` names the template's legal pages: take `/privacy` and `/terms` out unless you have them. <!-- pack:site -->

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `app/seo-pages.test.ts` | It walks the template's routes (`lib/app-routes.testing.ts`) | Every page but your public ones is `noindex` in every environment, and each public page has a title, a description, a canonical address and its cards |
| `app/seo-card.test.tsx` | It loads the template's proxy and mocks Clerk | The card is a PNG of 1200 by 630 drawn with nothing fetched, and what guards your pages lets its address through |
| `seo.build.test.ts` | It reads the template's root layout | `siteNameFromLayout` reads your layout |
| `features/seo/robots.test.ts` | It names the template's signed-in pages | No page behind your sign-in, and no API address, may be fetched under the rules |
| `apps/web/e2e/seo.spec.ts` | It uses this app's browser harness and its list of public routes | Ask your built, served app, signed out, for the three addresses and each public page |

## How it works

1. `next.config.ts` hands the pages two public values when it builds: `NEXT_PUBLIC_SITE_ORIGIN`, the origin of `APP_BASE_URL` as `lib/env.server.ts` validates it, and `NEXT_PUBLIC_SITE_NAME`, which `seo.build.ts` reads from the root layout. `next start` does not read the layout again: the build holds both.
2. The root layout merges `rootMetadata` into its own: `metadataBase`, `noindex, nofollow`, and the site's card.
3. A public page's `pageMetadata` adds the rest, and says `index, follow` when the build is a production one, the page is public and it is not in `UNLISTED_PUBLIC_PAGES`. Next.js merges a page's metadata into its layouts' one level deep: a page that sets `robots`, `openGraph` or `twitter` replaces the whole object, so `pageMetadata` writes each whole.
4. `app/robots.ts` and `app/sitemap.ts` call `robotsRules` and `sitemapEntries`, which read `PUBLIC_PAGES`; the build writes both files once.
5. `app/opengraph-image.tsx` draws the card when the app is built. `generateImageMetadata` gives it the id `card.png`, so its address ends in `.png`, which the proxy's matcher skips. The metadata names that address with the site's origin: for the image file alone, Next.js would put a Vercel preview deployment's own address before it. A 404 page's metadata is a level of its own over the root's image file, so `app/not-found.tsx` merges `rootMetadata` too.
6. `StructuredData` writes its block into the HTML that the server sends, and keeps it when React takes the page over. A client-side navigation gets none.

**Why `robots.txt` allows a list and disallows the rest.** Anyone can read the file: a line for each signed-in page would tell them what the app holds. A section `/x/*` allows `/x`, `/x?…` and everything below `/x/`; an exact page allows `/x`, `/x?…` and its card under `/x/opengraph-image`. The longest rule that matches wins ([RFC 9309](https://www.rfc-editor.org/rfc/rfc9309), §2.2), so `Disallow: /` gives way to each.

**Why a block of structured data passes the Content Security Policy.** The browser never runs a `<script type="application/ld+json">`, so `script-src` does not apply to it (that policy allows inline scripts anyway, for Next.js). What protects the page is `serializeJsonLd`: it writes `<`, `>`, `&`, U+2028 and U+2029 as `\uXXXX`, so that no value can end the element or open a comment. React writes a script element that it creates in the browser through `innerHTML`, which the report-only Trusted Types policy of `lib/csp.ts` watches; so the element is only ever the server's.

What it does was built from the documentation that came with Next.js 16.4.6, the version installed when the pack was written. The installed version keeps those pages under `apps/web/node_modules/next/dist/docs/app/`: `api-reference/file-conventions/metadata/` (`robots.md`, `sitemap.md`, `opengraph-image.md`), `api-reference/functions/` (`generate-metadata.md`, with `metadataBase` and merging, and `generate-image-metadata.md`) and `guides/json-ld.md`.

## Edge cases handled

Tests are under `apps/web/src/`.

| Case | What happens | Test |
|---|---|---|
| A local, test or preview build | `robots.txt` disallows everything and names no sitemap; every page is `noindex` | `features/seo/robots.test.ts`: "%s: disallows everything and names no sitemap"; `app/seo-pages.test.ts`: "every page is as indexable as it may be" |
| `APP_ENV` unset | On Vercel it comes from `VERCEL_ENV`: a Production deployment is indexed, a Preview one is not. Elsewhere it is `local`: not indexed | `lib/env.server.test.ts`: "takes an unset APP_ENV from the platform", "accepts %o as %s" |
| `APP_ENV` written another way (`Production`) | The web build stops and names the values it takes | `lib/env.server.test.ts`: "rejects %o" |
| A new page behind the sign-in | `noindex` without a line of its own | `app/seo-pages.test.ts` |
| A public page without a title, a description or a canonical address | The test names the page and what it lacks | `app/seo-pages.test.ts`: "finds what is wrong with a page that breaks the rules" |
| A page made public, or no longer public | The sitemap follows `PUBLIC_PAGES` | `features/seo/sitemap.test.ts`: "follows the list of public pages" |
| A public page that is in neither the sitemap nor `UNLISTED_PUBLIC_PAGES` | A test fails | `app/seo-pages.test.ts` |
| Sign-in and sign-up: public, not to be found | `noindex` and not in the sitemap, but crawlable, so that the `noindex` is read | `features/seo/metadata.test.ts`: "never indexes a public page that is not meant to be found"; `features/seo/robots.test.ts`: "lets a crawler fetch the public pages" |
| `pageMetadata` given the path of a page that is not public | Still `noindex` | `features/seo/metadata.test.ts`: "never indexes a page that is not public" |
| A path that is not one of this application | Refused with an error | `features/seo/address.test.ts`: "refuses %j", and generated paths that never leave the site |
| A preview deployment | Canonical addresses and cards name `APP_BASE_URL`, never the deployment's own address, on the 404 page too; nothing is indexed | `features/seo/metadata.test.ts`: "keeps the site's addresses", "Next.js would put a Vercel preview's own address"; `app/seo-card.test.tsx`: "on the 404 page" |
| `&` in a path of the sitemap | Escaped: the XML stays well formed | `features/seo/sitemap.test.ts`: "stays well-formed XML" |
| `</script>`, `<!--`, quotes, U+2028 or any script in structured data | Escaped, and read back unchanged | `features/seo/structured-data.test.tsx`: "writes %j", "holds that for any value" |
| A client-side navigation | No block is created in the browser | `features/seo/structured-data.test.tsx`: "is not created by the browser" |
| A crawler that is signed out | `robots.txt`, the sitemap and the card are not sent to sign in | `app/seo-card.test.tsx`: "is named card.png" |
| A name the card's font cannot draw | The test fails: `next/og` would fetch a font | `app/seo-card.test.tsx`: "drawn from the app's own name" |
| The app renamed (`pnpm init-template`) | The name is read from the layout when the web app is built: these pages keep no copy of it | `seo.build.test.ts` |
| A root layout without a `title.default` written out as a string | The build stops and says what to write | `seo.build.test.ts`: "is asked for in %j with what to write" |
| `APP_BASE_URL` with capitals, a default port or a final slash | Written in its one form, the origin | `lib/env.server.test.ts`: "is the origin of %j" |
| The app built and served, asked by nobody signed in | `robots.txt`, the sitemap and each public page's card answer; canonical and card addresses are on `APP_BASE_URL`; each page behind the sign-in says `noindex` | `apps/web/e2e/seo.spec.ts` (the account-free tier: a test build, so `robots.txt` disallows everything there) |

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

For pages such as `/blog/<slug>`, made when the app is built from data in the repository (a page does not fetch the API: [rendering](../architecture.md)):

1. Add `/blog/*` to `PUBLIC_PAGES`, and `/blog` and `/blog/[slug]` to `EXPECTED_PUBLIC_ROUTES` (`apps/web/src/lib/app-routes.testing.ts`), which lists them in sorted order.
2. Write the four files below. The section needs a page of its own at `/blog`: `/blog/*` covers it, and the sitemap lists a section by its root.
3. Keep a slug to lowercase letters, digits and hyphens.

```ts
// apps/web/src/app/blog/posts.ts
export const POSTS = [{ slug: "hello", title: "Hello", description: "The first post.", text: "Hello." }];
```

```tsx
// apps/web/src/app/blog/page.tsx
import Link from "next/link";

import { pageMetadata } from "@/features/seo";

import { POSTS } from "./posts";

export const metadata = pageMetadata({
  title: "Blog",
  description: "News about the product.",
  path: "/blog",
});

export default function BlogPage() {
  return (
    <section>
      <h1>Blog</h1>
      <ul>
        {POSTS.map(({ slug, title }) => (
          <li key={slug}>
            <Link href={`/blog/${encodeURIComponent(slug)}`}>{title}</Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
```

```tsx
// apps/web/src/app/blog/[slug]/page.tsx
import { notFound } from "next/navigation";

import { pageMetadata } from "@/features/seo";

import { POSTS } from "../posts";

type Props = { params: Promise<{ slug: string }> };

export function generateStaticParams() {
  return POSTS.map(({ slug }) => ({ slug }));
}

async function post({ params }: Props) {
  const { slug } = await params;
  return POSTS.find((entry) => entry.slug === slug) ?? notFound();
}

export async function generateMetadata(props: Props) {
  const { slug, title, description } = await post(props);
  return pageMetadata({ title, description, path: `/blog/${encodeURIComponent(slug)}` });
}

export default async function PostPage(props: Props) {
  const { title, text } = await post(props);
  return (
    <article>
      <h1>{title}</h1>
      <p>{text}</p>
    </article>
  );
}
```

```ts
// apps/web/src/app/sitemap.ts
import type { MetadataRoute } from "next";

import { sitemapEntries } from "@/features/seo";
import { PUBLIC_PAGES } from "@/lib/page-access";

import { POSTS } from "./blog/posts";

export default function sitemap(): MetadataRoute.Sitemap {
  const posts = POSTS.map(({ slug }) => `/blog/${encodeURIComponent(slug)}`);
  return sitemapEntries([...PUBLIC_PAGES, ...posts]);
}
```

`generateStaticParams` is there because `pnpm build:check` fails a page rendered on demand: it names at least one post. `app/seo-pages.test.ts` reads the post's page at every address it names and the sitemap from `app/sitemap.ts`, so it needs no change.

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
- One sitemap file, without `lastModified`: it lists `PUBLIC_PAGES` and what you add. Google's limit is 50,000 addresses in one. Past that, Next.js's `generateSitemaps` splits it, but then serves `/sitemap/<id>.xml` and no `/sitemap.xml`: `robots.ts` must then allow `/sitemap/` and name each part, and the tests that expect one file change with it.
- The card is drawn once per build, so its address does not change when the name or the line does: a service that keeps a copy of a card shows the old one until it fetches it again.

## What it does not do

It writes no landing, pricing or legal pages: those are each product's words. It adds no analytics, no consent banner, no `hreflang` for translations, no submission to a search engine and no structured data beyond the home page's.

It does not keep an address out of a search engine's list. A search engine that finds a link to a disallowed page, one behind the sign-in for instance, may list the bare address: it fetches nothing of the page, so it reads neither its content nor its `noindex`.

## Evidence

`local`: the tests named above, the browser tests of `apps/web/e2e/seo.spec.ts` against a served test build (`pnpm test:e2e`), and two production builds of the web app with `APP_ENV=local` on this machine: one was served and asked for the three addresses and the public pages, the other's 404 page was read for its card's address. No search engine or social network was asked about any page (`NOT RUN`), and what a production deployment answers is asserted by tests alone.

```bash
pnpm --filter web exec vitest run src/features/seo src/app/seo-pages.test.ts src/app/seo-card.test.tsx src/seo.build.test.ts
```
