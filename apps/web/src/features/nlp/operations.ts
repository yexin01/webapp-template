import type { Schemas } from "@/lib/api/client";

/**
 * What the page knows of the text operations before it asks the API: the bounds, as the API has them (apps/api,
 * app/modules/nlp/domain/model.py; apps/api/tests/unit/test_nlp_page.py fails when the two differ), and how what
 * is typed becomes a request. The API checks everything again, and its word is the last one.
 */

export type Operation = "summarize" | "classify" | "extract" | "translate" | "redact";

export const MAX_SUMMARIZE_CHARACTERS = 200_000;
export const MAX_CLASSIFY_CHARACTERS = 20_000;
export const MAX_EXTRACT_CHARACTERS = 20_000;
export const MAX_TRANSLATE_CHARACTERS = 50_000;
export const MAX_REDACT_CHARACTERS = 200_000;
/** A text shorter than this is its own summary: no model is asked. */
export const OWN_SUMMARY_CHARACTERS = 400;
export const SHORT_SUMMARY_WORDS = 60;
export const MEDIUM_SUMMARY_WORDS = 150;
export const LONG_SUMMARY_WORDS = 400;
export const MIN_LABELS = 2;
export const MAX_LABELS = 50;
export const MAX_LABEL_NAME_LENGTH = 60;
export const MAX_DESCRIPTION_LENGTH = 200;
export const MIN_FIELDS = 1;
export const MAX_FIELDS = 30;
export const MAX_FIELD_NAME_LENGTH = 40;
export const MIN_CHOICES = 2;
export const MAX_CHOICES = 50;
export const MAX_CHOICE_LENGTH = 60;

export type Tab = {
  id: Operation;
  /** On the tab. */
  label: string;
  /** On the button, and while the request is under way. */
  run: string;
  running: string;
  /** What the operation gives, in a sentence or two. */
  about: string;
  /** The most characters of text. */
  most: number;
  /** Whether a language model does the work: redaction asks none. */
  model: boolean;
};

/** What redaction does not do: said wherever the page offers it, and wherever it shows what was taken out. */
export const REDACTION_MISSES = "Redaction does not find names or street addresses.";
export const REDACTION_FINDS =
  "Redaction finds IBANs, email addresses, IP addresses, card numbers and phone numbers by their form, and " +
  "nothing else: it does not find names or street addresses.";

const number = (count: number) => count.toLocaleString("en-US");

const TAB: Record<Operation, Tab> = {
  summarize: {
    id: "summarize",
    label: "Summarize",
    run: "Summarize",
    running: "Summarizing…",
    about:
      `A summary of the text, written by the language model. A long text is read in parts. A text shorter ` +
      `than ${number(OWN_SUMMARY_CHARACTERS)} characters is its own summary.`,
    most: MAX_SUMMARIZE_CHARACTERS,
    model: true,
  },
  classify: {
    id: "classify",
    label: "Classify",
    run: "Classify",
    running: "Classifying…",
    about:
      "The labels the text fits, of those you offer: the language model chooses among them, and only them.",
    most: MAX_CLASSIFY_CHARACTERS,
    model: true,
  },
  extract: {
    id: "extract",
    label: "Extract fields",
    run: "Extract",
    running: "Extracting…",
    about:
      "The value of each field you name, as the language model reads it from the text. A field the text " +
      "does not give has no value.",
    most: MAX_EXTRACT_CHARACTERS,
    model: true,
  },
  translate: {
    id: "translate",
    label: "Translate",
    run: "Translate",
    running: "Translating…",
    about: "The text in another language, written by the language model. A long text is translated in parts.",
    most: MAX_TRANSLATE_CHARACTERS,
    model: true,
  },
  redact: {
    id: "redact",
    label: "Redact",
    run: "Redact",
    running: "Redacting…",
    about: `The text with a mark where an address or a number of a person's stood. No model is asked. ${REDACTION_FINDS}`,
    most: MAX_REDACT_CHARACTERS,
    model: false,
  },
};

/** In the order of the tabs. */
export const OPERATIONS: readonly Operation[] = ["summarize", "classify", "extract", "translate", "redact"];
export const TABS: readonly Tab[] = OPERATIONS.map((operation) => TAB[operation]);
export const tabOf = (operation: Operation): Tab => TAB[operation];

