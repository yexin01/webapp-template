"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useId, useRef, useState, type DragEvent, type ReactNode } from "react";

import { presentError } from "@/lib/api/errors";
import { signInUrlFor } from "@/lib/page-access";
import { focusIn, useFocusAfterRender } from "@/ui/use-focus-after-render";

import { formatBytes, uploadProblem } from "./describe";
import styles from "./files.module.css";
import type { Upload, UploadQueue } from "./upload-queue";

/** How often a screen reader is told how far the uploads are: more often would talk over everything else. */
export const PROGRESS_EVERY_MS = 5000;

const countOfFiles = (count: number) => (count === 1 ? "1 file" : `${count} files`);
const notFailed = (uploads: readonly Upload[]) => uploads.filter((upload) => upload.status !== "failed");

function progressOf(uploads: readonly Upload[]): string {
  const active = notFailed(uploads);
  const size = active.reduce((total, upload) => total + upload.size, 0);
  const sent = active.reduce((total, upload) => total + upload.sent, 0);
  if (size === 0) return "";
  return `Uploading ${countOfFiles(active.length)}: ${Math.floor((sent / size) * 100)}% done.`;
}

function stateOf({ status, sent, size }: Upload): string {
  if (status === "queued") return "Waiting";
  if (status === "starting") return "Starting…";
  if (status === "finishing") return "Finishing…";
  return `${Math.floor((sent / size) * 100)}%`;
}

/** The files and the number of folders of a drop. Read at once: the DataTransfer is emptied after the event. */
function readDrop(data: DataTransfer): { chosen: File[]; folders: number } {
  const items = Array.from(data.items ?? []).filter((item) => item.kind === "file");
  // A browser without items: its files are all there is.
  if (items.length === 0) return { chosen: Array.from(data.files), folders: 0 };
  const chosen: File[] = [];
  let folders = 0;
  for (const item of items) {
    if (item.webkitGetAsEntry?.()?.isDirectory) folders += 1;
    else {
      const file = item.getAsFile();
      if (file) chosen.push(file);
    }
  }
  return { chosen, folders };
}

const carriesFiles = (data: DataTransfer | null) => data?.types.includes("Files") ?? false;

/** A line about what was not taken. */
type Problem = { key: string; line: ReactNode };

/** A line about one file: its name is its owner's words, and bdi keeps their direction apart from the sentence's. */
const about = (name: string, rest: string) => (
  <>
    “<bdi>{name}</bdi>” {rest}
  </>
);

/**
 * Where files are chosen or dropped, and the uploads under way (FILE-02, FILE-03). What the API refuses is said
 * next to the file it refused.
 */
