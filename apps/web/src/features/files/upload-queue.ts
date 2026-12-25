/**
 * The uploads of one screen, three at a time (FILE-02, FILE-03). Each file goes through the three steps of the API:
 * it is declared, its bytes go to the signed address, and the upload is completed. A file is declared only when its
 * turn comes, so that no address is older than its upload.
 *
 * A retry takes the path that is left: a create that failed is sent again under the same Idempotency-Key; an upload
 * the store took is only completed again; an address that expired, or that the store refused, is given up (its row is
 * deleted) for a new one. A declaration the API refused for what the file is (its name, type or size) has no retry.
 *
 * Framework-free, so that all of that is tested without a browser. Nothing is retried by itself, and once stopped (the
 * page is left, or the user or tenant changes) it asks the API for nothing more.
 */
import type { Schemas } from "@/lib/api/client";
import { ApiError, hasCode } from "@/lib/api/errors";

import { isRefusal, type PutOptions } from "./upload";

export const MAX_PARALLEL = 3;
/** An address that runs out within this is not worth starting on. */
const EXPIRY_MARGIN_MS = 10_000;

export type UploadStatus = "queued" | "starting" | "uploading" | "finishing" | "failed";

export type Upload = Readonly<{
  key: string;
  name: string;
  size: number;
  status: UploadStatus;
  /** Bytes the store has taken so far. */
  sent: number;
  error: unknown;
  /** The row the API made for it, once there is one. */
  fileId: string | null;
  /** Failed, and trying again can end otherwise. */
  retryable: boolean;
}>;

export type UploadPort = {
  declare: (body: Schemas["NewFile"], idempotencyKey: string) => Promise<Schemas["CreatedFile"]>;
  send: (target: Schemas["UploadTarget"], file: Blob, options: PutOptions) => Promise<void>;
  complete: (id: string) => Promise<Schemas["FileOut"]>;
  /** Deletes the row of an upload that was given up. */
  discard: (id: string) => Promise<unknown>;
  done: (file: Schemas["FileOut"]) => void;
  /**
   * An upload was taken off the list and its row stays, as it was declared: its completion failed, so the server may
   * have the file.
   */
  kept: (row: Schemas["FileOut"]) => void;
};

/** What was not added, by name: the same file again while it is in the list, and empty files. */
export type AddResult = { duplicates: string[]; empty: string[] };

type Entry = {
  key: string;
  file: File;
  identity: string;
  status: UploadStatus;
  sent: number;
  error: unknown;
  idempotencyKey: string;
  /** The declared row and the address for its bytes. */
  created: Schemas["CreatedFile"] | null;
  /** The store has the bytes: only the completion is left. */
  taken: boolean;
  /** The address is no good: the row goes, and the file is declared anew. */
  stale: boolean;
  /** The declaration was refused for what the file is: sent again, it would be refused again. */
  hopeless: boolean;
  run: AbortController | null;
};

type Stage = "declare" | "send" | "complete";

/** Two files are one file here when their name, size and time of change agree: a browser says no more. */
const identityOf = (file: File) => JSON.stringify([file.name, file.size, file.lastModified]);

/**
 * The type a file is declared as. A browser names none for what it does not know, and the API reads the real one from
 * the bytes. Two names say what the bytes cannot: an email (`.eml`) has no magic bytes, and is one only when it is
 * declared as one; and where Office is installed, Windows calls an `.rtf` file a Word document, which is refused.
 */
function declaredType(file: File): string {
  const name = file.name.toLowerCase();
  if (name.endsWith(".eml") && ["", "text/plain", "application/octet-stream"].includes(file.type)) {
    return "message/rfc822";
  }
  if (name.endsWith(".rtf") && file.type === "application/msword") return "application/rtf";
  return file.type || "application/octet-stream";
}

/** A 400 or a 422 is about the request itself, and a file's name, type and size stay what they are. */
const refusedForGood = (error: unknown) => error instanceof ApiError && [400, 422].includes(error.status);