/** As the API counts characters: code points. */
const codePoints = (text: string) => [...text].length;

/**
 * What is wrong with a text before it is sent, or null. Counted without the whitespace around it, as the API
 * counts; the API also leaves out the characters that show nothing, which are counted here.
 */
export function textProblem(text: string, operation: Operation): string | null {
  const trimmed = text.trim();
  if (!trimmed) return "Enter a text.";
  const { most } = TAB[operation];
  return codePoints(trimmed) > most ? `Use at most ${number(most)} characters here.` : null;
}

export type Kind = Schemas["RedactionKind"];

/** What redaction finds, in the order the API counts them. */
export const KINDS: readonly { id: Kind; label: string; one: string; several: string }[] = [
  { id: "iban", label: "IBANs", one: "IBAN", several: "IBANs" },
  { id: "email", label: "Email addresses", one: "email address", several: "email addresses" },
  { id: "ip", label: "IP addresses", one: "IP address", several: "IP addresses" },
  { id: "card", label: "Card numbers", one: "card number", several: "card numbers" },
  { id: "phone", label: "Phone numbers", one: "phone number", several: "phone numbers" },
];

/** "2 email addresses, 1 card number", or null when nothing was replaced. */
export function counted(counts: Schemas["RedactionCounts"]): string | null {
  const found = KINDS.flatMap(({ id, one, several }) => {
    const count = counts[id];
    return count > 0 ? [`${number(count)} ${count === 1 ? one : several}`] : [];
  });
  return found.length > 0 ? found.join(", ") : null;
}

type Read<T> = { ok: true; value: T } | { ok: false; problem: string };

/**
 * The labels as they are typed, one on a line: a name, or a name, a colon and what belongs under it.
 * "Invoice: a bill to pay" is the label Invoice with a description.
 */
export function readLabels(written: string): Read<Schemas["ClassifyLabel"][]> {
  const lines = written
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line !== "");
  if (lines.length < MIN_LABELS || lines.length > MAX_LABELS) {
    return { ok: false, problem: `Write ${MIN_LABELS} to ${MAX_LABELS} labels, one on each line.` };
  }
  const labels: Schemas["ClassifyLabel"][] = [];
  const seen = new Map<string, number>();
  for (const [index, line] of lines.entries()) {
    const position = index + 1;
    const colon = line.indexOf(":");
    const name = (colon === -1 ? line : line.slice(0, colon)).trim();
    const description = colon === -1 ? "" : line.slice(colon + 1).trim();
    if (!name) return { ok: false, problem: `Label ${position} needs a name before the colon.` };
    if (codePoints(name) > MAX_LABEL_NAME_LENGTH) {
      return {
        ok: false,
        problem: `The name of label ${position} is longer than ${MAX_LABEL_NAME_LENGTH} characters.`,
      };
    }
    if (codePoints(description) > MAX_DESCRIPTION_LENGTH) {
      return {
        ok: false,
        problem: `The description of label ${position} is longer than ${MAX_DESCRIPTION_LENGTH} characters.`,
      };
    }
    const first = seen.get(name.toLowerCase());
    if (first !== undefined) {
      return { ok: false, problem: `Labels ${first} and ${position} have the same name.` };
    }
    seen.set(name.toLowerCase(), position);
    labels.push({ name, description });
  }
  return { ok: true, value: labels };
}

export type FieldType = Schemas["FieldType"];

/** The types a field can have, as the page names them. */
export const FIELD_TYPES: readonly { value: FieldType; label: string }[] = [
  { value: "string", label: "Text" },
  { value: "number", label: "Number" },
  { value: "integer", label: "Whole number" },
  { value: "boolean", label: "Yes or no" },
  { value: "date", label: "Date" },
  { value: "choice", label: "One of these values" },
];

/** The types a field can hold several of. */
export const LISTABLE: ReadonlySet<FieldType> = new Set<FieldType>(["string", "number", "integer"]);

/** One field as the page's form holds it. `key` tells the rows apart while they are added and removed. */
export type FieldRow = {
  key: number;
  name: string;
  type: FieldType;
  description: string;
  required: boolean;
  many: boolean;
  /** Of a choice, separated by commas. */
  values: string;
};