export function UploadArea({
  queue,
  uploads,
  canCreate,
}: {
  queue: Pick<UploadQueue, "add" | "cancel" | "retry" | "retryAll">;
  uploads: readonly Upload[];
  /** The API's decision (`can.create`); the uploads already on screen stay either way. */
  canCreate: boolean;
}) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const choose = useRef<HTMLButtonElement>(null);
  const zone = useRef<HTMLDivElement>(null);
  const rows = useRef(new Map<string, HTMLLIElement>());
  /** What had focus and is gone, until focus has been moved: a row, by its place, or the button that retries all. */
  const lost = useRef<number | "all" | null>(null);
  const [over, setOver] = useState(false);
  const [problems, setProblems] = useState<Problem[]>([]);
  const [spoken, setSpoken] = useState("");
  const latest = useRef(uploads);
  const pathname = usePathname();
  const focusAfterRender = useFocusAfterRender();
  const active = notFailed(uploads).length > 0;
  const retryable = uploads.filter((upload) => upload.retryable);
  // What was said last is not said again when an upload starts over.
  if (!active && spoken) setSpoken("");

  useEffect(() => {
    latest.current = uploads;
    // A row whose button had focus was finished, cancelled, or removed: focus goes to its neighbor (FE-09). Retry
    // all goes once one failure is left, and that row's Retry takes its place.
    const at = lost.current;
    if (at === null) return;
    lost.current = null;
    if (document.activeElement !== document.body) return;
    const next =
      at === "all"
        ? (uploads.find((upload) => upload.retryable) ?? uploads[0])
        : uploads[Math.min(at, uploads.length - 1)];
    const button = next && rows.current.get(next.key)?.querySelector("button");
    (button ?? choose.current)?.focus();
  });

  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setSpoken(progressOf(latest.current)), PROGRESS_EVERY_MS);
    return () => window.clearInterval(timer);
  }, [active]);

  useEffect(() => {
    // A file dropped beside the zone would be opened in this tab, in place of the page and its uploads.
    const refuse = (event: globalThis.DragEvent) => {
      if (!carriesFiles(event.dataTransfer) || zone.current?.contains(event.target as Node)) return;
      event.preventDefault();
      if (event.type === "dragover" && event.dataTransfer) event.dataTransfer.dropEffect = "none";
    };
    window.addEventListener("dragover", refuse);
    window.addEventListener("drop", refuse);
    return () => {
      window.removeEventListener("dragover", refuse);
      window.removeEventListener("drop", refuse);
    };
  }, []);

  function add(chosen: File[], folders = 0) {
    const { duplicates, empty } = queue.add(chosen);
    const said: Problem[] = [];
    const say = (key: string, line: ReactNode) => said.push({ key, line });
    if (folders > 0) say("folder", "A folder cannot be uploaded: choose the files in it instead.");
    if (chosen.length === 0 && folders === 0)
      say("nothing", "Nothing to upload: drop files, not text or links.");
    if (duplicates.length > 0) {
      say(
        "duplicate",
        duplicates.length === 1
          ? about(duplicates[0]!, "is already being uploaded.")
          : `${duplicates.length} files are already being uploaded.`,
      );
    }
    if (empty.length > 0) {
      say(
        "empty",
        empty.length === 1
          ? about(empty[0]!, "is empty, so it was not added.")
          : `${empty.length} files are empty, so they were not added.`,
      );
    }
    setProblems(said);
    const added = chosen.length - duplicates.length - empty.length;
    if (added > 0) setSpoken(`Uploading ${countOfFiles(added)}.`);
  }

  function onDragOver(event: DragEvent) {
    event.preventDefault();
    setOver(true);
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setOver(false);
    const { chosen, folders } = readDrop(event.dataTransfer);
    add(chosen, folders);
  }

  function rowRef(key: string, index: number) {
    return (row: HTMLLIElement | null) => {
      if (!row) return;
      rows.current.set(key, row);
      return () => {
        // Also when the row only renders again; focus is then still in it, and nothing moves.
        if (row.contains(document.activeElement)) lost.current = index;
        rows.current.delete(key);
      };
    };
  }

  function retryAllRef(button: HTMLButtonElement | null) {
    if (!button) return;
    return () => {
      // As for a row: also when it only renders again, and then nothing moves.
      if (button === document.activeElement) lost.current = "all";
    };
  }

  function retry(key: string, button: Element) {
    const origin = focusIn(button);
    queue.retry(key);
    // Retry goes away with the failure: focus goes to Cancel, which takes its place.
    if (origin) focusAfterRender(() => rows.current.get(key)?.querySelector("button"), origin);
  }

  function retryAll(button: Element) {
    const origin = focusIn(button);
    const first = retryable[0]?.key ?? "";
    setSpoken(`Uploading ${countOfFiles(queue.retryAll())}.`);
    // The button goes with the failures: the first of the retried rows takes the keyboard.
    if (origin) focusAfterRender(() => rows.current.get(first)?.querySelector("button"), origin);
  }

  return (
    <section className="card" aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>Add files</h2>
      {canCreate && (
        <div
          ref={zone}
          className={styles.zone}
          data-over={over}
          data-testid="drop-zone"
          onDragOver={onDragOver}
          onDragLeave={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(false);
          }}
          onDrop={onDrop}
        >
          <p className={styles.hint}>Drop files here, or</p>
          <button
            ref={choose}
            type="button"
            className="button button-primary"
            onClick={() => input.current?.click()}
          >
            Choose files
          </button>
          <input
            ref={input}
            type="file"
            multiple
            hidden
            onChange={(event) => {
              const chosen = Array.from(event.target.files ?? []);
              // So that the same file chosen again is a change again.
              event.target.value = "";
              if (chosen.length > 0) add(chosen);
            }}
          />
        </div>
      )}
      {/* Both stay mounted, so each message is read. */}
      <div role="status" aria-live="polite">
        {problems.length > 0 && (
          <ul className={`notice notice-warning ${styles.problems}`}>
            {problems.map(({ key, line }) => (
              <li key={key}>{line}</li>
            ))}
          </ul>
        )}
      </div>
      <p className="visually-hidden" role="status" aria-live="polite">
        {spoken}
      </p>
      {active && <p className="muted">Keep this page open until your uploads finish.</p>}
      {retryable.length > 1 && (
        <button
          ref={retryAllRef}
          type="button"
          className="button button-small"
          onClick={(event) => retryAll(event.currentTarget)}
        >
          Retry all
        </button>
      )}
      {uploads.length > 0 && (
        <ul className="list">
          {uploads.map((upload, index) => {
            const name = `${id}-name-${upload.key}`;
            const cancel = `${id}-cancel-${upload.key}`;
            const again = `${id}-retry-${upload.key}`;
            const failed = upload.status === "failed";
            return (
              // Buttons are named through aria-labelledby: error reports copy aria-label, never text.
              <li key={upload.key} ref={rowRef(upload.key, index)} className="list-item">
                <span id={name} dir="auto">
                  {upload.name}
                </span>
                <span className="muted">{formatBytes(upload.size)}</span>
                {failed ? (
                  <p className={`field-error ${styles.failure}`} role="alert">
                    {/* The message is read by itself, so it says which file it is about. */}
                    <span className="visually-hidden">{upload.name}: </span>
                    {uploadProblem(upload.error)}
                    {/* The way back in, as the other pages' error view gives it. */}
                    {presentError(upload.error).action === "sign-in" && (
                      <>
                        {" "}
                        <Link href={signInUrlFor(pathname, window.location.search)}>Sign in</Link>
                      </>
                    )}
                  </p>
                ) : (
                  <span className={styles.progress}>
                    <progress aria-labelledby={name} max={upload.size} value={upload.sent} />
                    <span className="muted">{stateOf(upload)}</span>
                  </span>
                )}
                <span className="button-row">
                  {upload.retryable && (
                    <button
                      id={again}
                      type="button"
                      className="button button-small"
                      aria-labelledby={`${again} ${name}`}
                      onClick={(event) => retry(upload.key, event.currentTarget)}
                    >
                      Retry
                    </button>
                  )}
                  {/* aria-disabled, not disabled: a disabled button drops the focus it has. */}
                  <button
                    id={cancel}
                    type="button"
                    className={`button button-small ${styles.cancel}`}
                    aria-labelledby={`${cancel} ${name}`}
                    aria-disabled={upload.status === "finishing"}
                    onClick={() => queue.cancel(upload.key)}
                  >
                    {failed ? "Remove" : "Cancel"}
                  </button>
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
