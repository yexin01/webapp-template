<!-- BEGIN:nextjs-agent-rules -->

## This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->

## Rendering baseline

Route files in `src/app` are Server Components that render static content and mount feature client components. API data loads in the browser (`useApi`, `useResource`). In `src/app` there is no Route Handler (`route.ts`), no Server Action (`"use server"`), and no server-side Clerk (`auth()`, anything from `@clerk/nextjs/server`); nothing that makes a route render per request: `cookies()`, `headers()`, `draftMode()`, `connection()`, `export const dynamic` or `revalidate`, `"use cache"`, `unstable_noStore`, or a page that reads its `searchParams` prop (a client component may call `useSearchParams()` inside a `<Suspense>` boundary). The proxy, `src/proxy.ts`, is outside `src/app` and keeps using Clerk's server API.

`src/rendering-baseline.test.ts` fails when `src/app` breaks this. Fetching on the server is a deliberate change: it needs an ADR and an edit to that test in the same change ([ADR-0004 §6](../../dev-docs/adr/0004-cycle-1-adopted-decisions.md), [docs/architecture.md](../../docs/architecture.md#frontend)).
A page a signed-out visitor may open says what it is for search engines with `pageMetadata` (`@/features/seo`); `src/app/seo-pages.test.ts` fails until it does ([docs/features/seo.md](../../docs/features/seo.md)). <!-- pack:seo -->

## Loading data and running actions

- A read loads through `useResource` (`src/lib/use-resource.ts`); a list the API pages with a cursor through `usePagedList` (`src/lib/use-paged-list.ts`). The key names everything the fetcher depends on (the tenant, an ID): the key alone decides when to fetch, so a fetcher needs no `useCallback`. The fetcher gets an `AbortSignal`: pass it on (`api.listProjects(orgId, cursor, { signal })`). A read that is no longer wanted (another tenant or user, Try again, leaving the page) is aborted, and nothing of it is shown.
- A control the user starts (a click, a submit) runs through `useAction` (`src/ui/use-action.ts`): it is disabled while it runs, a burst of clicks starts one run, and focus comes back to it when the run ends.
- A list panel takes Load more, Delete, its failure, its announcements and its focus moves from `useListPanel` (`src/ui/use-list-panel.ts`), renders inside `TenantScope` (`src/ui/tenant-scope.tsx`), which mounts it anew per user and tenant, and wraps itself in `PanelBoundary` (`src/ui/panel-boundary.tsx`). The reference is `src/features/projects/projects-panel.tsx`; `pnpm new:module` generates the same from `scripts/templates/module/web/panel.tsx.tmpl`.
- A form's text input is `TextField` (`src/ui/text-field.tsx`). A choice of one value from a few, in a form or out of one, is `SelectField` (`src/ui/select-field.tsx`): `src/no-own-select.test.ts` fails when a page writes a `<select>` of its own. Place a rejected submission's messages with `inputErrors(error, fields, main)`: the API's issue for a field goes next to it, any other issue in `FormError`, an input error without issues next to the main field; when it returns null, show the error with `ErrorState`.
- A moment the API answered is `Instant` (`src/ui/instant.tsx`), in a row and in a sentence: a `<time>` with the reader's own date and time. A number is written in English, as the words around it are: `toLocaleString("en-US")`.
- A link to an address that is not the app's (a person's, a page's, a model's or a provider's) is `OutsideLink` (`src/ui/outside-link.tsx`): a new tab, nothing told to the other site, and words for a screen reader. Make only web addresses links.
- Text that a person, a document or a web page wrote may read right to left: the element that holds it has `dir="auto"`, and such a name inside an English sentence is in a `<bdi>`. A list (`ul`, `ol`) has `dir="auto"` too; a browser reads its direction from an item that has no `dir` of its own, so leave the first item with words without one. The rest of the interface is English and left to right.
- Retry policy. A read never retries by itself: the user retries with Try again. The only automatic retry is the API client's single silent token refresh after a 401, and only with a fresh token of the same session (`sid`): at an account switch the 401 stands (AUTH-06; `src/lib/api/client.ts`). An action is neither retried nor aborted by `useAction`: when its component unmounts, its result is dropped, and a mutation sent twice can take effect twice. An action that sends several requests in turn stops before the next one once its component is gone (Run all on the integrations page: an account switch mounts the page's panel anew, so nothing more goes out with the next user's token). The integrations page goes one step further for its checks, whose result is only for that page: it aborts the check under way when it is gone, and from then on the browser stops waiting and sends nothing more for it (the server finishes what it started; confirmed by the owner on 2026-12-12, [ADR-0005 §25](../../dev-docs/adr/0005-improvement-round-adopted-decisions.md)). Offline, a request fails with `NETWORK_ERROR` and the screen offers Try again. Every request has a deadline (`src/lib/api/deadlines.ts`: 30 s, 90 s for calls that reach a provider).

## Tests

- Wait for what an effect does (`await waitFor(() => expect(...))`) when the render before it came from a promise settled outside `act()`: `findBy*` can return before React runs the effect.