const view = ({ key, file, status, sent, error, created, hopeless }: Entry): Upload => ({
  key,
  name: file.name,
  size: file.size,
  status,
  sent,
  error,
  fileId: created?.file.id ?? null,
  retryable: status === "failed" && !hopeless,
});

export class UploadQueue {
  private port: UploadPort;
  private readonly now: () => number;
  private readonly newKey: () => string;
  private entries: Entry[] = [];
  private current: readonly Upload[] = [];
  private readonly listeners = new Set<() => void>();
  private running = 0;
  private stopped = false;

  constructor(
    port: UploadPort,
    now: () => number = Date.now,
    newKey: () => string = () => crypto.randomUUID(),
  ) {
    this.port = port;
    this.now = now;
    this.newKey = newKey;
  }

  /** Calls the client and the handlers of the latest render from here on: the queue outlives renders. */
  connect(port: UploadPort): void {
    this.port = port;
  }

  /** For React's useSyncExternalStore: the same array until something changes. */
  readonly snapshot = (): readonly Upload[] => this.current;

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  add(files: readonly File[]): AddResult {
    const result: AddResult = { duplicates: [], empty: [] };
    for (const file of files) {
      if (file.size === 0) {
        result.empty.push(file.name);
        continue;
      }
      const identity = identityOf(file);
      const same = this.entries.find((entry) => entry.identity === identity);
      if (same && same.status !== "failed") {
        result.duplicates.push(file.name);
        continue;
      }
      // Chosen again after it failed: this is the new attempt.
      if (same) this.dismiss(same.key);
      this.entries.push({
        key: this.newKey(),
        file,
        identity,
        status: "queued",
        sent: 0,
        error: undefined,
        idempotencyKey: this.newKey(),
        created: null,
        taken: false,
        stale: false,
        hopeless: false,
        run: null,
      });
    }
    this.changed();
    this.pump();
    return result;
  }

  /**
   * Takes one upload off the list and, when its bytes are not all in the store, deletes its row. After a completion
   * that failed the row stays, and the screen is told of it (`kept`): the server may have completed it, and deleting
   * it would delete the file. A completion under way runs to its end, and the file can be deleted then.
   */
  cancel(key: string): void {
    const entry = this.find(key);
    if (!entry || entry.status === "finishing") return;
    const running = entry.status === "starting" || entry.status === "uploading";
    this.remove(entry);
    // A running upload notices and discards its row itself, once it knows of it.
    if (running) entry.run?.abort();
    else if (!entry.taken) void this.discard(entry);
    else if (entry.created) this.port.kept(entry.created.file);
  }

  /** Takes a failed upload off the list. */
  dismiss(key: string): void {
    this.cancel(key);
  }

  retry(key: string): void {
    const entry = this.find(key);
    if (entry) this.requeue([entry]);
  }

  /** Retries every upload that can be, each under the turn it had; answers how many those are. */
  retryAll(): number {
    return this.requeue(this.entries);
  }

  private requeue(entries: readonly Entry[]): number {
    const again = entries.filter((entry) => entry.status === "failed" && !entry.hopeless);
    for (const entry of again) Object.assign(entry, { status: "queued", error: undefined, sent: 0 });
    if (again.length > 0) {
      this.changed();
      this.pump();
    }
    return again.length;
  }

  /** The screen is gone: what runs is aborted, and nothing more is asked of the API. */
  stop(): void {
    this.stopped = true;
    for (const entry of this.entries) entry.run?.abort();
  }

  /** Undoes stop(), which React's Strict Mode calls once on mounting. */
  resume(): void {
    if (!this.stopped) return;
    this.stopped = false;
    for (const entry of this.entries) if (entry.status !== "failed") entry.status = "queued";
    this.changed();
    this.pump();
  }

  private find(key: string): Entry | undefined {
    return this.entries.find((entry) => entry.key === key);
  }

  private remove(entry: Entry): void {
    this.entries = this.entries.filter((other) => other !== entry);
    this.changed();
  }

