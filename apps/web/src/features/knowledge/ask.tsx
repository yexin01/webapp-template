"use client";

import { useId, useRef, useState, type FormEvent } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { FormError, inputErrors, TextField } from "@/ui/text-field";
import { useAction } from "@/ui/use-action";
import { typedOn, useFocusAfterRender } from "@/ui/use-focus-after-render";

import styles from "./knowledge.module.css";
import { NotSetUp } from "./not-set-up";
import { AnswerView, PassageList, ranOutOfRoom } from "./results";

/** As the API counts them: code points, once each run of whitespace is one space. */
const MAX_QUESTION = 1_000;
/** What a search shows; the API's own default. */
const RESULTS = 8;

/** The last request that was answered: it stays on screen when the next one fails, under its own question. */
type Found =
  | { kind: "answer"; question: string; answer: Schemas["AnswerOut"] }
  | { kind: "search"; question: string; results: Schemas["SearchOut"] };

type Refused = { error: unknown; kind: Found["kind"] };

/** What the status region says of what came back. */
function announce(found: Found): string {
  if (found.kind === "search") {
    const count = found.results.passages.length;
    return count === 0 ? "No passages found." : `${count} ${count === 1 ? "passage" : "passages"} found.`;
  }
  const { found: anything, citations } = found.answer;
  if (!anything) return "Nothing in the knowledge base answers this.";
  if (ranOutOfRoom(found.answer)) return "No answer was written: the model ran out of room.";
  const count = citations.length;
  return `Answer ready, with ${count} ${count === 1 ? "source" : "sources"}.`;
}

/**
 * A question to the knowledge base: an answer that cites its passages, or the passages alone, without a language
 * model. Where no language model is set up (`answers` is false) it is the search alone. Neither the question nor what
 * comes back goes into an address, a log or an analytics event. `onSpent` is told each time a request has ended,
 * answered or not: either may have spent tokens.
 */
export function Ask({
  orgId,
  answers,
  onSpent,
}: {
  orgId: string | null;
  answers: boolean;
  onSpent: () => void;
}) {
  const api = useApi();
  const titleId = useId();
  const resultId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const askButton = useRef<HTMLButtonElement>(null);
  const searchButton = useRef<HTMLButtonElement>(null);
  const [question, setQuestion] = useState("");
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [refused, setRefused] = useState<Refused | null>(null);
  const [found, setFound] = useState<Found | null>(null);
  // Counts what was found, so that nothing of one answer (an open source, where it was opened) is the next one's.
  const [results, setResults] = useState(0);
  // Only what the latest submit found is announced: a refused or failed one does not read the earlier out again.
  const [said, setSaid] = useState("");
  const answering = useAction((text: string) => api.askKnowledge(orgId, { question: text }));
  const searching = useAction((text: string) => api.searchKnowledge(orgId, { query: text, limit: RESULTS }));
  // Declared after useAction, whose move back to the button comes first: this one then takes focus to the result.
  const focusAfterRender = useFocusAfterRender();
  const pending = answering.pending || searching.pending;

  function show(result: Found, origin: Element | null) {
    setFound(result);
    setResults((count) => count + 1);
    setSaid(announce(result));
    if (origin) focusAfterRender(() => heading.current, origin);
  }

  function refuse(error: unknown, kind: Found["kind"]) {
    // What the server said about the words goes next to them; any other failure below the form.
    const field: "question" | "query" = kind === "answer" ? "question" : "query";
    const placed = inputErrors(error, [field], field);
    if (!placed) return setRefused({ error, kind });
    setFieldError(placed.fields[field] ?? null);
    setFormError(placed.form);
  }

  async function run(kind: Found["kind"]) {
    if (pending) return;
    const text = question.replace(/\s+/gu, " ").trim();
    setRefused(null);
    setSaid("");
    setFieldError(null);
    setFormError(null);
    if (!text) return setFieldError(answers ? "Type a question." : "Type what to search for.");
    if ([...text].length > MAX_QUESTION) return setFieldError(`Use at most ${MAX_QUESTION} characters.`);
    const origin = document.activeElement;
    const typed = typedOn(origin);
    if (kind === "answer") {
      const result = await answering.run(text);
      if (!result) return;
      onSpent();
      if (result.ok) show({ kind, question: text, answer: result.value }, typed() ? null : origin);
      else refuse(result.error, kind);
      return;
    }
    const result = await searching.run(text);
    if (!result) return;
    onSpent();
    if (result.ok) show({ kind, question: text, results: result.value }, typed() ? null : origin);
    else refuse(result.error, kind);
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void run(answers ? "answer" : "search");
  }

  const notSetUp = refused?.error instanceof ApiError && refused.error.code === "NOT_CONFIGURED";

  const searchLabel = answers ? "Search only" : "Search";
  return (
    <section className="card" aria-labelledby={titleId}>
      <h2 id={titleId}>{answers ? "Ask" : "Search"}</h2>
      {!answers && <NotSetUp needs="chat" said="No language model is set up, so no question is answered." />}
      <form className="inline-form" onSubmit={onSubmit} noValidate>
        <TextField
          label={answers ? "Your question" : "Search for"}
          value={question}
          onChange={setQuestion}
          error={fieldError}
          dir="auto"
          // In UTF-16 units: room for MAX_QUESTION characters of any kind; run checks the count.
          maxLength={MAX_QUESTION * 2}
          autoComplete="off"
        >
          {/* aria-disabled, not disabled: a disabled button drops the focus it has. run starts nothing while one
              is under way. */}
          {answers && (
            <button
              ref={askButton}
              type="submit"
              className={`button button-primary ${styles.waiting}`}
              aria-disabled={pending}
            >
              {answering.pending ? "Answering…" : "Ask"}
            </button>
          )}
          <button
            ref={searchButton}
            type={answers ? "button" : "submit"}
            className={`${answers ? "button" : "button button-primary"} ${styles.waiting}`}
            onClick={answers ? () => void run("search") : undefined}
            aria-disabled={pending}
          >
            {searching.pending ? "Searching…" : searchLabel}
          </button>
        </TextField>
        <FormError message={formError} />
        <p className="muted">
          {answers ? "“Search only” shows" : "A search shows"} the passages nearest your words
          {answers && ", without a language model"}.
        </p>
      </form>
      {/* Stays mounted, so each result is read. */}
      <p className="visually-hidden" role="status" aria-live="polite">
        {said}
      </p>
      {pending && <LoadingState label={answering.pending ? "Answering…" : "Searching…"} />}
      {refused && notSetUp && (
        <NotSetUp
          said={(refused.error as ApiError).message}
          needs={refused.kind === "answer" ? "either" : "embeddings"}
        />
      )}
      {refused && !notSetUp && (
        <ErrorState
          error={refused.error}
          onRetry={() => {
            // Try again goes away with its error (FE-09): focus waits on the button until the result comes.
            (refused.kind === "answer" ? askButton : searchButton).current?.focus();
            void run(refused.kind);
          }}
        />
      )}
      {found && (
        <section aria-labelledby={resultId}>
          <h3 id={resultId} ref={heading} tabIndex={-1} className={styles.heading}>
            {found.kind === "answer" ? "Answer to" : "Passages for"} “<bdi>{found.question}</bdi>”
          </h3>
          {found.kind === "answer" ? (
            <AnswerView key={results} answer={found.answer} />
          ) : (
            <PassageList results={found.results} />
          )}
        </section>
      )}
    </section>
  );
}
