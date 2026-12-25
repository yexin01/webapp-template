"use client";

import { Fragment, useId, useRef, useState, type FormEvent, type ReactNode } from "react";

import type { Schemas } from "@/lib/api/client";
import { hasCode, type FormErrors } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { OutsideLink } from "@/ui/outside-link";
import { PanelBoundary } from "@/ui/panel-boundary";
import { EmptyState, ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";
import { FormError, inputErrors, TextField } from "@/ui/text-field";
import { useAction } from "@/ui/use-action";
import { typedOn, useFocusAfterRender } from "@/ui/use-focus-after-render";

import styles from "./scholar.module.css";

type Work = Schemas["ScholarWork"];
type Style = Schemas["CitationStyle"];
type Sort = Schemas["WorkSort"];
/** The fields of the form that the server may speak about. */
type Field = "query" | "year_from" | "year_to";
/** What is asked of the index: a search, or the one work that has a DOI. */
type Ask = { kind: "search"; body: Schemas["ScholarSearchRequest"] } | { kind: "lookup"; doi: string };
/** The last request that was answered: it stays on screen when the next one fails. `nth` makes each a new list. */
type Found = { ask: Ask; works: Work[]; nth: number };

/** As the API counts them: code points, in NFC, once each run of whitespace is one space. */
const MAX_QUERY = 400;
/** What the API reads of a query or a DOI before it normalizes it: a longer text is refused there, and so is not cut here. */
const MAX_TYPED = 4000;
const RESULTS = 10;
/** The years the API takes (apps/api scholar domain). */
const MIN_YEAR = 1000;
const MAX_YEAR = 2100;
/** How many authors of a work are named: the others are counted. */
const NAMED_AUTHORS = 5;
const FIELDS: readonly Field[] = ["query", "year_from", "year_to"];
/** Nothing is wrong with what was entered. */
const NO_ERRORS: FormErrors<Field> = { fields: {}, form: null };
const aboutQuery = (message: string): FormErrors<Field> => ({ fields: { query: message }, form: null });
const A_YEAR = `Enter a year from ${MIN_YEAR} to ${MAX_YEAR}.`;
const RUNNING: Record<Ask["kind"], string> = { search: "Searching…", lookup: "Looking up…" };
const ORDERS: readonly (readonly [Sort, string])[] = [
  ["relevance", "Most relevant first"],
  ["newest", "Newest first"],
  ["most_cited", "Most cited first"],
];
const STYLES: readonly (readonly [Style, string])[] = [
  ["bibtex", "BibTeX"],
  ["ris", "RIS"],
  ["csl-json", "CSL-JSON"],
  ["apa", "APA (7th edition)"],
];
/** The file that "Download all" saves: BibTeX, which every reference manager reads. */
const FILE_NAME = "scholarly-works.bib";
/** How long a saved file keeps its address: the browser reads it after the click that saves it. */
const REVOKE_AFTER_MS = 60_000;

/**
 * Find scholarly works, look one up by its DOI, and copy or download their citations. Mounts anew per signed-in user
 * and tenant, so nothing the previous one searched for stays on screen after a switch. A failure while rendering
 * shows a message in its place, and the rest of the page stays (FE-08).
 */
export function ScholarPanel() {
  return (
    <div className="stack">
      <div className="page-heading">
        <h1>Scholarly works</h1>
      </div>
      <TenantScope loading="Loading scholarly works…">
        {(orgId) => (
          <PanelBoundary>
            <Works orgId={orgId} />
          </PanelBoundary>
        )}
      </TenantScope>
    </div>
  );
}

function Works({ orgId }: { orgId: string | null }) {
  const api = useApi();
  const headingId = useId();
  const sortId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const searchButton = useRef<HTMLButtonElement>(null);
  const lookupButton = useRef<HTMLButtonElement>(null);
  const [text, setText] = useState("");
  const [yearFrom, setYearFrom] = useState("");
  const [yearTo, setYearTo] = useState("");
  const [openAccess, setOpenAccess] = useState(false);
  const [sort, setSort] = useState<Sort>("relevance");
  // Chosen once: it stays for every list of works that follows.
  const [style, setStyle] = useState<Style>("bibtex");
  const [errors, setErrors] = useState(NO_ERRORS);
  const [failure, setFailure] = useState<{ error: unknown; ask: Ask } | null>(null);
  const [found, setFound] = useState<Found | null>(null);
  // Whether the latest request was answered: only then is what it found announced, so that a refused query, or one
  // that failed, does not read out the earlier works.
  const [answered, setAnswered] = useState(false);
  const [running, setRunning] = useState<Ask["kind"]>("search");
  // One action for both buttons: one request at a time.
  const request = useAction(async (ask: Ask): Promise<Work[]> => {
    if (ask.kind === "search") return (await api.scholarSearch(orgId, ask.body)).results;
    return [(await api.scholarLookup(orgId, ask.doi)).work];
  });
  // Declared after useAction, whose move back to the button comes first: this one then takes focus to the results.
  const focusAfterRender = useFocusAfterRender();

  /** What was entered cannot be asked: that is said next to it, and nothing found before is said again. */
  function refuse(wrong: FormErrors<Field>) {
    setFailure(null);
    setAnswered(false);
    setErrors(wrong);
  }

  async function send(ask: Ask) {
    setErrors(NO_ERRORS);
    setFailure(null);
    setAnswered(false);
    setRunning(ask.kind);
    const origin = document.activeElement;
    const typed = typedOn(origin);
    const answer = await request.run(ask);
    if (!answer) return;
    if (answer.ok) {
      const works = answer.value;
      setFound((last) => ({ ask, works, nth: (last?.nth ?? 0) + 1 }));
      setAnswered(true);
      if (origin && !typed()) focusAfterRender(() => heading.current, origin);
      return;
    }
    // What the server said about what was entered goes next to it; any other failure to the views below. What was
    // entered stays in the form, so nothing is lost if the session expired (FE-04).
    const placed = placedErrors(ask, answer.error);
    if (placed) setErrors(placed);
    else setFailure({ error: answer.error, ask });
  }

  function search() {
    // Enter in a box asks again while the buttons are off: one request at a time.
    if (request.pending) return;
    const query = text.replace(/\s+/gu, " ").trim();
    const [from, to] = [yearOf(yearFrom), yearOf(yearTo)];
    const wrong = wrongSearch(query, from, to);
    if (wrong) {
      refuse(wrong);
      return;
    }
    const body = { query, count: RESULTS, year_from: from, year_to: to, open_access: openAccess, sort };
    void send({ kind: "search", body });
  }

  function lookup() {
    if (request.pending) return;
    // Sent as it was pasted: the API reads a DOI in every form people write one, and says what is none.
    const doi = text.trim();
    if (!doi) {
      refuse(aboutQuery("Enter a DOI."));
      return;
    }
    void send({ kind: "lookup", doi });
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    search();
  }

  const busy = (kind: Ask["kind"]) => request.pending && running === kind;
  const notSetUp = failure !== null && hasCode(failure.error, "NOT_CONFIGURED");

  return (
    // The boundary's own element is one child of the page's stack, so the cards in here get their own.
    <div className="stack">
      <section className="card" aria-label="Find scholarly works">
        <form className="inline-form" role="search" onSubmit={onSubmit} noValidate>
          <TextField
            label="Words, or a DOI"
            value={text}
            onChange={setText}
            error={errors.fields.query}
            type="search"
            enterKeyHint="search"
            maxLength={MAX_TYPED}
            autoComplete="off"
            dir="auto"
          >
            <button
              ref={searchButton}
              type="submit"
              className="button button-primary"
              disabled={request.pending}
            >
              {busy("search") ? "Searching…" : "Search"}
            </button>
            <button
              ref={lookupButton}
              type="button"
              className="button"
              onClick={lookup}
              disabled={request.pending}
            >
              {busy("lookup") ? "Looking up…" : "Look up DOI"}
            </button>
          </TextField>
          <fieldset className={styles.options}>
            <legend className="visually-hidden">Narrow a search</legend>
            <div>
              <TextField
                label="From year"
                value={yearFrom}
                onChange={setYearFrom}
                error={errors.fields.year_from}
                className={styles.year}
                inputMode="numeric"
                autoComplete="off"
              />
            </div>
            <div>
              <TextField
                label="To year"
                value={yearTo}
                onChange={setYearTo}
                error={errors.fields.year_to}
                className={styles.year}
                inputMode="numeric"
                autoComplete="off"
              />
            </div>
            <div>
              <label htmlFor={sortId}>Order</label>
              <select
                id={sortId}
                className={styles.select}
                value={sort}
                onChange={(event) => setSort(chosen(ORDERS, event.target.value) ?? sort)}
              >
                {ORDERS.map(([value, name]) => (
                  <option key={value} value={value}>
                    {name}
                  </option>
                ))}
              </select>
            </div>
            <label className={styles.choice}>
              <input
                type="checkbox"
                checked={openAccess}
                onChange={(event) => setOpenAccess(event.target.checked)}
              />
              Only works that are free to read
            </label>
          </fieldset>
          <FormError message={errors.form} />
        </form>
        {/* Stays mounted, so each answer is read. */}
        <p className="visually-hidden" role="status" aria-live="polite">
          {answered && found ? announcement(found) : ""}
        </p>
        {request.pending && <LoadingState label={RUNNING[running]} />}
        {notSetUp && (
          <p className="notice notice-warning" role="alert">
            Scholarly search is not set up in this deployment: it is turned off (SCHOLAR_MODE=disabled), or
            the index refused the server&apos;s key or request.
          </p>
        )}
        {failure !== null && !notSetUp && (
          <ErrorState
            error={failure.error}
            onRetry={() => {
              // Try again goes away with its error (FE-09): focus waits on the button that asked until the works come.
              (failure.ask.kind === "search" ? searchButton : lookupButton).current?.focus();
              void send(failure.ask);
            }}
          />
        )}
      </section>
      {found && (
        <section className="card" aria-labelledby={headingId}>
          <h2 id={headingId} ref={heading} tabIndex={-1} className={styles.heading}>
            {found.ask.kind === "search" ? (
              <>
                Results for “<bdi>{found.ask.body.query}</bdi>”
              </>
            ) : (
              <>
                The work with the DOI “<bdi>{found.ask.doi}</bdi>”
              </>
            )}
          </h2>
          {found.works.length === 0 ? (
            <EmptyState title="No works found">
              <p>Try other words, or a wider search.</p>
            </EmptyState>
          ) : (
            <WorkList key={found.nth} orgId={orgId} works={found.works} style={style} onStyle={setStyle} />
          )}
        </section>
      )}
    </div>
  );
}

/** The value among `choices` that a select names, if it names one: what a page sends is not taken on trust. */
function chosen<T extends string>(choices: readonly (readonly [T, string])[], value: string): T | undefined {
  return choices.find(([choice]) => choice === value)?.[0];
}

/**
 * The year written in `text`: null for none, and NaN for what is no year that the API takes. The box is not cut at four
 * digits: a field that cut a paste would ask for another year, and say nothing.
 */
function yearOf(text: string): number | null {
  const written = text.trim();
  if (!written) return null;
  const year = /^\d{4}$/.test(written) ? Number(written) : Number.NaN;
  return year >= MIN_YEAR && year <= MAX_YEAR ? year : Number.NaN;
}

/** What is wrong with a search, next to each field it is wrong in, or null: checked here, as the API checks it. */
function wrongSearch(query: string, from: number | null, to: number | null): FormErrors<Field> | null {
  const fields: FormErrors<Field>["fields"] = {};
  if (!query) fields.query = "Enter something to search for.";
  else if ([...query.normalize("NFC")].length > MAX_QUERY)
    fields.query = `Use at most ${MAX_QUERY} characters.`;
  if (Number.isNaN(from)) fields.year_from = A_YEAR;
  if (Number.isNaN(to)) fields.year_to = A_YEAR;
  // What is no year (NaN) is neither before nor after one.
  if (from !== null && to !== null && from > to) fields.year_from = "The first year is after the last one.";
  return Object.keys(fields).length > 0 ? { fields, form: null } : null;
}

/** Where the server's refusal of what was entered goes, or null for a failure that is not about it. */
function placedErrors(ask: Ask, error: unknown): FormErrors<Field> | null {
  if (ask.kind === "search") return inputErrors(error, FIELDS, "query");
  // The index has no work with this DOI: that is about what was entered, and asking again would find none either.
  if (hasCode(error, "NOT_FOUND")) return aboutQuery(error.message.trim() || "No work has this DOI.");
  // A DOI stands in the box that the words of a search stand in.
  const said = inputErrors(error, ["doi"], "doi");
  return said && { fields: said.fields.doi ? { query: said.fields.doi } : {}, form: said.form };
}

/** What a screen reader is told of an answer. */
function announcement({ ask, works }: Found): string {
  if (ask.kind === "lookup") return `Found the work with the DOI “${ask.doi}”.`;
  const { query } = ask.body;
  if (works.length === 0) return `No works for “${query}”.`;
  return `${works.length} ${works.length === 1 ? "work" : "works"} for “${query}”.`;
}

/** A work as it is sent to be cited: as the index returned it, but for its abstract, which no citation holds. */
const cited = (work: Work): Schemas["ScholarCitedWork"] => ({ ...work, abstract: "" });

/** Only a web address is made a link: an index's record may hold any text where an address belongs. */
const isWeb = (address: string | null): address is string =>
  address !== null && /^https?:\/\//i.test(address);

/**
 * Saves `text` as a file. The file is made here, in the browser, of what the API answered: no address of another
 * site is followed, and nothing is opened in this page.
 */
function save(text: string, mediaType: string, name: string) {
  const url = URL.createObjectURL(new Blob([text], { type: mediaType }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  // The browser reads the file after the click: its address is given up once it has had the time to.
  window.setTimeout(() => URL.revokeObjectURL(url), REVOKE_AFTER_MS);
}

/** The works that were found, and what cites them: the style of a copy, and all of them as one file. */
function WorkList({
  orgId,
  works,
  style,
  onStyle,
}: {
  orgId: string | null;
  works: Work[];
  style: Style;
  onStyle: (style: Style) => void;
}) {
  const api = useApi();
  const styleId = useId();
  const button = useRef<HTMLButtonElement>(null);
  const [downloaded, setDownloaded] = useState("");
  const [failure, setFailure] = useState<unknown>(null);
  const cite = useAction(() => api.scholarCitations(orgId, { works: works.map(cited), style: "bibtex" }));

  async function download() {
    setDownloaded("");
    setFailure(null);
    const answer = await cite.run();
    // No answer once this list is gone (other works were found, another workspace chosen, the page left): citations
    // that arrive then are saved nowhere.
    if (!answer) return;
    if (!answer.ok) {
      setFailure(answer.error);
      return;
    }
    try {
      save(answer.value.text, answer.value.media_type, FILE_NAME);
      setDownloaded(`Downloaded ${works.length} ${works.length === 1 ? "citation" : "citations"}.`);
    } catch (error) {
      setFailure(error);
    }
  }

  return (
    <>
      <div className={styles.tools}>
        <label htmlFor={styleId}>Copy citations as</label>
        <select
          id={styleId}
          className={styles.select}
          value={style}
          onChange={(event) => onStyle(chosen(STYLES, event.target.value) ?? style)}
        >
          {STYLES.map(([value, name]) => (
            <option key={value} value={value}>
              {name}
            </option>
          ))}
        </select>
        <button
          ref={button}
          type="button"
          className="button button-small"
          onClick={() => void download()}
          disabled={cite.pending}
        >
          {cite.pending ? "Downloading…" : "Download all (.bib)"}
        </button>
        <span className="muted" role="status">
          {downloaded}
        </span>
      </div>
      {failure !== null && (
        <ErrorState
          error={failure}
          onRetry={() => {
            // Try again goes away with its error (FE-09): focus moves to the button that asked.
            button.current?.focus();
            void download();
          }}
        />
      )}
      <ol className="list">
        {works.map((work) => (
          <WorkRow key={work.id} orgId={orgId} work={work} style={style} />
        ))}
      </ol>
    </>
  );
}

/** Who wrote a work: its first authors by name, and how many more there are. */
function authorsOf({ authors, authors_left_out: leftOut }: Work): string {
  const named = authors.slice(0, NAMED_AUTHORS).map((author) => author.name);
  const more = authors.length - named.length + leftOut;
  if (named.length === 0) return more > 0 ? `${more} ${more === 1 ? "author" : "authors"}` : "";
  return more > 0 ? `${named.join(", ")}, and ${more} more` : named.join(", ");
}

/** When and where a work appeared, and how many works cite it: what the index knows of these, each by a name. */
function factsOf(work: Work): [name: string, fact: ReactNode][] {
  const facts: [string, ReactNode][] = [];
  if (work.year !== null) facts.push(["year", String(work.year)]);
  // A venue keeps its own direction, apart from the line it stands in.
  if (work.venue) facts.push(["venue", <bdi key="venue">{work.venue}</bdi>]);
  if (work.cited_by !== null) facts.push(["cited", `Cited by ${work.cited_by.toLocaleString("en-US")}`]);
  return facts;
}

/** A work: everything in it was written by strangers, so it is shown as text, and only an http(s) address links. */
function WorkRow({ orgId, work, style }: { orgId: string | null; work: Work; style: Style }) {
  const api = useApi();
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  const [said, setSaid] = useState("");
  // The citation that the browser did not let this page copy: shown, for the person to select.
  const [citation, setCitation] = useState<string | null>(null);
  const [failure, setFailure] = useState<unknown>(null);
  const cite = useAction(async () => {
    const { text } = await api.scholarCitations(orgId, { works: [cited(work)], style });
    try {
      await navigator.clipboard.writeText(text);
      return { text, copied: true };
    } catch {
      // No clipboard (a page that was not served over HTTPS), or the browser refused: the citation is shown.
      return { text, copied: false };
    }
  });

  async function copy() {
    setSaid("");
    setCitation(null);
    setFailure(null);
    const answer = await cite.run();
    if (!answer) return;
    if (!answer.ok) {
      setFailure(answer.error);
      return;
    }
    setSaid(answer.value.copied ? "Copied." : "Copying did not work. Select the citation and copy it.");
    setCitation(answer.value.copied ? null : answer.value.text);
  }

  const title = work.title || "Untitled work";
  // The buttons and the link of a work are named after it: this is its name alone, without a link's own words.
  const name = <span id={`${id}-title`}>{title}</span>;
  const authors = authorsOf(work);
  const facts = factsOf(work);
  return (
    <li className="list-item">
      <article className={styles.work}>
        <h3 dir="auto">{isWeb(work.url) ? <OutsideLink href={work.url}>{name}</OutsideLink> : name}</h3>
        {work.retracted && (
          <p>
            <span className={`badge ${styles.retracted}`}>Retracted or withdrawn</span>
          </p>
        )}
        {authors && <p dir="auto">{authors}</p>}
        {facts.length > 0 && (
          <p className={`muted ${styles.details}`}>
            {facts.map(([fact, shown], index) => (
              <Fragment key={fact}>
                {index > 0 && " · "}
                {shown}
              </Fragment>
            ))}
          </p>
        )}
        {work.abstract && (
          <details>
            <summary>Abstract</summary>
            <p dir="auto">{work.abstract}</p>
          </details>
        )}
        <p className={`button-row ${styles.actions}`}>
          {/* Named through aria-labelledby: error reports copy aria-label, never text. */}
          <button
            ref={button}
            id={`${id}-copy`}
            type="button"
            className="button button-small"
            aria-labelledby={`${id}-copy ${id}-title`}
            disabled={cite.pending}
            onClick={() => void copy()}
          >
            Copy citation
          </button>
          {isWeb(work.open_access_url) && (
            <OutsideLink href={work.open_access_url}>
              {/* The space stands outside the hidden words: a name is put together of their text without its edges. */}
              Free copy <span className="visually-hidden">of {title}</span>
            </OutsideLink>
          )}
          <span className="muted" role="status">
            {said}
          </span>
        </p>
        {citation !== null && (
          <pre className={styles.citation} dir="auto">
            {citation}
          </pre>
        )}
        {failure !== null && (
          <ErrorState
            error={failure}
            onRetry={() => {
              // Try again goes away with its error (FE-09): focus moves to the button that asked.
              button.current?.focus();
              void copy();
            }}
          />
        )}
      </article>
    </li>
  );
}
