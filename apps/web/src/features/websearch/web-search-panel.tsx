"use client";

import { useId, useRef, useState, type FormEvent } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError, type FormErrors } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { OutsideLink } from "@/ui/outside-link";
import { PanelBoundary } from "@/ui/panel-boundary";
import { EmptyState, ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";
import { FormError, inputErrors, TextField } from "@/ui/text-field";
import { useAction } from "@/ui/use-action";
import { typedOn, useFocusAfterRender } from "@/ui/use-focus-after-render";

import styles from "./web-search.module.css";

/** As the API counts them: code points, in NFC, once each run of whitespace is one space. */
const MAX_QUERY = 400;
/** What the API reads before it normalizes: a longer text is refused there, and so is not cut here. */
const MAX_TYPED = 4000;
const RESULTS = 8;

/** Nothing is wrong with what was entered. */
const NO_ERRORS: FormErrors<"query"> = { fields: {}, form: null };
const aboutQuery = (message: string): FormErrors<"query"> => ({ fields: { query: message }, form: null });

/** The last search that was answered: it stays on screen when the next one fails. */
type Found = { query: string; results: Schemas["WebSearchResult"][] };

/**
 * Search the web. Mounts anew per signed-in user and tenant, so nothing the previous one searched for stays on
 * screen after a switch. A failure while rendering shows a message in its place, and the rest of the page stays
 * (FE-08).
 */
export function WebSearchPanel() {
  return (
    <div className="stack">
      <div className="page-heading">
        <h1>Web search</h1>
      </div>
      <TenantScope loading="Loading web search…">
        {(orgId) => (
          <PanelBoundary>
            <Search orgId={orgId} />
          </PanelBoundary>
        )}
      </TenantScope>
    </div>
  );
}

function Search({ orgId }: { orgId: string | null }) {
  const api = useApi();
  const headingId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const submit = useRef<HTMLButtonElement>(null);
  const [query, setQuery] = useState("");
  const [errors, setErrors] = useState(NO_ERRORS);
  const [failure, setFailure] = useState<unknown>(null);
  const [found, setFound] = useState<Found | null>(null);
  // Whether the latest submit was answered: only then are its results announced, so that a refused query, or one that
  // failed, does not read out the earlier ones.
  const [answered, setAnswered] = useState(false);
  const search = useAction((text: string) => api.webSearch(orgId, { query: text, count: RESULTS }));
  // Declared after useAction, whose move back to the button comes first: this one then takes focus to the results.
  const focusAfterRender = useFocusAfterRender();

  async function run() {
    const text = query.replace(/\s+/gu, " ").trim();
    setFailure(null);
    setAnswered(false);
    if (!text) {
      setErrors(aboutQuery("Enter something to search for."));
      return;
    }
    if ([...text.normalize("NFC")].length > MAX_QUERY) {
      setErrors(aboutQuery(`Use at most ${MAX_QUERY} characters.`));
      return;
    }
    setErrors(NO_ERRORS);
    const origin = document.activeElement;
    const typed = typedOn(origin);
    const answer = await search.run(text);
    if (!answer) return;
    if (answer.ok) {
      setFound({ query: text, results: answer.value.results });
      setAnswered(true);
      if (origin && !typed()) focusAfterRender(() => heading.current, origin);
      return;
    }
    // What the server said about the query goes next to it; any other failure to the views below.
    const placed = inputErrors(answer.error, ["query"], "query");
    if (placed) setErrors(placed);
    else setFailure(answer.error);
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void run();
  }

  const notSetUp = failure instanceof ApiError && failure.code === "NOT_CONFIGURED";

  return (
    <div className="stack">
      <section className="card" aria-label="Search the web">
        <form className="inline-form" role="search" onSubmit={onSubmit} noValidate>
          <TextField
            label="Search for"
            value={query}
            onChange={setQuery}
            error={errors.fields.query}
            type="search"
            enterKeyHint="search"
            maxLength={MAX_TYPED}
            autoComplete="off"
            dir="auto"
          >
            <button ref={submit} type="submit" className="button button-primary" disabled={search.pending}>
              {search.pending ? "Searching…" : "Search"}
            </button>
          </TextField>
          <FormError message={errors.form} />
        </form>
        {/* Stays mounted, so each result is read. */}
        <p className="visually-hidden" role="status" aria-live="polite">
          {answered && found ? howMany(found) : ""}
        </p>
        {search.pending && <LoadingState label="Searching…" />}
        {notSetUp && (
          <p className="notice notice-warning" role="alert">
            Web search is not set up in this deployment: it is turned off (WEBSEARCH_MODE=disabled), or the
            search provider refused the server&apos;s key or request.
          </p>
        )}
        {failure !== null && !notSetUp && (
          <ErrorState
            error={failure}
            onRetry={() => {
              // Try again goes away with its error (FE-09): focus waits on the button until the results come.
              submit.current?.focus();
              void run();
            }}
          />
        )}
      </section>
      {found && (
        <section className="card" aria-labelledby={headingId}>
          <h2 id={headingId} ref={heading} tabIndex={-1} className={styles.heading}>
            Results for “<bdi>{found.query}</bdi>”
          </h2>
          {found.results.length === 0 ? (
            <EmptyState title="No results">
              <p>Try other words.</p>
            </EmptyState>
          ) : (
            <ol className="list">
              {found.results.map((result) => (
                <Result key={result.url} result={result} />
              ))}
            </ol>
          )}
        </section>
      )}
    </div>
  );
}

function howMany({ query, results }: Found): string {
  if (results.length === 0) return `No results for “${query}”.`;
  return `${results.length} ${results.length === 1 ? "result" : "results"} for “${query}”.`;
}

/** A result: everything in it was written by strangers, so it is shown as text, and only an http(s) address links. */
function Result({ result }: { result: Schemas["WebSearchResult"] }) {
  const { url, title, snippet, site, published_at: published } = result;
  return (
    <li className="list-item">
      <article className={styles.result}>
        <h3 dir="auto">
          {/^https?:\/\//i.test(url) ? <OutsideLink href={url}>{title}</OutsideLink> : title}
        </h3>
        {snippet && <p dir="auto">{snippet}</p>}
        <p className={`muted ${styles.details}`}>
          {site}
          {published && (
            <>
              {" · "}
              {/* The providers give a day, often as its midnight in UTC: shown in UTC, it stays that day. */}
              <time dateTime={published}>
                {new Date(published).toLocaleDateString(undefined, { dateStyle: "medium", timeZone: "UTC" })}
              </time>
            </>
          )}
        </p>
      </article>
    </li>
  );
}