  private changed(): void {
    this.current = this.entries.map(view);
    for (const listener of this.listeners) listener();
  }

  private pump(): void {
    if (this.stopped) return;
    for (const entry of this.entries) {
      if (this.running >= MAX_PARALLEL) return;
      if (entry.status !== "queued") continue;
      this.running += 1;
      void this.upload(entry).finally(() => {
        this.running -= 1;
        this.pump();
      });
    }
  }

  private async upload(entry: Entry): Promise<void> {
    const run = new AbortController();
    entry.run = run;
    // False once cancelled (no longer listed) or stopped (aborted).
    const alive = () => !run.signal.aborted && this.entries.includes(entry);
    const set = (patch: Partial<Entry>) => {
      Object.assign(entry, patch);
      this.changed();
    };
    let stage: Stage = "declare";
    set({ status: "starting", error: undefined });
    try {
      if (entry.stale) await this.discard(entry);
      if (!alive()) return await this.abandon(entry);
      if (!entry.taken) {
        let created = entry.created ?? (await this.declare(entry));
        // Once only: a clock that is ahead would find every address expired, and the store is the judge of that.
        if (alive() && this.expired(created)) {
          await this.discard(entry);
          if (alive()) created = await this.declare(entry);
        }
        if (!alive()) return await this.abandon(entry);
        stage = "send";
        set({ status: "uploading", sent: 0 });
        await this.port.send(created.upload, entry.file, {
          signal: run.signal,
          onProgress: (sent) => {
            if (alive()) set({ sent: Math.min(sent, entry.file.size) });
          },
        });
        if (!alive()) return await this.abandon(entry);
        entry.taken = true;
      }
      stage = "complete";
      set({ status: "finishing", sent: entry.file.size });
      const id = entry.created?.file.id ?? "";
      const file = await this.port.complete(id);
      // Stopped meanwhile: the next read of the list shows the file.
      if (!alive()) return;
      this.remove(entry);
      this.port.done(file);
    } catch (error) {
      if (!alive()) return await this.abandon(entry);
      this.fail(entry, stage, error);
    }
  }

  private async declare(entry: Entry): Promise<Schemas["CreatedFile"]> {
    const { file } = entry;
    const created = await this.port.declare(
      { name: file.name, media_type: declaredType(file), size_bytes: file.size },
      entry.idempotencyKey,
    );
    entry.created = created;
    return created;
  }

  private expired(created: Schemas["CreatedFile"]): boolean {
    return Date.parse(created.upload.expires_at) - this.now() <= EXPIRY_MARGIN_MS;
  }

  /** Deletes the row, if any; the next declaration is a new create, with a key of its own. */
  private async discard(entry: Entry): Promise<void> {
    const id = entry.created?.file.id;
    if (id === undefined) return;
    Object.assign(entry, { created: null, taken: false, stale: false, idempotencyKey: this.newKey() });
    // A row that cannot be deleted now is swept a day later (FILE-08).
    await this.port.discard(id).catch(() => undefined);
  }

  /** After a cancel, the row that this run made goes. After stop(), nothing more is sent. */
  private async abandon(entry: Entry): Promise<void> {
    if (!this.stopped && !this.entries.includes(entry)) await this.discard(entry);
  }

  private fail(entry: Entry, stage: Stage, error: unknown): void {
    if (stage === "send") entry.stale = isRefusal(error);
    // What arrived will not do (another size or type, or not all of it): send it again.
    if (stage === "complete" && hasCode(error, "CONFLICT")) entry.taken = false;
    // The row is gone (deleted elsewhere, or swept): declare the file anew.
    if (stage === "complete" && hasCode(error, "NOT_FOUND")) {
      Object.assign(entry, { created: null, taken: false, idempotencyKey: this.newKey() });
    }
    Object.assign(entry, { status: "failed", error, hopeless: stage === "declare" && refusedForGood(error) });
    this.changed();
  }
}
