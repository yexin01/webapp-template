import type { Schemas } from "@/lib/api/client";

type Document = Schemas["DocumentOut"];
type Code = Schemas["DocumentCode"];

/** Why a document failed, or what it waits for, in words the reader can act on (RAG-03). */
const CODES: Record<Code, string> = {
  no_text: "No text was found in it. A scanned page holds only a picture: add its text instead.",
  too_large: "It is too long: it would make more than 2,000 passages. Split it and add the parts.",
  duplicate: "Another document already holds the same content. Delete this one.",
  // Failed only once it got nowhere for three days: until then it waits and goes on by itself.
  budget_exceeded:
    "The allowance of model tokens stayed used up for three days. Try again when there is room.",
  not_configured:
    "No embedding model is set up, or its provider refused the server's key. Ask whoever runs this app, then try again.",
  embedding_failed: "The embedding provider kept failing. Try again later.",
  file_unreadable: "No text could be read from its file. Delete it, and add a file that holds text.",
  processing_failed: "Something went wrong while processing it. Try again.",
};

/** A code a newer API may send, which this build has no words for. */
const explain = (code: Code) => CODES[code] ?? "It could not be processed.";

const passages = (count: number) => `${count} ${count === 1 ? "passage" : "passages"}`;

/** One line that says how far a document is. */
export function statusLine({
  status,
  code,
  passage_count: count,
  embedded_count: embedded,
}: Document): string {
  if (status === "ready") return count === null ? "Ready" : `Ready: ${passages(count)}`;
  if (status === "failed") return `Failed: ${code ? explain(code) : "It could not be processed."}`;
  // Still being worked on: what it waits for is said when that is not the reader's to mend. It goes on by itself.
  if (code === "budget_exceeded") {
    // A day's budget, or the provider's quota, which comes back sooner: true for both.
    return "Waiting: the allowance of model tokens is used up. It goes on by itself when there is some again.";
  }
  if (code === "embedding_failed") {
    return "Waiting: the embedding provider does not answer at the moment. It is tried again by itself.";
  }
  if (status === "waiting") return "Waiting for the text of its file to be read";
  return count === null ? "Being processed" : `Being processed: ${embedded} of ${passages(count)} ready`;
}

/**
 * Whether trying again can help. The other codes are about the content itself (no text, too long, a duplicate, a file
 * nothing can be read from), which processing it again would meet again.
 */
const RETRYABLE: ReadonlySet<Code> = new Set<Code>([
  "budget_exceeded",
  "not_configured",
  "embedding_failed",
  "processing_failed",
]);

export const canBeRetried = ({ status, code }: Document): boolean =>
  status === "failed" && (code === null || RETRYABLE.has(code));

/** Still being worked on: the page looks again until it is not. */
export const isUnderWay = ({ status }: Document): boolean => status === "waiting" || status === "processing";

export const SOURCES: Record<Schemas["DocumentSource"], string> = {
  file: "File",
  text: "Text",
  url: "Web page",
};
