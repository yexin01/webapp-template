"use client";

import Link from "next/link";
import {
  useId,
  useImperativeHandle,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
  type Ref,
} from "react";

import { submissionKeys, type Schemas } from "@/lib/api/client";
import { ApiError, hasCode, type FormErrors } from "@/lib/api/errors";
import { useApi } from "@/lib/api/use-api";
import { usePagedList } from "@/lib/use-paged-list";
import { ErrorState, LoadingState } from "@/ui/state-views";
import { FormError, inputErrors, TextField } from "@/ui/text-field";
import { useAction } from "@/ui/use-action";
import { focusIn, useFocusAfterRender } from "@/ui/use-focus-after-render";

import styles from "./knowledge.module.css";

// As the API counts them: code points.
const MAX_TITLE = 200;
const MAX_TEXT = 200_000;
const MAX_URL = 2_000; // pack:scrape

const codePoints = (text: string) => [...text].length;
const reasonOf = (error: unknown) => (error instanceof ApiError ? error.message : "something went wrong.");
const FILE_GONE = "That file is gone: it was deleted. Choose another.";

/** What can be added (RAG-02). */
const KINDS = [
  { value: "text", label: "A text" },
  { value: "file", label: "A file" },
  { value: "page", label: "A web page" }, // pack:scrape
] as const;

type Kind = (typeof KINDS)[number]["value"];

/** What the status region says: an addition that went through, or one refused while its form was not shown. */
type Said = { text: ReactNode; warning?: boolean };
const NOTHING: Said = { text: "" };

type Forms = {
  orgId: string | null;
  /** A submission begins: what the last one said goes. */
  onStart: () => void;
  onAdded: (created: Schemas["CreatedDocument"]) => void;
  /** The server refused what this form sent, and why: said here when another form is the one shown. */
  onRefused: (why: string) => void;
};

/**
 * The ways to add a document: a text, one of the tenant's files, or a web page. A form stays in the page while another
 * is chosen, so that switching loses nothing and what it sent is still answered. The files are asked for only when
 * they are chosen, and again each time they are chosen after another kind.
 */
export function AddDocument({
  orgId,
  onAdded,
}: {
  orgId: string | null;
  onAdded: (created: Schemas["CreatedDocument"]) => void;
}) {
  const headingId = useId();
  const radios = useId();
  const [kind, setKind] = useState<Kind>("text");
  // The kind shown now, for an answer that arrives later.
  const shown = useRef<Kind>("text");
  const fileForm = useRef<FileFormHandle>(null);
  const [filesWanted, setFilesWanted] = useState(false);
  const [said, setSaid] = useState<Said>(NOTHING);

  const forms = (of: Kind): Forms => ({
    orgId,
    onStart: () => setSaid(NOTHING),
    onAdded: (created) => {
      onAdded(created);
      // The title is its writer's words: bdi keeps its direction apart from the sentence's.
      const title = <bdi>{created.document.title}</bdi>;
      if (created.already_added) return setSaid({ text: <>“{title}” is already in the knowledge base.</> });
      setSaid(
        created.truncated
          ? {
              text: (
                <>Added “{title}”, but only its first part: the page is longer than can be read at once.</>
              ),
              warning: true,
            }
          : { text: <>Added “{title}”. Its progress is shown under Documents.</> },
      );
    },
    onRefused: (why) => {
      if (shown.current === of) return; // the form says it itself
      const label = KINDS.find((option) => option.value === of)?.label;
      setSaid({ text: `Not added from “${label}”: ${why}`, warning: true });
    },
  });

  return (
    <section className="card" aria-labelledby={headingId}>
      <h2 id={headingId}>Add to the knowledge base</h2>
      <fieldset className={styles.kinds}>
        <legend className="visually-hidden">What to add</legend>
        {KINDS.map((option) => (
          <label key={option.value}>
            <input
              type="radio"
              name={radios}
              value={option.value}
              checked={kind === option.value}
              onChange={() => {
                shown.current = option.value;
                setKind(option.value);
                if (option.value === "file") {
                  setFilesWanted(true);
                  fileForm.current?.readAgain(); // there once a file was wanted before
                }
                setSaid(NOTHING);
              }}
            />
            {option.label}
          </label>
        ))}
      </fieldset>
      {/* Stays mounted, so each result is read. */}
      <p
        className={said.text ? `notice notice-${said.warning ? "warning" : "success"}` : "visually-hidden"}
        role="status"
        aria-live="polite"
      >
        {said.text}
      </p>
      <div hidden={kind !== "text"}>
        <TextForm {...forms("text")} />
      </div>
      {filesWanted && (
        <div hidden={kind !== "file"}>
          <FileForm ref={fileForm} {...forms("file")} />
        </div>
      )}
      {/* pack:scrape:start */}
      <div hidden={kind !== "page"}>
        <PageForm {...forms("page")} />
      </div>
      {/* pack:scrape:end */}
    </section>
  );
}

