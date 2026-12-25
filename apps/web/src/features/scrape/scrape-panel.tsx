"use client";

import { useId, useRef, useState, type FormEvent, type Ref } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError, type FormErrors } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { OutsideLink } from "@/ui/outside-link";
import { PanelBoundary } from "@/ui/panel-boundary";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";
import { FormError, inputErrors, TextField } from "@/ui/text-field";
import { useAction } from "@/ui/use-action";
import { typedOn, useFocusAfterRender } from "@/ui/use-focus-after-render";

import styles from "./scrape.module.css";

/** As the API takes it (apps/api scrape domain). */
const MAX_ADDRESS = 2048;
/** Nothing is wrong with what was entered. */
const NO_ERRORS: FormErrors<"url"> = { fields: {}, form: null };

type Kind = "page" | "pages";
type Outcome = { kind: "page"; page: Schemas["WebPage"] } | { kind: "pages"; found: Schemas["SitePageList"] };
const RUNNING: Record<Kind, string> = { page: "Reading…", pages: "Listing…" };

/**
 * Reads the web page a user names, as text, or lists the pages of its site. Mounts anew per signed-in user and tenant,
 * so nothing the previous one read stays on screen after a switch.
 */
export function ScrapePanel() {
  return (
    <div className="stack">
      <div className="page-heading">
        <h1>Read a web page</h1>
      </div>
      <TenantScope loading="Loading…">
        {(orgId) => (
          <PanelBoundary>
            <Reader orgId={orgId} />
          </PanelBoundary>
        )}
      </TenantScope>
    </div>
  );
}

function Reader({ orgId }: { orgId: string | null }) {
  const api = useApi();
  const [address, setAddress] = useState("");
  const [errors, setErrors] = useState(NO_ERRORS);
  // The last request that was answered: it stays on screen until the next one is. `nth` makes each a new card.
  const [outcome, setOutcome] = useState<(Outcome & { nth: number }) | null>(null);
  const [failure, setFailure] = useState<{ error: unknown; kind: Kind; url: string } | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const readButton = useRef<HTMLButtonElement>(null);
  const listButton = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  // One action for both buttons: one request at a time.
  const request = useAction(async (kind: Kind, url: string): Promise<Outcome> => {
    setErrors(NO_ERRORS);
    setFailure(null);
    // The line that says it is under way says so to a screen reader too.
    setAnnouncement("");
    return kind === "page"
      ? { kind, page: await api.scrapePage(orgId, url) }
      : { kind, found: await api.listSitePages(orgId, url) };
  });
  const [running, setRunning] = useState<Kind>("page");
  // Declared after useAction, whose move back to the button comes first: this one then takes focus to the result.
  const focusAfterRender = useFocusAfterRender();

  async function start(kind: Kind, url = address.trim()) {
    // Counted here, as the API counts it: a field that cut a paste would send another address, and say nothing.
    const wrong = !url
      ? "Enter a web address."
      : [...url].length > MAX_ADDRESS && `Use at most ${MAX_ADDRESS.toLocaleString("en-US")} characters.`;
    if (wrong) {
      setErrors({ fields: { url: wrong }, form: null });
      return;
    }
    setRunning(kind);
    const origin = document.activeElement;
    const typed = typedOn(origin);
    const result = await request.run(kind, url);
    if (!result) return;
    if (result.ok) {
      const value = result.value;
      setOutcome((last) => ({ ...value, nth: (last?.nth ?? 0) + 1 }));
      setAnnouncement(value.kind === "page" ? pageSummary(value.page) : listSummary(value.found));
      if (origin && !typed()) focusAfterRender(() => heading.current, origin);
      return;
    }
    // What the server said about the address goes next to it; any other failure to the shared error view. The
    // address stays in the field, so nothing is lost if the session expired (FE-04).
    const placed = inputErrors(result.error, ["url"], "url");
    if (placed) setErrors(placed);
    else setFailure({ error: result.error, kind, url });
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void start("page");
  }

  const busy = (kind: Kind) => request.pending && running === kind;
  const notSetUp = failure?.error instanceof ApiError && failure.error.code === "NOT_CONFIGURED";

  return (
    // The boundary's own element is one child of the page's stack, so the cards in here get their own.
    <div className="stack">
      <section className="card">
        <p className="muted">
          The text of a public web page as Markdown, or the pages of its site. Only addresses on the public
          web are read, and only where the site&apos;s rules (robots.txt) allow it.
        </p>
        <form className="inline-form" onSubmit={submit} noValidate>
          <TextField
            label="Web address"
            type="url"
            inputMode="url"
            placeholder="https://example.com/"
            value={address}
            onChange={setAddress}
            error={errors.fields.url}
            autoComplete="url"
          >
            <button
              ref={readButton}
              type="submit"
              className="button button-primary"
              disabled={request.pending}
            >
              {busy("page") ? "Reading…" : "Read page"}
            </button>
            <button
              ref={listButton}
              type="button"
              className="button"
              onClick={() => void start("pages")}
              disabled={request.pending}
            >
              {busy("pages") ? "Listing…" : "List the site's pages"}
            </button>
          </TextField>
          <FormError message={errors.form} />
        </form>
      </section>
      {/* Stays mounted, so each result is read. */}
      <p className="visually-hidden" role="status" aria-live="polite">
        {announcement}
      </p>
      {request.pending && <LoadingState label={RUNNING[running]} />}
      {notSetUp && (
        <p className="notice notice-warning" role="alert">
          Reading web pages is not set up in this deployment: it is turned off (SCRAPE_MODE=disabled), or the
          provider refused the server&apos;s key or request.
        </p>
      )}
      {failure && !notSetUp && (
        <ErrorState
          error={failure.error}
          onRetry={() => {
            // Try again goes away with its error (FE-09): focus moves to the button that started the request.
            (failure.kind === "page" ? readButton : listButton).current?.focus();
            void start(failure.kind, failure.url);
          }}
        />
      )}
      {outcome?.kind === "page" && <PageRead key={outcome.nth} page={outcome.page} headingRef={heading} />}
      {outcome?.kind === "pages" && (
        <SitePages key={outcome.nth} found={outcome.found} headingRef={heading} />
      )}
    </div>
  );
}

