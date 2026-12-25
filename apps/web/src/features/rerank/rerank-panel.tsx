"use client";

import { useId, useRef, useState, type FormEvent } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError, type FormErrors } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { PanelBoundary } from "@/ui/panel-boundary";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";
import { FormError, inputErrors, TextField } from "@/ui/text-field";
import { useAction } from "@/ui/use-action";
import { typedOn, useFocusAfterRender } from "@/ui/use-focus-after-render";

import styles from "./rerank.module.css";

/** As the API counts them: characters, once each run of whitespace is one space. */
const MAX_QUERY = 1000;
/** What the API reads before it cleans a question: a longer text is refused there, and so is not cut here. */
const MAX_TYPED = 4000;
const MAX_PASSAGES = 100;

type Field = "query" | "documents";
/** Nothing is wrong with what was entered. */
const NO_ERRORS: FormErrors<Field> = { fields: {}, form: null };
const aboutQuery = (message: string): FormErrors<Field> => ({ fields: { query: message }, form: null });
const aboutPassages = (message: string): FormErrors<Field> => ({
  fields: { documents: message },
  form: null,
});

/** The last ranking that was answered, with what was asked: it stays on screen when the next one fails. */
type Ranked = { query: string; passages: string[]; answer: Schemas["RerankResponse"] };

/**
 * A page to try the reranker on: a question, some passages, and the passages in the order of how well each answers
 * it. Mounts anew per signed-in user and tenant, so nothing the previous one entered stays on screen after a switch.
 * A failure while rendering shows a message in its place, and the rest of the page stays (FE-08).
 */
export function RerankPanel() {
  return (
    <div className="stack">
      <div className="page-heading">
        <h1>Reranking</h1>
      </div>
      <p className="muted">
        A page to try the reranker on: it puts the passages you enter in the order of how well each answers
        your question. Nothing is saved. The question and the passages are sent to the reranking provider.
      </p>
      <TenantScope loading="Loading reranking…">
        {(orgId) => (
          <PanelBoundary>
            <Rerank orgId={orgId} />
          </PanelBoundary>
        )}
      </TenantScope>
    </div>
  );
}

