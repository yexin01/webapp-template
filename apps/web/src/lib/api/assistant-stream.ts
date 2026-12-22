/**
 * The answer of the assistant as it arrives: server-sent events (AST-06), read from the body of the send request.
 * `client.ts` sends that request, with the token, the retry after a 401 and the errors of every other call; this
 * file reads what comes back. A stream that ends without `completed` or `failed`, however it ends (a connection that
 * drops, a proxy that gives up, a server that dies), is an interrupted answer: `readAnswer` returns null for it.
 */
import { ApiError } from "./errors";
import type { components } from "./schema";

export type AssistantEvent = components["schemas"]["AssistantEvent"];
/** The event that ends an answer. */
export type AnswerEnd = Extract<AssistantEvent, { type: "completed" | "failed" }>;

/**
 * The longest silence after which a connection counts as dead. The API sends a comment every 15 seconds while it
 * waits for the model or a tool, so four missed in a row is no wait but a lost connection.
 */
export const STREAM_IDLE_TIMEOUT_MS = 60_000;

/**
 * What the transport does with the response of a send, under the deadline for the answer to begin: what refuses a
 * run is read whole, as every other error is, and a stream is handed on unread.
 */
export async function eventStream(response: Response): Promise<Response> {
  const { status, statusText, headers } = response;
  if (!response.ok) return new Response(await response.text(), { status, statusText, headers });
  if (!headers.get("Content-Type")?.startsWith("text/event-stream")) {
    void response.body?.cancel();
    throw ApiError.unexpectedResponse(status);
  }
  return response;
}

type ReadOptions = {
  /** Aborted to stop: the request's connection is closed, which stops the run, and the read rejects. */
  signal?: AbortSignal;
  onEvent: (event: AssistantEvent) => void;
  idleMs?: number;
};

/**
 * Hands each event of `body` to `onEvent`, in order, and returns the one that ended the answer, or null when the
 * stream ended without one. An event of a type this build does not know is skipped, so a newer API may add some.
 * The only rejection is the abort of `signal`.
 */
export async function readAnswer(
  body: ReadableStream<Uint8Array>,
  { signal, onEvent, idleMs = STREAM_IDLE_TIMEOUT_MS }: ReadOptions,
): Promise<AnswerEnd | null> {
  const reader = body.getReader();
  // Cancelling the body closes the request's connection; a read under way then resolves as done.
  const close = () => void reader.cancel().catch(() => undefined);
  let idle: ReturnType<typeof setTimeout> | undefined;
  const stillThere = () => {
    clearTimeout(idle);
    idle = setTimeout(close, idleMs);
  };
  signal?.addEventListener("abort", close, { once: true });
  const events = eventsOf();
  const decoder = new TextDecoder();
  try {
    signal?.throwIfAborted();
    stillThere();
    for (;;) {
      let chunk: ReadableStreamReadResult<Uint8Array>;
      try {
        chunk = await reader.read();
      } catch {
        chunk = { done: true, value: undefined }; // the connection dropped: what was read is all there is
      }
      signal?.throwIfAborted();
      if (chunk.done) return null;
      stillThere();
      for (const event of events(decoder.decode(chunk.value, { stream: true }))) {
        onEvent(event);
        if (event.type === "completed" || event.type === "failed") return event;
      }
    }
  } finally {
    clearTimeout(idle);
    signal?.removeEventListener("abort", close);
    close();
  }
}

/**
 * A parser of the stream's text, fed piece by piece, wherever the pieces are cut. An event is the `data:` lines
 * before a blank line; a line that begins with ":" is a comment (the API's pings). Each character is looked at once:
 * a line that arrives in many pieces is joined when it ends, not each time.
 */
function eventsOf(): (text: string) => AssistantEvent[] {
  let pieces: string[] = [];
  let data: string[] = [];
  return (text) => {
    const found: AssistantEvent[] = [];
    let start = 0;
    for (let end = text.indexOf("\n"); end !== -1; end = text.indexOf("\n", start)) {
      pieces.push(text.slice(start, end));
      start = end + 1;
      const whole = pieces.join("");
      pieces = [];
      const line = whole.endsWith("\r") ? whole.slice(0, -1) : whole;
      if (line === "") {
        const event = data.length > 0 ? eventIn(data.join("\n")) : null;
        data = [];
        if (event) found.push(event);
      } else if (line.startsWith("data:")) {
        data.push(line.slice(line.startsWith("data: ") ? 6 : 5));
      }
    }
    if (start < text.length) pieces.push(text.slice(start));
    return found;
  };
}

/** The fields a known event must have, and what each is, so that a broken one is skipped and not shown. */
const SHAPES: Record<AssistantEvent["type"], Record<string, "string" | "boolean" | "object">> = {
  started: { conversation_id: "string", user_message_id: "string", message_id: "string" },
  text: { text: "string" },
  tool_started: { call_id: "string", name: "string", label: "string", arguments: "string" },
  tool_finished: { call_id: "string", ok: "boolean", sources: "object" },
  completed: { message: "object" },
  failed: { code: "string", message: "string" },
};

function eventIn(data: string): AssistantEvent | null {
  let value: unknown;
  try {
    value = JSON.parse(data);
  } catch {
    return null;
  }
  if (typeof value !== "object" || value === null) return null;
  const event = value as Record<string, unknown>;
  const type = event.type;
  if (typeof type !== "string" || !Object.hasOwn(SHAPES, type)) return null;
  const shape = SHAPES[type as AssistantEvent["type"]];
  const fits = Object.entries(shape).every(
    ([name, kind]) => typeof event[name] === kind && event[name] !== null,
  );
  return fits ? (event as AssistantEvent) : null;
}