export const emptyField = (key: number): FieldRow => ({
  key,
  name: "",
  type: "string",
  description: "",
  required: false,
  many: false,
  values: "",
});

const FIELD_NAME = /^[a-z][a-z0-9_]*$/;

/** The fields as the API takes them, or what is wrong with the first row that is not right. */
export function readFields(rows: readonly FieldRow[]): Read<Schemas["ExtractField"][]> {
  if (rows.length < MIN_FIELDS || rows.length > MAX_FIELDS) {
    return { ok: false, problem: `Ask for ${MIN_FIELDS} to ${MAX_FIELDS} fields.` };
  }
  const fields: Schemas["ExtractField"][] = [];
  const seen = new Map<string, number>();
  for (const [index, row] of rows.entries()) {
    const position = index + 1;
    const name = row.name.trim();
    if (!FIELD_NAME.test(name) || name.length > MAX_FIELD_NAME_LENGTH) {
      return {
        ok: false,
        problem:
          `Field ${position} needs a name of lower-case letters, digits and underscores that starts with a ` +
          `letter, ${MAX_FIELD_NAME_LENGTH} characters at most.`,
      };
    }
    const first = seen.get(name);
    if (first !== undefined) {
      return { ok: false, problem: `Fields ${first} and ${position} have the same name.` };
    }
    seen.set(name, position);
    const description = row.description.trim();
    if (codePoints(description) > MAX_DESCRIPTION_LENGTH) {
      return {
        ok: false,
        problem: `The description of field ${position} is longer than ${MAX_DESCRIPTION_LENGTH} characters.`,
      };
    }
    const field: Schemas["ExtractField"] = {
      name,
      type: row.type,
      description,
      required: row.required,
      // A list is offered only for the types that can be one: a box ticked before the type changed says nothing.
      many: row.many && LISTABLE.has(row.type),
    };
    if (row.type === "choice") {
      const values = row.values
        .split(",")
        .map((value) => value.trim())
        .filter((value) => value !== "");
      if (values.length < MIN_CHOICES || values.length > MAX_CHOICES) {
        return {
          ok: false,
          problem: `Field ${position} is a choice: give it ${MIN_CHOICES} to ${MAX_CHOICES} values, separated by commas.`,
        };
      }
      if (values.some((value) => codePoints(value) > MAX_CHOICE_LENGTH)) {
        return {
          ok: false,
          problem: `A value of field ${position} is longer than ${MAX_CHOICE_LENGTH} characters.`,
        };
      }
      if (new Set(values.map((value) => value.toLowerCase())).size !== values.length) {
        return { ok: false, problem: `Two values of field ${position} are the same.` };
      }
      field.values = values;
    }
    fields.push(field);
  }
  return { ok: true, value: fields };
}

/** What the form holds beside the text: each tab's own, kept while another tab is open. */
export type Options = {
  length: Schemas["SummaryLength"];
  format: Schemas["SummaryFormat"];
  /** Of the summary: a tag, or "" for the language of the text. */
  language: string;
  /** As they are typed, one on a line. */
  labels: string;
  multiple: boolean;
  fields: readonly FieldRow[];
  /** A tag, or "" while none is chosen. */
  target: string;
  /** A tag, or "" for the model to tell. */
  source: string;
  kinds: readonly Kind[];
  /** For the four operations that ask a model: take what redaction finds out of the text first. */
  redact: boolean;
};

export const FIRST_OPTIONS: Options = {
  length: "medium",
  format: "paragraph",
  language: "",
  labels: "",
  multiple: false,
  fields: [emptyField(0)],
  target: "",
  source: "",
  kinds: KINDS.map((kind) => kind.id),
  redact: false,
};

/** One call to the API: Try again sends the same one, whatever has been typed since. */
export type TextRequest =
  | { operation: "summarize"; body: Schemas["SummarizeRequest"] }
  | { operation: "classify"; body: Schemas["ClassifyRequest"] }
  | { operation: "extract"; body: Schemas["ExtractRequest"] }
  | { operation: "translate"; body: Schemas["TranslateRequest"] }
  | { operation: "redact"; body: Schemas["RedactRequest"] };