const count = (n: number, noun: string) => `${n} ${noun}${n === 1 ? "" : "s"}`;

/** A page that was cut before any of its text was reached is not a page without text. */
const NONE_READ = "None of the page's text could be read.";

/** What a screen reader is told of a page that was read: the state that applies, not only a number. */
function pageSummary(page: Schemas["WebPage"]): string {
  if (page.needs_javascript) return "This page needs JavaScript, so no text was read.";
  if (!page.markdown) return page.truncated ? NONE_READ : "The page has no text.";
  return `Read ${count(page.words, "word")}${page.truncated ? ", the first part only" : ""}.`;
}

/** A list that was cut before any page was found is not a site without pages. */
const NONE_FOUND = "No page was found in what could be read";

function listSummary({ pages, source, truncated }: Schemas["SitePageList"]): string {
  if (truncated && pages.length === 0) return `${NONE_FOUND}.`;
  if (truncated) {
    return `Listed the first ${count(pages.length, source === "links" ? "link" : "page")} only.`;
  }
  return `Found ${count(pages.length, "page")}.`;
}

/** Where a link leads, to stand beside what the site calls it: a page may name a link after another site. */
function hostOf(url: string): string | null {
  return /^https?:\/\//.test(url) && URL.canParse(url) ? new URL(url).host : null;
}

/**
 * A link to an address a site gave. It is followed only when it is a web address, sends no referrer and vouches for
 * nothing; anything else is shown as text (SCR-07).
 */