/**
 * What one add form shows of a submission that did not go through: what is wrong with a field beside it, and any
 * other failure below the form, with a way to send it again.
 */
function useRefusal<F extends string>(fields: readonly F[], main: F) {
  const [errors, setErrors] = useState<FormErrors<F>>({ fields: {}, form: null });
  const [failure, setFailure] = useState<unknown>(null);
  return {
    errors,
    failure,
    clear() {
      setErrors({ fields: {}, form: null });
      setFailure(null);
    },
    /** What was wrong before anything was sent. */
    about(field: F, message: string) {
      const found: Partial<Record<F, string>> = {};
      found[field] = message;
      setErrors({ fields: found, form: null });
      setFailure(null);
    },
    show(error: unknown) {
      const placed = inputErrors(error, fields, main);
      if (placed) setErrors(placed);
      else setFailure(error);
    },
  };
}

function Failed({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  if (error === null) return null;
  // What is not set up: the API's sentence names it, and trying again cannot help.
  if (error instanceof ApiError && error.code === "NOT_CONFIGURED") {
    return (
      <p className="notice notice-warning" role="alert">
        {error.message}
      </p>
    );
  }
  return <ErrorState error={error} onRetry={onRetry} />;
}

const TEXT_FIELDS = ["title", "text"] as const;

function TextForm({ orgId, onStart, onAdded, onRefused }: Forms) {
  const api = useApi();
  const textId = useId();
  const errorId = useId();
  const button = useRef<HTMLButtonElement>(null);
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const refusal = useRefusal(TEXT_FIELDS, "text");
  // One Idempotency-Key per submission, the same when the same one is sent again (API-05).
  const [keys] = useState(() => submissionKeys());
  const add = useAction((body: { title: string; text: string }) =>
    api.createKnowledgeDocument(orgId, body, keys.keyFor(JSON.stringify(body))),
  );
  const textError = refusal.errors.fields.text;

  async function submit() {
    onStart();
    const body = { title: title.trim(), text };
    if (!body.title) return refusal.about("title", "Enter a title.");
    if (codePoints(body.title) > MAX_TITLE) {
      return refusal.about("title", `Use at most ${MAX_TITLE} characters.`);
    }
    if (!text.trim()) return refusal.about("text", "Enter some text.");
    if (codePoints(text) > MAX_TEXT) {
      return refusal.about("text", `Use at most ${MAX_TEXT.toLocaleString("en-US")} characters.`);
    }
    refusal.clear();
    const result = await add.run(body);
    if (!result) return;
    if (!result.ok) {
      onRefused(reasonOf(result.error));
      return refusal.show(result.error);
    }
    keys.succeeded();
    setTitle("");
    setText("");
    onAdded(result.value);
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void submit();
  }

  return (
    <form className="inline-form" onSubmit={onSubmit} noValidate>
      <TextField
        label="Title"
        value={title}
        onChange={setTitle}
        error={refusal.errors.fields.title}
        // In UTF-16 units: room for MAX_TITLE characters of any kind; submit checks the count.
        maxLength={MAX_TITLE * 2}
        autoComplete="off"
        dir="auto"
      />
      <div className={styles.field}>
        <label htmlFor={textId}>Text</label>
        {/* Not cut to a length here: a pasted text that is too long is refused, never shortened unseen. */}
        <textarea
          id={textId}
          className={styles.textarea}
          dir="auto"
          value={text}
          onChange={(event) => setText(event.target.value)}
          aria-invalid={textError ? true : undefined}
          aria-describedby={textError ? errorId : undefined}
        />
        {textError && (
          <p id={errorId} className="field-error" role="alert">
            {textError}
          </p>
        )}
      </div>
      <FormError message={refusal.errors.form} />
      <p>
        <button ref={button} type="submit" className="button button-primary" disabled={add.pending}>
          {add.pending ? "Adding…" : "Add text"}
        </button>
      </p>
      <Failed
        error={refusal.failure}
        onRetry={() => {
          // Try again goes away with its error (FE-09): focus waits on the button until the answer comes.
          button.current?.focus();
          void submit();
        }}
      />
    </form>
  );
}

type FileFormHandle = { readAgain: () => void };

function FileForm({ ref, orgId, onStart, onAdded, onRefused }: Forms & { ref: Ref<FileFormHandle> }) {
  const api = useApi();
  const selectId = useId();
  const errorId = useId();
  const form = useRef<HTMLFormElement>(null);
  const select = useRef<HTMLSelectElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const more = useRef<HTMLButtonElement>(null);
  const files = usePagedList(`knowledge-files:${orgId ?? "personal"}`, {
    fetchFirst: (signal) => api.listFiles(orgId, null, { signal }),
    fetchNext: (cursor, signal) => api.listFiles(orgId, cursor, { signal }),
  });
  const [chosen, setChosen] = useState("");
  // While the list is read again, what was read last stays, and with it what is chosen. One chosen from a later page
  // is not on the first page read again: it stays while there are more pages.
  const [kept, setKept] = useState(files.items);
  const held = kept.find((file) => file.id === chosen);
  const elsewhere = held && files.cursor && !files.items.some((file) => file.id === held.id) ? [held] : [];
  const listed = files.first.data === undefined ? kept : [...files.items, ...elsewhere];
  // Only a file whose text is stored can be added: one still being read, or unreadable, has none to give.
  const ready = listed.filter((file) => file.status === "ready");
  const fileId = ready.some((file) => file.id === chosen) ? chosen : "";
  const [moreFailed, setMoreFailed] = useState<unknown>(null);
  const [gone, setGone] = useState(false);
  const note = useRef<HTMLParagraphElement>(null);
  const refusal = useRefusal(["file_id"] as const, "file_id");
  const [keys] = useState(() => submissionKeys());
  const add = useAction((id: string) => api.createKnowledgeDocument(orgId, { file_id: id }, keys.keyFor(id)));
  const focusAfterRender = useFocusAfterRender();
  const fileError = refusal.errors.fields.file_id;

  function readFiles(without = "") {
    setKept(listed.filter((file) => file.id !== without));
    files.restart();
  }

  // A file may have become ready since the list was read, or be gone.
  useImperativeHandle(ref, () => ({
    readAgain() {
      if (!add.pending && !files.first.loading) readFiles();
    },
  }));

  async function submit() {
    onStart();
    setGone(false);
    if (!fileId) return refusal.about("file_id", "Choose a file.");
    refusal.clear();
    const origin = document.activeElement;
    const result = await add.run(fileId);
    if (!result) return;
    if (!result.ok) {
      if (!hasCode(result.error, "NOT_FOUND")) {
        onRefused(reasonOf(result.error));
        return refusal.show(result.error);
      }
      // Deleted elsewhere: the files are read again, rather than this one offered once more.
      onRefused(FILE_GONE);
      setChosen("");
      setGone(true);
      readFiles(fileId);
      if (origin) focusAfterRender(() => note.current, origin);
      return;
    }
    keys.succeeded();
    setChosen("");
    onAdded(result.value);
  }

  async function loadMore() {
    // The button is disabled while it loads, and goes away after the last page.
    const origin = focusIn(more.current);
    setMoreFailed(null);
    const result = await files.loadMore();
    if (!result) return;
    if (!result.ok) setMoreFailed(result.error);
    if (origin) focusAfterRender(() => more.current ?? select.current ?? button.current, origin);
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void submit();
  }

  const loaded = files.first.data !== undefined;
  return (
    // Named, since it takes the focus below.
    <form
      ref={form}
      tabIndex={-1}
      aria-label="Add a file"
      className="inline-form"
      onSubmit={onSubmit}
      noValidate
    >
      {gone && (
        <p ref={note} className="notice notice-warning" role="alert" tabIndex={-1}>
          {FILE_GONE}
        </p>
      )}
      {files.first.loading && ready.length === 0 && <LoadingState label="Loading files…" />}
      {files.first.error !== undefined && (
        // No control of the form is there until the files are: the form keeps the focus, and Tab goes on into it.
        <ErrorState error={files.first.error} onRetry={files.restart} retryFocus={form} />
      )}
      {loaded && ready.length === 0 && !files.cursor && <p role="status">No file is ready to add.</p>}
      {ready.length > 0 && (
        <div className={styles.field}>
          <label htmlFor={selectId}>File</label>
          <select
            ref={select}
            id={selectId}
            className={styles.select}
            value={fileId}
            onChange={(event) => setChosen(event.target.value)}
            aria-invalid={fileError ? true : undefined}
            aria-describedby={fileError ? errorId : undefined}
          >
            <option value="">Choose a file…</option>
            {ready.map((file) => (
              <option key={file.id} value={file.id} dir="auto">
                {file.name}
              </option>
            ))}
          </select>
          {fileError && (
            <p id={errorId} className="field-error" role="alert">
              {fileError}
            </p>
          )}
        </div>
      )}
      <FormError message={refusal.errors.form} />
      <p className="button-row">
        {ready.length > 0 && (
          <button ref={button} type="submit" className="button button-primary" disabled={add.pending}>
            {add.pending ? "Adding…" : "Add file"}
          </button>
        )}
        {files.cursor && (
          <button
            ref={more}
            type="button"
            className="button"
            onClick={() => void loadMore()}
            disabled={files.loadingMore}
          >
            {files.loadingMore ? "Loading…" : "More files"}
          </button>
        )}
      </p>
      {moreFailed !== null && (
        <ErrorState error={moreFailed} onRetry={() => void loadMore()} retryFocus={more} />
      )}
      <Failed
        error={refusal.failure}
        onRetry={() => {
          button.current?.focus();
          void submit();
        }}
      />
      {/* pack:files:start */}
      <p className="muted">
        Only files whose text has been read are listed. <Link href="/files">Upload and manage files</Link>.
      </p>
      {/* pack:files:end */}
    </form>
  );
}
// pack:scrape:start

function PageForm({ orgId, onStart, onAdded, onRefused }: Forms) {
  const api = useApi();
  const button = useRef<HTMLButtonElement>(null);
  const [url, setUrl] = useState("");
  const refusal = useRefusal(["url"] as const, "url");
  const add = useAction((address: string) => api.addKnowledgePage(orgId, { url: address }));

  async function submit() {
    onStart();
    const address = url.trim();
    if (!address) return refusal.about("url", "Enter the address of a page.");
    if (codePoints(address) > MAX_URL) return refusal.about("url", `Use at most ${MAX_URL} characters.`);
    refusal.clear();
    const result = await add.run(address);
    if (!result) return;
    if (!result.ok) {
      onRefused(reasonOf(result.error));
      return refusal.show(result.error);
    }
    setUrl("");
    onAdded(result.value);
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void submit();
  }

  return (
    <form className="inline-form" onSubmit={onSubmit} noValidate>
      <TextField
        label="Address of the page"
        value={url}
        onChange={setUrl}
        error={refusal.errors.fields.url}
        type="url"
        inputMode="url"
        autoComplete="off"
        maxLength={MAX_URL * 2}
      >
        <button ref={button} type="submit" className="button button-primary" disabled={add.pending}>
          {add.pending ? "Reading the page…" : "Add page"}
        </button>
      </TextField>
      <FormError message={refusal.errors.form} />
      <p className="muted">The page is read once, now, and its text is kept with its address.</p>
      <Failed
        error={refusal.failure}
        onRetry={() => {
          button.current?.focus();
          void submit();
        }}
      />
    </form>
  );
}
// pack:scrape:end