/** Where a problem found before anything is sent is shown: next to the text, or under the tab's options. */
export type Problem = { ok: false; where: "text" | "options"; problem: string };

/** The request a tab's form makes of the text and the options, or the first thing that is wrong with them. */
export function readRequest(
  operation: Operation,
  written: string,
  options: Options,
): { ok: true; request: TextRequest } | Problem {
  const wrong = textProblem(written, operation);
  if (wrong) return { ok: false, where: "text", problem: wrong };
  const text = written.trim();
  const { redact } = options;
  switch (operation) {
    case "summarize": {
      const { length, format } = options;
      const body = { text, length, format, language: options.language || null, redact };
      return { ok: true, request: { operation, body } };
    }
    case "classify": {
      const labels = readLabels(options.labels);
      if (!labels.ok) return { ok: false, where: "options", problem: labels.problem };
      const body = { text, labels: labels.value, multiple: options.multiple, redact };
      return { ok: true, request: { operation, body } };
    }
    case "extract": {
      const fields = readFields(options.fields);
      if (!fields.ok) return { ok: false, where: "options", problem: fields.problem };
      return { ok: true, request: { operation, body: { text, fields: fields.value, redact } } };
    }
    case "translate": {
      if (!options.target) {
        return { ok: false, where: "options", problem: "Choose the language to translate into." };
      }
      const body = { text, target: options.target, source: options.source || null, redact };
      return { ok: true, request: { operation, body } };
    }
    case "redact": {
      // In the API's order, each once.
      const kinds = KINDS.map((kind) => kind.id).filter((kind) => options.kinds.includes(kind));
      if (kinds.length === 0) {
        return { ok: false, where: "options", problem: "Choose at least one kind to take out." };
      }
      return { ok: true, request: { operation, body: { text, kinds } } };
    }
  }
}

/** What came back, with the operation that gave it. */
export type Outcome =
  | { operation: "summarize"; answer: Schemas["SummaryOut"] }
  | { operation: "classify"; answer: Schemas["ClassificationOut"] }
  | { operation: "extract"; answer: Schemas["ExtractionOut"] }
  | { operation: "translate"; answer: Schemas["TranslationOut"] }
  | { operation: "redact"; answer: Schemas["RedactionOut"] };

const plural = (count: number, one: string, several: string) =>
  `${number(count)} ${count === 1 ? one : several}`;

/** What a screen reader is told of an answer: the state that applies, not only that something arrived. */
export function announcementOf(outcome: Outcome): string {
  switch (outcome.operation) {
    case "summarize":
      return outcome.answer.unchanged
        ? "The text is short enough to be its own summary. No model was asked."
        : "Summary ready.";
    case "classify": {
      const count = outcome.answer.labels.length;
      return count === 0 ? "No label fits." : `${plural(count, "label fits", "labels fit")}.`;
    }
    case "extract": {
      const values = Object.values(outcome.answer.values);
      const found = values.filter((value) => value !== null && !(Array.isArray(value) && value.length === 0));
      return `${number(found.length)} of ${plural(values.length, "field", "fields")} found in the text.`;
    }
    case "translate":
      return outcome.answer.unchanged
        ? "The text is already in that language. No model was asked."
        : "Translation ready.";
    case "redact": {
      const found = counted(outcome.answer.counts);
      return found ? `Replaced by a mark: ${found}.` : "Nothing to take out was found.";
    }
  }
}

/** A value of an extraction as the page shows it: what the text does not give says so. */
export function shownValue(value: Schemas["ExtractionOut"]["values"][string] | undefined): string {
  if (value === null || value === undefined) return "Not in the text";
  if (Array.isArray(value)) return value.length === 0 ? "None in the text" : value.join(", ");
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return String(value);
}

/** "Model: mock-model (mock) · 2 calls · 30 tokens read, 12 written": what an answer cost, and who gave it. */
export function runLine(run: Schemas["TextRun"]): string {
  const calls = plural(run.calls, "call", "calls");
  return `${calls} · ${number(run.input_tokens)} tokens read, ${number(run.output_tokens)} written`;
}
