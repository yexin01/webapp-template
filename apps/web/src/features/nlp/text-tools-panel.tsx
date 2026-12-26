"use client";

import { useId, useRef, useState, type ComponentType, type FormEvent, type KeyboardEvent } from "react";

import type { ApiClient } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { useResource } from "@/lib/use-resource";
import { PanelBoundary } from "@/ui/panel-boundary";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { TenantScope } from "@/ui/tenant-scope";
import { FormError, inputErrors } from "@/ui/text-field";
import { useAction } from "@/ui/use-action";
import { typedOn, useFocusAfterRender } from "@/ui/use-focus-after-render";

import { Answer } from "./answers";
import {
  announcementOf,
  FIRST_OPTIONS,
  readRequest,
  TABS,
  tabOf,
  type Operation,
  type Options,
  type Outcome,
  type TextRequest,
} from "./operations";
import { OptionsOf, RedactFirst } from "./options";
import styles from "./text-tools.module.css";

/** What is wrong with the form: next to the text, under the open tab's options, or of the request as a whole. */
type Errors = { text: string | null; options: string | null; form: string | null };
const NO_ERRORS: Errors = { text: null, options: null, form: null };

/**
 * Five operations on a text (TXT-01): a summary, the labels it fits, the value of fields, a translation, each
 * written by the language model, and redaction, which asks no model. One tab for each, over one text. Neither
 * the text nor an answer goes into an address, a log or an analytics event (TXT-06). Mounts anew per signed-in
 * user and tenant, so nothing the previous one entered or was answered stays on screen after a switch.
 *
 * `Usage` is what the page shows of the day's tokens (LLM-15): it is given a count of the requests to a model
 * that have ended here, to read the figure again, and it stands last, so that nothing moves when it arrives.
 */
export function TextToolsPanel({ Usage }: { Usage?: ComponentType<{ refresh: number }> }) {
  return (
    <div className="stack">
      <div className="page-heading">
        <h1>Text tools</h1>
      </div>
      <TenantScope loading="Loading…">
        {(orgId) => (
          <PanelBoundary>
            <Tools orgId={orgId} Usage={Usage} />
          </PanelBoundary>
        )}
      </TenantScope>
    </div>
  );
}

async function answerTo(api: ApiClient, orgId: string | null, asked: TextRequest): Promise<Outcome> {
  switch (asked.operation) {
    case "summarize":
      return { operation: "summarize", answer: await api.summarizeText(orgId, asked.body) };
    case "classify":
      return { operation: "classify", answer: await api.classifyText(orgId, asked.body) };
    case "extract":
      return { operation: "extract", answer: await api.extractFromText(orgId, asked.body) };
    case "translate":
      return { operation: "translate", answer: await api.translateText(orgId, asked.body) };
    case "redact":
      return { operation: "redact", answer: await api.redactFromText(orgId, asked.body) };
  }
}

