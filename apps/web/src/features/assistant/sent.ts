/**
 * What the page knows of the last message it sent, as plain functions: the component tells what happened and does
 * what these say. Until the API says it has a message, or a read of the conversation shows it, the message is
 * unconfirmed: the API may or may not have it. The rules, all of one kind:
 *
 * - The same words are sent with the same ID only while the message is unconfirmed, so that the API never answers
 *   it twice (AST-07); once it is settled, the same words are a new message.
 * - While the conversation stays open, words leave the page only for the API: what the API is not known to have is
 *   still in the box or the thread. Leaving drops it, as it drops what is in the box.
 */
import { ApiError } from "@/lib/api/errors";

export type Sent =
  /** Nothing has been sent. */
  | { state: "none" }
  /** The API may or may not have it. */
  | { state: "unconfirmed"; id: string; text: string }
  /** The API has it: it said so, or a read showed it. */
  | { state: "stored"; id: string }
  /** The API answered that it did not keep it. */
  | { state: "refused"; id: string };

export type SentEvent =
  /** A message goes to the API: `id` as `idFor` chose it. */
  | { type: "sent"; id: string; text: string }
  /** The API showed these messages: the first event of an answer, or any read of the conversation. */
  | { type: "shown"; ids: readonly string[] }
  /** The API answered that it has not got the last message. */
  | { type: "refused" };

export const NOTHING_SENT: Sent = { state: "none" };

export function sentReducer(sent: Sent, event: SentEvent): Sent {
  if (event.type === "sent") return { state: "unconfirmed", id: event.id, text: event.text };
  if (sent.state === "none") return sent;
  if (event.type === "shown") return event.ids.includes(sent.id) ? { state: "stored", id: sent.id } : sent;
  return sent.state === "unconfirmed" ? { state: "refused", id: sent.id } : sent;
}

/** The ID to send `text` with: that of the unconfirmed message with these words, else one that `fresh` makes. */
export const idFor = (sent: Sent, text: string, fresh: () => string): string =>
  sent.state === "unconfirmed" && sent.text === text ? sent.id : fresh();

/** Statuses a proxy gives while the API may still be at work on the request. */
const NOT_THE_APIS: ReadonlySet<number> = new Set([408, 502, 504]);

/** Whether the API itself answered the request, so that what a read then does not show, it has not got. */
export const answered = (error: unknown): boolean =>
  error instanceof ApiError && error.status > 0 && !NOT_THE_APIS.has(error.status);

/** The box with `words` in it again: before whatever was typed since, so that neither is lost. */
export function returned(box: string, words: string): string {
  if (!box.trim() || box.trim() === words) return words;
  return `${words}\n\n${box}`;
}