function Rerank({ orgId }: { orgId: string | null }) {
  const api = useApi();
  const headingId = useId();
  const passagesId = useId();
  const passagesErrorId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const submit = useRef<HTMLButtonElement>(null);
  const [query, setQuery] = useState("");
  const [passages, setPassages] = useState("");
  const [errors, setErrors] = useState(NO_ERRORS);
  const [failure, setFailure] = useState<unknown>(null);
  const [ranked, setRanked] = useState<Ranked | null>(null);
  // Whether the latest submit was answered: only then is its order announced, so that a refused question, or a call
  // that failed, does not read out the earlier one.
  const [answered, setAnswered] = useState(false);
  const rerank = useAction((text: string, documents: string[]) =>
    api.rerank(orgId, { query: text, documents }),
  );
  // Declared after useAction, whose move back to the button comes first: this one then takes focus to the order.
  const focusAfterRender = useFocusAfterRender();

  async function run() {
    const text = query.replace(/\s+/gu, " ").trim();
    // One passage a line; a line with nothing on it is no passage.
    const documents = passages
      .split(/\r?\n/u)
      .map((line) => line.trim())
      .filter(Boolean);
    setFailure(null);
    setAnswered(false);
    if (!text) {
      setErrors(aboutQuery("Enter a question."));
      return;
    }
    if ([...text].length > MAX_QUERY) {
      setErrors(aboutQuery(`Use at most ${MAX_QUERY} characters.`));
      return;
    }
    if (documents.length === 0) {
      setErrors(aboutPassages("Enter at least one passage."));
      return;
    }
    if (documents.length > MAX_PASSAGES) {
      setErrors(aboutPassages(`Use at most ${MAX_PASSAGES} passages: there are ${documents.length}.`));
      return;
    }
    setErrors(NO_ERRORS);
    const origin = document.activeElement;
    const typed = typedOn(origin);
    const answer = await rerank.run(text, documents);
    if (!answer) return;
    if (answer.ok) {
      setRanked({ query: text, passages: documents, answer: answer.value });
      setAnswered(true);
      if (origin && !typed()) focusAfterRender(() => heading.current, origin);
      return;
    }
    // What the server said about the question or the passages goes next to them; any other failure to the views below.
    const placed = inputErrors(answer.error, ["query", "documents"], "query");
    if (placed) setErrors(placed);
    else setFailure(answer.error);
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void run();
  }

  const notSetUp = failure instanceof ApiError && failure.code === "NOT_CONFIGURED";
  const passagesError = errors.fields.documents;

  return (
    <div className="stack">
      <section className="card" aria-label="Rerank passages">
        <form className="inline-form" onSubmit={onSubmit} noValidate>
          <TextField
            label="Question"
            value={query}
            onChange={setQuery}
            error={errors.fields.query}
            maxLength={MAX_TYPED}
            autoComplete="off"
            dir="auto"
          />
          <div className={styles.field}>
            <label htmlFor={passagesId}>Passages, one per line</label>
            {/* Not cut to a number of lines here: too many are refused, never dropped unseen. */}
            <textarea
              id={passagesId}
              className={styles.textarea}
              dir="auto"
              value={passages}
              onChange={(event) => setPassages(event.target.value)}
              aria-invalid={passagesError ? true : undefined}
              aria-describedby={passagesError ? passagesErrorId : undefined}
            />
            {passagesError && (
              <p id={passagesErrorId} className="field-error" role="alert">
                {passagesError}
              </p>
            )}
          </div>
          <FormError message={errors.form} />
          <p>
            <button ref={submit} type="submit" className="button button-primary" disabled={rerank.pending}>
              {rerank.pending ? "Ranking…" : "Rank the passages"}
            </button>
          </p>
        </form>
        {/* Stays mounted, so each order is read. */}
        <p className="visually-hidden" role="status" aria-live="polite">
          {answered && ranked ? howMany(ranked) : ""}
        </p>
        {rerank.pending && <LoadingState label="Ranking…" />}
        {notSetUp && (
          <p className="notice notice-warning" role="alert">
            Reranking is not set up in this deployment: it is turned off (RERANK_MODE=disabled), or the
            reranking provider refused the server&apos;s key, model or address.
          </p>
        )}
        {failure !== null && !notSetUp && (
          <ErrorState
            error={failure}
            onRetry={() => {
              // Try again goes away with its error (FE-09): focus waits on the button until the order comes.
              submit.current?.focus();
              void run();
            }}
          />
        )}
      </section>
      {ranked && (
        <section className="card" aria-labelledby={headingId}>
          <h2 id={headingId} ref={heading} tabIndex={-1} className={styles.heading}>
            Passages for “<bdi>{ranked.query}</bdi>”, best first
          </h2>
          <p className="muted">
            {whoRanked(ranked.answer)} A score is the provider&apos;s own: it orders these passages, and
            compares with nothing else.
          </p>
          {ranked.answer.provider === "mock" && (
            <p className="notice">
              This is the mock, which needs no key: it counts the words a passage shares with the question and
              knows nothing of meaning. Set RERANK_MODE, RERANK_PROVIDER and RERANK_API_KEY to try a provider.
            </p>
          )}
          <ol className="list">
            {ranked.answer.results.map((result, place) => (
              <li key={result.index} className="list-item">
                <article className={styles.passage}>
                  {/* What a person pasted: shown as text. */}
                  <p dir="auto">{ranked.passages[result.index]}</p>
                  <p className={`muted ${styles.details}`}>
                    Place {place + 1} · score {shown(result.score)} · passage {result.index + 1} of those
                    entered
                  </p>
                </article>
              </li>
            ))}
          </ol>
        </section>
      )}
    </div>
  );
}

function howMany({ query, passages }: Ranked): string {
  return `${passages.length} ${passages.length === 1 ? "passage" : "passages"} ranked for “${query}”.`;
}

/** Which provider and model gave the order; a server of one's own may name no model. */
function whoRanked({ provider, model }: Schemas["RerankResponse"]): string {
  return model ? `Ranked by ${provider} (${model}).` : `Ranked by ${provider}.`;
}

/** A score in three significant digits: providers' scales differ, and some scores are below zero. */
function shown(score: number): string {
  return String(Number(score.toPrecision(3)));
}