function Tools({ orgId, Usage }: { orgId: string | null; Usage?: ComponentType<{ refresh: number }> }) {
  const api = useApi();
  const ids = useId();
  const [open, setOpen] = useState<Operation>("summarize");
  const [text, setText] = useState("");
  // Every tab's options, each kept while another tab is open.
  const [options, setOptions] = useState<Options>(FIRST_OPTIONS);
  const [errors, setErrors] = useState(NO_ERRORS);
  // The last request that was answered: it stays on screen until the next one is. `nth` makes each a new card.
  const [outcome, setOutcome] = useState<(Outcome & { nth: number }) | null>(null);
  const [failure, setFailure] = useState<{ error: unknown; request: TextRequest } | null>(null);
  const [announcement, setAnnouncement] = useState("");
  // The operation of the request under way, which need not be the tab that is open now.
  const [running, setRunning] = useState<Operation>("summarize");
  // How many requests to a model have ended here, answered or not: either may have spent tokens.
  const [spent, setSpent] = useState(0);
  const languages = useResource((signal) => api.textLanguages({ signal }), "text-languages");
  const tabList = useRef<HTMLDivElement>(null);
  const runButton = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const request = useAction((asked: TextRequest) => {
    setErrors(NO_ERRORS);
    setFailure(null);
    // The line that says it is under way says so to a screen reader too.
    setAnnouncement("");
    return answerTo(api, orgId, asked);
  });
  // Declared after useAction, whose move back to the button comes first: this one then takes focus to the answer.
  const focusAfterRender = useFocusAfterRender();

  const tab = tabOf(open);
  const known = languages.data?.languages ?? [];
  const tabId = (operation: Operation) => `${ids}-tab-${operation}`;
  const panelId = `${ids}-panel`;
  const textId = `${ids}-text`;
  const hintId = `${ids}-hint`;
  const textErrorId = `${ids}-text-error`;
  const optionsErrorId = `${ids}-options-error`;

  function show(operation: Operation) {
    if (operation === open) return;
    setOpen(operation);
    // What was wrong was said of the form that was open.
    setErrors(NO_ERRORS);
  }

  /** The arrow keys, Home and End move between the tabs, and the tab they reach opens. */
  function onTabKey(event: KeyboardEvent<HTMLButtonElement>) {
    const at = TABS.findIndex((each) => each.id === open);
    const moves: Record<string, number> = {
      ArrowRight: at + 1,
      ArrowLeft: at - 1,
      Home: 0,
      End: TABS.length - 1,
    };
    const to = moves[event.key];
    if (to === undefined) return;
    event.preventDefault();
    const reached = TABS[(to + TABS.length) % TABS.length];
    if (!reached) return;
    show(reached.id);
    // The keyboard goes with it: the tabs that are not open are out of the tab order.
    tabList.current?.querySelector<HTMLElement>(`[data-tab="${reached.id}"]`)?.focus();
  }

  async function send(asked: TextRequest) {
    if (request.pending) return;
    setRunning(asked.operation);
    const origin = document.activeElement;
    const typed = typedOn(origin);
    const result = await request.run(asked);
    if (!result) return;
    if (asked.operation !== "redact") setSpent((count) => count + 1);
    if (result.ok) {
      const value = result.value;
      setOutcome((last) => ({ ...value, nth: (last?.nth ?? 0) + 1 }));
      setAnnouncement(announcementOf(value));
      if (origin && !typed()) focusAfterRender(() => heading.current, origin);
      return;
    }
    // What the server said about the text goes next to it, and so does a model's refusal to work on it; what it
    // said about anything else in the request under the options. Any other failure goes to the shared error view.
    // The text stays where it is, so nothing is lost if the session expired (FE-04).
    const placed = inputErrors(result.error, ["text"], "text");
    if (placed) setErrors({ text: placed.fields.text ?? null, options: null, form: placed.form });
    else setFailure({ error: result.error, request: asked });
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const read = readRequest(open, text, options);
    if (read.ok) return void send(read.request);
    setErrors({ ...NO_ERRORS, [read.where]: read.problem });
  }

  const notSetUp = failure?.error instanceof ApiError && failure.error.code === "NOT_CONFIGURED";

  return (
    // The boundary's own element is one child of the page's stack, so the cards in here get their own.
    <div className="stack">
      <section className="card">
        <div ref={tabList} role="tablist" aria-label="What to do with the text" className={styles.tabs}>
          {TABS.map((each) => (
            <button
              key={each.id}
              type="button"
              role="tab"
              id={tabId(each.id)}
              data-tab={each.id}
              className={styles.tab}
              aria-selected={each.id === open}
              aria-controls={panelId}
              // One stop in the tab order: the arrow keys move between the tabs.
              tabIndex={each.id === open ? 0 : -1}
              onClick={() => show(each.id)}
              onKeyDown={onTabKey}
            >
              {each.label}
            </button>
          ))}
        </div>
        <div role="tabpanel" id={panelId} aria-labelledby={tabId(open)}>
          <p className="muted">{tab.about}</p>
          {languages.error !== undefined && (open === "summarize" || open === "translate") && (
            <>
              <p className="muted">The list of languages could not be loaded.</p>
              <ErrorState
                error={languages.error}
                onRetry={() => {
                  // Try again goes away with its error (FE-09): focus waits on the open tab.
                  tabList.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus();
                  languages.reload();
                }}
              />
            </>
          )}
          <form onSubmit={submit} noValidate>
            <div className={styles.field}>
              <label htmlFor={textId}>Text</label>
              {/* Not cut to a length here: a pasted text that is too long is refused, never shortened unseen. */}
              <textarea
                id={textId}
                className={styles.textarea}
                dir="auto"
                value={text}
                onChange={(event) => setText(event.target.value)}
                aria-invalid={errors.text ? true : undefined}
                aria-describedby={errors.text ? `${hintId} ${textErrorId}` : hintId}
              />
              <p id={hintId} className="muted">
                Up to {tab.most.toLocaleString("en-US")} characters.
              </p>
              {errors.text && (
                <p id={textErrorId} className="field-error" role="alert">
                  {errors.text}
                </p>
              )}
            </div>
            <OptionsOf
              operation={open}
              options={options}
              onChange={(changed) => setOptions((before) => ({ ...before, ...changed }))}
              languages={known}
              problem={errors.options}
              problemId={optionsErrorId}
            />
            {/* The select of a translation says itself what is wrong with it. */}
            {errors.options && open !== "translate" && (
              <p id={optionsErrorId} className="field-error" role="alert">
                {errors.options}
              </p>
            )}
            {tab.model && (
              <RedactFirst
                checked={options.redact}
                onChange={(redact) => setOptions((before) => ({ ...before, redact }))}
              />
            )}
            <FormError message={errors.form} />
            <div className={styles.run}>
              <button
                ref={runButton}
                type="submit"
                className="button button-primary"
                disabled={request.pending}
              >
                {request.pending && running === open ? tab.running : tab.run}
              </button>
            </div>
          </form>
        </div>
      </section>
      {/* Stays mounted, so each result is read. */}
      <p className="visually-hidden" role="status" aria-live="polite">
        {announcement}
      </p>
      {request.pending && <LoadingState label={tabOf(running).running} />}
      {failure && notSetUp && (
        // What is not set up: the API's sentence names it, and trying again cannot help.
        <p className="notice notice-warning" role="alert">
          {failure.error instanceof ApiError && failure.error.message}
        </p>
      )}
      {failure && !notSetUp && (
        <ErrorState
          error={failure.error}
          onRetry={() => {
            // Try again goes away with its error (FE-09): focus waits on the button until the answer comes.
            runButton.current?.focus();
            void send(failure.request);
          }}
        />
      )}
      {outcome && <Answer key={outcome.nth} outcome={outcome} languages={known} headingRef={heading} />}
      {Usage && <Usage refresh={spent} />}
    </div>
  );
}
