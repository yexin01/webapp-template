/**
 * The messages as the page shows them, and what each event of an answer does to them. Plain functions: the stream,
 * a later read of the conversation and a message just sent all end in the same shapes.
 */
import type { AssistantEvent } from "@/lib/api/assistant-stream";
import type { Schemas } from "@/lib/api/client";

/** A tool the answer used; `ok` is null while it is still running. */
export type ToolPart = Omit<Schemas["ToolPart"], "ok"> & { ok: boolean | null };
export type Part = Schemas["TextPart"] | ToolPart;

export type Message = Pick<Schemas["Message"], "id" | "role" | "status" | "error_code"> & {
  parts: Part[];
  /** What the stream said of a failure, shown until the conversation is loaded again. */
  reason?: string;
  /** Set on an answer whose ID is not known yet: the ID of the message it answers. */
  answers?: string;
  /** Set on a message sent from here that the API has not shown yet: it may or may not have it. */
  unconfirmed?: true;
  /** Set on a message sent from here: a read that does not show it does not take it off the page. */
  sentHere?: true;
};

/** A part as the page keeps it. An API one deployment older names no documents: none, then. */
const kept = (part: Schemas["TextPart"] | Schemas["ToolPart"]): Part =>
  part.type === "tool" ? { ...part, documents: part.documents ?? [] } : part;

export const fromStored = ({ id, role, status, error_code, parts }: Schemas["Message"]): Message => ({
  id,
  role,
  status,
  error_code,
  parts: parts.map(kept),
});

/** The words of a message, without its tools. */
export const textOf = (message: Message): string =>
  message.parts.map((part) => (part.type === "text" ? part.text : "")).join("");

/** The message sent from here and the answer that is awaited, before the API has named it. */
export function sentNow(id: string, text: string): [Message, Message] {
  const question: Message = {
    id,
    role: "user",
    status: "complete",
    error_code: null,
    parts: [{ type: "text", text }],
    unconfirmed: true,
    sentHere: true,
  };
  const answer: Message = {
    id: pendingId(id),
    role: "assistant",
    status: "running",
    error_code: null,
    parts: [],
    answers: id,
  };
  return [question, answer];
}

export const pendingId = (messageId: string) => `pending:${messageId}`;

/**
 * `current` with the message being sent and the answer awaited, in place of an earlier try of it that the API is not
 * known to have. A stored message is never moved: only its answer is awaited anew.
 */
export function asked(current: Message[], id: string, text: string): Message[] {
  const [question, answer] = sentNow(id, text);
  const rest = current.filter(
    (message) => message.answers !== id && !(message.id === id && message.unconfirmed),
  );
  return rest.some((message) => message.id === id) ? [...rest, answer] : [...rest, question, answer];
}

/** `current` with the API's name for the answer to the message `id`, which it has, then. */
export function named(current: Message[], id: string, answerId: string): Message[] {
  return current.map((message) => {
    if (message.id === id) return { ...message, unconfirmed: undefined };
    if (message.id === pendingId(id)) return { ...message, id: answerId, answers: undefined };
    return message;
  });
}

/** `current` without the message `id` and the answer awaited for it: the API did not keep them. */
export function discarded(current: Message[], id: string): Message[] {
  return current.filter((message) => message.answers !== id && !(message.id === id && message.unconfirmed));
}