function ExternalLink({ url, text }: { url: string; text?: string }) {
  // What the site calls its link keeps its own direction, apart from the line it stands in.
  const words = <bdi>{text || url}</bdi>;
  if (!/^https?:\/\//.test(url)) return <span className={styles.external}>{words}</span>;
  return (
    <OutsideLink className={styles.external} href={url}>
      {words}
    </OutsideLink>
  );
}

/** A page's text is the site's: it is shown as text, never as markup. */
function PageRead({ page, headingRef }: { page: Schemas["WebPage"]; headingRef: Ref<HTMLHeadingElement> }) {
  const textId = useId();
  const [copied, setCopied] = useState("");
  const copy = useAction((text: string) => navigator.clipboard.writeText(text));

  async function onCopy() {
    setCopied("");
    const result = await copy.run(page.markdown);
    if (result) setCopied(result.ok ? "Copied." : "Copying did not work. Select the text and copy it.");
  }

  return (
    <article className="card" aria-labelledby={`${textId}-title`}>
      <h2 id={`${textId}-title`} ref={headingRef} tabIndex={-1} className={styles.external} dir="auto">
        {page.title || "Untitled page"}
      </h2>
      <p className="muted">
        <ExternalLink url={page.final_url} /> · {count(page.words, "word")}
        {page.language && ` · ${page.language}`} · read {new Date(page.fetched_at).toLocaleString()}
      </p>
      {page.description && (
        <p className={styles.external} dir="auto">
          {page.description}
        </p>
      )}
      {page.truncated && page.markdown && (
        <p className="notice notice-warning">
          The page is longer than what is read: this is its first part only.
        </p>
      )}
      {page.truncated && !page.markdown && (
        <p className="notice notice-warning">{NONE_READ} It is too large, or reading it took too long.</p>
      )}
      {page.needs_javascript && (
        <p className="notice notice-warning">
          This page holds no text until its scripts run, so there is nothing to read here. The Firecrawl
          provider loads pages in a browser: whoever runs this app can set SCRAPE_PROVIDER=firecrawl.
        </p>
      )}
      {!page.markdown && !page.needs_javascript && !page.truncated && (
        <p className="muted">The page has no text.</p>
      )}
      {page.markdown && (
        <>
          <h3 id={textId}>Text (Markdown)</h3>
          <button
            type="button"
            className="button button-small"
            onClick={() => void onCopy()}
            disabled={copy.pending}
          >
            Copy text
          </button>
          <span className="muted" role="status">
            {" "}
            {copied}
          </span>
          {/* A region that scrolls is reachable by keyboard. */}
          <pre className={styles.text} dir="auto" tabIndex={0} role="region" aria-labelledby={textId}>
            {page.markdown}
          </pre>
        </>
      )}
      {page.links.length > 0 && (
        <details>
          <summary>Links ({page.links.length})</summary>
          <ul className={styles.links}>
            {page.links.map((link) => {
              const host = link.text ? hostOf(link.url) : null;
              return (
                <li key={link.url}>
                  <ExternalLink url={link.url} text={link.text} />
                  {host && <span className="muted"> ({host})</span>}
                </li>
              );
            })}
          </ul>
        </details>
      )}
    </article>
  );
}

function SitePages({
  found,
  headingRef,
}: {
  found: Schemas["SitePageList"];
  headingRef: Ref<HTMLHeadingElement>;
}) {
  const titleId = useId();
  return (
    <section className="card" aria-labelledby={titleId}>
      <h2 id={titleId} ref={headingRef} tabIndex={-1}>
        Pages of the site
      </h2>
      {/* The list stays while another address is asked for, so it says which one it is for. */}
      <p className={`muted ${styles.external}`}>
        <bdi>{found.url}</bdi>
      </p>
      {found.pages.length === 0 ? (
        <p className={found.truncated ? "notice notice-warning" : "muted"}>
          {found.truncated
            ? `${NONE_FOUND}, and not all of the site was read.`
            : "The site names no pages, and the page at this address links to none of its own."}
        </p>
      ) : (
        <>
          <p className="muted">
            {count(found.pages.length, "page")},{" "}
            {found.source === "sitemap"
              ? "from the site's sitemap"
              : "from the links of the page at this address"}
            .
          </p>
          {found.truncated && <p className="notice">There are more than are listed here.</p>}
          <ul className={styles.links}>
            {found.pages.map((url) => (
              <li key={url}>
                <ExternalLink url={url} />
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