/** What an event of the stream does to the answer it belongs to. */
export function applyEvent(answer: Message, event: Exclude<AssistantEvent, { type: "started" }>): Message {
  if (event.type === "text") {
    const last = answer.parts.at(-1);
    const parts: Part[] =
      last?.type === "text"
        ? [...answer.parts.slice(0, -1), { type: "text", text: last.text + event.text }]
        : [...answer.parts, { type: "text", text: event.text }];
    return { ...answer, parts };
  }
  if (event.type === "tool_started") {
    const { call_id, name, label, arguments: shownArguments } = event;
    const tool: ToolPart = {
      type: "tool",
      call_id,
      name,
      label,
      arguments: shownArguments,
      ok: null,
      sources: [],
      documents: [],
    };
    return { ...answer, parts: [...answer.parts, tool] };
  }
  if (event.type === "tool_finished") {
    const parts = answer.parts.map((part) =>
      part.type === "tool" && part.call_id === event.call_id && part.ok === null
        ? { ...part, ok: event.ok, sources: event.sources, documents: event.documents ?? [] }
        : part,
    );
    return { ...answer, parts };
  }
  if (event.type === "completed") return fromStored(event.message);
  return { ...answer, status: "failed", error_code: event.code, reason: event.message };
}

/**
 * `current` with a page of the newest messages, as the API lists them, newest first; `whole` when the page is the
 * whole conversation. One that is there already is replaced where it is, one that is not goes after the message
 * before it in the conversation (at the end when that one is not shown), and an answer that was awaited goes once
 * the message it answers is stored. One that the read should show and does not is gone, as the API removes a message
 * it refused: unless this page sent it, or awaits its answer.
 */
export function merge(current: Message[], newest: Schemas["Message"][], whole = false): Message[] {
  const stored = new Map(newest.map((message) => [message.id, fromStored(message)]));
  const listed = new Set(stored.keys());
  // Where the read begins to speak of what is shown: what is before it can be older than its page.
  const first = current.findIndex((message) => listed.has(message.id));
  const from = whole ? 0 : first === -1 ? current.length : first;
  const next: Message[] = [];
  for (const [index, message] of current.entries()) {
    if (message.answers !== undefined && listed.has(message.answers)) continue;
    const fresh = stored.get(message.id);
    stored.delete(message.id);
    if (!fresh) {
      if (index < from || message.sentHere || message.answers !== undefined) next.push(message);
      continue;
    }
    // Why the stream said it failed is kept for as long as the API says it failed.
    if (message.reason && fresh.status === "failed") next.push({ ...fresh, reason: message.reason });
    else next.push(message.sentHere ? { ...fresh, sentHere: true } : fresh);
  }
  const inOrder = [...newest].reverse();
  inOrder.forEach((message, index) => {
    const fresh = stored.get(message.id);
    if (!fresh) return;
    const before = inOrder[index - 1];
    const at = before ? next.findIndex((shown) => shown.id === before.id) : -1;
    next.splice(at === -1 ? next.length : at + 1, 0, fresh);
  });
  return next;
}

/** `current` with an earlier page before it, newest first as the API lists it. */
export function withEarlier(current: Message[], page: Schemas["Message"][]): Message[] {
  const shown = new Set(current.map((message) => message.id));
  return [
    ...page
      .filter((message) => !shown.has(message.id))
      .map(fromStored)
      .reverse(),
    ...current,
  ];
}

/** Why an answer is not whole, by the code that was stored with it. */
const WHY: Record<string, string> = {
  interrupted: "The answer was interrupted.",
  time_up: "The answer took longer than the time allowed.",
  refused: "The model declined to answer.",
  max_tokens: "The answer was cut before it began: it reached the longest length allowed.",
  empty_answer: "The model gave no answer.",
  unavailable: "The conversation was no longer available.",
  RATE_LIMITED: "Too many requests reached the model. Wait a moment before trying again.",
  BUDGET_EXCEEDED: "The budget for the model is used up. Try again later.",
  CONTEXT_TOO_LONG: "The conversation is too long for the model. Start a new one.",
  DEPENDENCY_UNAVAILABLE: "The model did not answer. Try again.",
  NOT_CONFIGURED:
    "No language model is configured, or the provider refused the request. Whoever runs this app has to set that right.",
};

export const whyNotWhole = (code: string | null) =>
  code && Object.hasOwn(WHY, code) ? WHY[code]! : "The answer could not be completed.";
