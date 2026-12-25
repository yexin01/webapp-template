import type { Schemas } from "@/lib/api/client";

import {
  announcementOf,
  counted,
  emptyField,
  FIRST_OPTIONS,
  MAX_CLASSIFY_CHARACTERS,
  MAX_EXTRACT_CHARACTERS,
  MAX_REDACT_CHARACTERS,
  MAX_SUMMARIZE_CHARACTERS,
  MAX_TRANSLATE_CHARACTERS,
  OPERATIONS,
  readFields,
  readLabels,
  readRequest,
  REDACTION_FINDS,
  REDACTION_MISSES,
  runLine,
  shownValue,
  TABS,
  tabOf,
  textProblem,
  type FieldRow,
  type Options,
  type Outcome,
} from "./operations";

const RUN: Schemas["TextRun"] = {
  provider: "scripted",
  model: "scripted-model",
  calls: 1,
  input_tokens: 120,
  output_tokens: 40,
};
const NOTHING: Schemas["RedactionCounts"] = { iban: 0, email: 0, ip: 0, card: 0, phone: 0 };

const field = (changes: Partial<FieldRow>, key = 0): FieldRow => ({ ...emptyField(key), ...changes });
const options = (changes: Partial<Options>): Options => ({ ...FIRST_OPTIONS, ...changes });
const problemOf = (read: { ok: true } | { ok: false; problem: string }) => (read.ok ? null : read.problem);

describe("the tabs", () => {
  it("are the five operations in their order, each with the bound the API has", () => {
    expect(TABS.map((tab) => [tab.id, tab.label, tab.most, tab.model])).toEqual([
      ["summarize", "Summarize", MAX_SUMMARIZE_CHARACTERS, true],
      ["classify", "Classify", MAX_CLASSIFY_CHARACTERS, true],
      ["extract", "Extract fields", MAX_EXTRACT_CHARACTERS, true],
      ["translate", "Translate", MAX_TRANSLATE_CHARACTERS, true],
      ["redact", "Redact", MAX_REDACT_CHARACTERS, false],
    ]);
    expect(OPERATIONS.map((operation) => tabOf(operation))).toEqual(TABS);
  });

  it("say on the Redact tab what redaction does not find", () => {
    expect(tabOf("redact").about).toContain(REDACTION_FINDS);
    expect(REDACTION_FINDS).toContain("does not find names or street addresses");
    expect(REDACTION_MISSES).toContain("does not find names or street addresses");
  });
});

describe("a text, before it is sent", () => {
  it.each(["", "   ", "\n\t \n"])("is asked for when there is none (%j)", (text) => {
    expect(textProblem(text, "summarize")).toBe("Enter a text.");
  });

  it("is counted in characters, not in the units a string is stored in, and without the space around it", () => {
    // Each of these takes two units of a JavaScript string, and is one character to the API.
    const most = "😀".repeat(MAX_CLASSIFY_CHARACTERS);

    expect(most.length).toBe(2 * MAX_CLASSIFY_CHARACTERS);
    expect(textProblem(`  ${most}\n`, "classify")).toBeNull();
    expect(textProblem(`${most}a`, "classify")).toBe("Use at most 20,000 characters here.");
  });

  it("has each tab's own bound", () => {
    const text = "a".repeat(MAX_TRANSLATE_CHARACTERS + 1);

    expect(textProblem(text, "summarize")).toBeNull();
    expect(textProblem(text, "redact")).toBeNull();
    expect(textProblem(text, "translate")).toBe("Use at most 50,000 characters here.");
    expect(textProblem(text, "extract")).toBe("Use at most 20,000 characters here.");
    expect(textProblem("a".repeat(MAX_SUMMARIZE_CHARACTERS + 1), "summarize")).toBe(
      "Use at most 200,000 characters here.",
    );
  });
});

describe("labels, as they are typed", () => {
  it("are one on a line, each a name, or a name and what belongs under it after the first colon", () => {
    const read = readLabels("Invoice: a bill to pay: now or later\n\n  Complaint  \nQuestion:\n");

    expect(read).toEqual({
      ok: true,
      value: [
        { name: "Invoice", description: "a bill to pay: now or later" },
        { name: "Complaint", description: "" },
        { name: "Question", description: "" },
      ],
    });
  });

  it.each([
    ["", "Write 2 to 50 labels, one on each line."],
    ["Only one", "Write 2 to 50 labels, one on each line."],
    [
      Array.from({ length: 51 }, (_, index) => `Label ${index}`).join("\n"),
      "Write 2 to 50 labels, one on each line.",
    ],
    ["Invoice\n: a bill", "Label 2 needs a name before the colon."],
    [`Invoice\n${"a".repeat(61)}`, "The name of label 2 is longer than 60 characters."],
    [`Invoice: ${"a".repeat(201)}\nOther`, "The description of label 1 is longer than 200 characters."],
    ["Invoice\nOther\ninvoice: again", "Labels 1 and 3 have the same name."],
    // Whatever the case of either: the API sorts a text into names, not into spellings.
    ["invoice\nOther\nINVOICE", "Labels 1 and 3 have the same name."],
  ])("say what is wrong with them: %j", (written, problem) => {
    expect(problemOf(readLabels(written))).toBe(problem);
  });

  it("may be as many and as long as the API takes", () => {
    const written = Array.from({ length: 50 }, (_, index) =>
      index === 0 ? `${"n".repeat(60)}: ${"d".repeat(200)}` : `Label ${index}`,
    ).join("\n");

    expect(problemOf(readLabels(written))).toBeNull();
  });
});

describe("fields, as they are entered", () => {
  it("are what the API takes: a list only of what can be one, values only of a choice", () => {
    const read = readFields([
      field({ name: " invoice_number ", description: " The number of the invoice " }, 0),
      field({ name: "total", type: "number", required: true }, 1),
      field({ name: "tags", many: true }, 2),
      // Ticked while the type was another: a date cannot be a list, and has no values.
      field({ name: "due", type: "date", many: true, values: "a, b" }, 3),
      field({ name: "status", type: "choice", values: " paid, open ,, late " }, 4),
    ]);

    expect(read).toEqual({
      ok: true,
      value: [
        {
          name: "invoice_number",
          type: "string",
          description: "The number of the invoice",
          required: false,
          many: false,
        },
        { name: "total", type: "number", description: "", required: true, many: false },
        { name: "tags", type: "string", description: "", required: false, many: true },
        { name: "due", type: "date", description: "", required: false, many: false },
        {
          name: "status",
          type: "choice",
          description: "",
          required: false,
          many: false,
          values: ["paid", "open", "late"],
        },
      ],
    });
  });

  const NAME =
    "needs a name of lower-case letters, digits and underscores that starts with a letter, 40 characters at most.";

  it.each<[Partial<FieldRow>[], string]>([
    [[], "Ask for 1 to 30 fields."],
    [Array.from({ length: 31 }, (_, index) => ({ name: `field_${index}` })), "Ask for 1 to 30 fields."],
    [[{ name: "" }], `Field 1 ${NAME}`],
    [[{ name: "ok" }, { name: "Total" }], `Field 2 ${NAME}`],
    [[{ name: "1st" }], `Field 1 ${NAME}`],
    [[{ name: "with space" }], `Field 1 ${NAME}`],
    [[{ name: "a".repeat(41) }], `Field 1 ${NAME}`],
    [[{ name: "total" }, { name: "other" }, { name: "total" }], "Fields 1 and 3 have the same name."],
    [
      [{ name: "total", description: "d".repeat(201) }],
      "The description of field 1 is longer than 200 characters.",
    ],
    [
      [{ name: "status", type: "choice", values: "paid" }],
      "Field 1 is a choice: give it 2 to 50 values, separated by commas.",
    ],
    [
      [{ name: "status", type: "choice", values: Array.from({ length: 51 }, (_, index) => index).join(",") }],
      "Field 1 is a choice: give it 2 to 50 values, separated by commas.",
    ],
    [
      [{ name: "status", type: "choice", values: `paid, ${"v".repeat(61)}` }],
      "A value of field 1 is longer than 60 characters.",
    ],
    [[{ name: "status", type: "choice", values: "paid, open, Paid" }], "Two values of field 1 are the same."],
  ])("say what is wrong with them: %j", (rows, problem) => {
    expect(problemOf(readFields(rows.map((row, index) => field(row, index))))).toBe(problem);
  });

  it("may be as many and as long as the API takes", () => {
    const rows = Array.from({ length: 30 }, (_, index) =>
      field(
        { name: index === 0 ? `a${"_".repeat(39)}` : `field_${index}`, description: "d".repeat(200) },
        index,
      ),
    );

    expect(problemOf(readFields(rows))).toBeNull();
  });
});

describe("the request a tab's form makes", () => {
  it("is refused for its text before anything else is read", () => {
    expect(readRequest("classify", " ", options({ labels: "" }))).toEqual({
      ok: false,
      where: "text",
      problem: "Enter a text.",
    });
  });

  it("summarizes the text without the space around it, in the language of the text unless one is chosen", () => {
    expect(readRequest("summarize", "  Some text.\n", FIRST_OPTIONS)).toEqual({
      ok: true,
      request: {
        operation: "summarize",
        body: { text: "Some text.", length: "medium", format: "paragraph", language: null, redact: false },
      },
    });
    const chosen = options({ length: "long", format: "bullets", language: "es", redact: true });
    expect(readRequest("summarize", "Some text.", chosen)).toEqual({
      ok: true,
      request: {
        operation: "summarize",
        body: { text: "Some text.", length: "long", format: "bullets", language: "es", redact: true },
      },
    });
  });

  it("classifies with the labels typed, or says under the options what is wrong with them", () => {
    expect(
      readRequest("classify", "Some text.", options({ labels: "Invoice\nOther", multiple: true })),
    ).toEqual({
      ok: true,
      request: {
        operation: "classify",
        body: {
          text: "Some text.",
          labels: [
            { name: "Invoice", description: "" },
            { name: "Other", description: "" },
          ],
          multiple: true,
          redact: false,
        },
      },
    });
    expect(readRequest("classify", "Some text.", options({ labels: "Invoice" }))).toEqual({
      ok: false,
      where: "options",
      problem: "Write 2 to 50 labels, one on each line.",
    });
  });

  it("extracts the fields entered, or says under the options what is wrong with them", () => {
    expect(readRequest("extract", "Some text.", options({ fields: [field({ name: "total" })] }))).toEqual({
      ok: true,
      request: {
        operation: "extract",
        body: {
          text: "Some text.",
          fields: [{ name: "total", type: "string", description: "", required: false, many: false }],
          redact: false,
        },
      },
    });
    expect(readRequest("extract", "Some text.", FIRST_OPTIONS)).toMatchObject({
      ok: false,
      where: "options",
    });
  });

  it("translates into the language chosen, and names the text's language only when one is chosen", () => {
    expect(readRequest("translate", "Some text.", FIRST_OPTIONS)).toEqual({
      ok: false,
      where: "options",
      problem: "Choose the language to translate into.",
    });
    expect(readRequest("translate", "Some text.", options({ target: "es" }))).toEqual({
      ok: true,
      request: {
        operation: "translate",
        body: { text: "Some text.", target: "es", source: null, redact: false },
      },
    });
    expect(
      readRequest("translate", "Some text.", options({ target: "es", source: "en", redact: true })),
    ).toEqual({
      ok: true,
      request: {
        operation: "translate",
        body: { text: "Some text.", target: "es", source: "en", redact: true },
      },
    });
  });

  it("redacts the kinds ticked, in the API's order, and never asks for a redaction before a redaction", () => {
    expect(readRequest("redact", "Some text.", options({ redact: true }))).toEqual({
      ok: true,
      request: {
        operation: "redact",
        body: { text: "Some text.", kinds: ["iban", "email", "ip", "card", "phone"] },
      },
    });
    expect(readRequest("redact", "Some text.", options({ kinds: ["phone", "email"] }))).toEqual({
      ok: true,
      request: { operation: "redact", body: { text: "Some text.", kinds: ["email", "phone"] } },
    });
    expect(readRequest("redact", "Some text.", options({ kinds: [] }))).toEqual({
      ok: false,
      where: "options",
      problem: "Choose at least one kind to take out.",
    });
  });
});

describe("what was taken out", () => {
  it("is counted by kind, in the API's order, leaving out what was not found", () => {
    expect(counted(NOTHING)).toBeNull();
    expect(counted({ ...NOTHING, email: 1 })).toBe("1 email address");
    expect(counted({ iban: 1, email: 2, ip: 1, card: 1, phone: 1_200 })).toBe(
      "1 IBAN, 2 email addresses, 1 IP address, 1 card number, 1,200 phone numbers",
    );
    expect(counted({ iban: 2, email: 0, ip: 3, card: 2, phone: 1 })).toBe(
      "2 IBANs, 3 IP addresses, 2 card numbers, 1 phone number",
    );
  });
});

describe("what a screen reader is told of an answer", () => {
  const summary: Schemas["SummaryOut"] = {
    summary: "Short.",
    unchanged: false,
    parts: 1,
    run: RUN,
    removed: null,
  };
  const translation: Schemas["TranslationOut"] = {
    translation: "Hola.",
    target: "es",
    source: null,
    unchanged: false,
    parts: 1,
    run: RUN,
    removed: null,
  };

  it.each<[Outcome, string]>([
    [{ operation: "summarize", answer: summary }, "Summary ready."],
    [
      { operation: "summarize", answer: { ...summary, unchanged: true } },
      "The text is short enough to be its own summary. No model was asked.",
    ],
    [{ operation: "classify", answer: { labels: [], run: RUN, removed: null } }, "No label fits."],
    [{ operation: "classify", answer: { labels: ["Invoice"], run: RUN, removed: null } }, "1 label fits."],
    [
      { operation: "classify", answer: { labels: ["Invoice", "Other"], run: RUN, removed: null } },
      "2 labels fit.",
    ],
    [
      {
        operation: "extract",
        answer: { values: { total: 12, due: null, tags: [], paid: false }, run: RUN, removed: null },
      },
      "2 of 4 fields found in the text.",
    ],
    [
      { operation: "extract", answer: { values: { total: null }, run: RUN, removed: null } },
      "0 of 1 field found in the text.",
    ],
    [{ operation: "translate", answer: translation }, "Translation ready."],
    [
      { operation: "translate", answer: { ...translation, unchanged: true } },
      "The text is already in that language. No model was asked.",
    ],
    [
      { operation: "redact", answer: { text: "As it was.", counts: NOTHING } },
      "Nothing to take out was found.",
    ],
    [
      { operation: "redact", answer: { text: "[email]", counts: { ...NOTHING, email: 1, card: 2 } } },
      "Replaced by a mark: 1 email address, 2 card numbers.",
    ],
  ])("%j", (outcome, said) => {
    expect(announcementOf(outcome)).toBe(said);
  });
});

describe("a value of an extraction", () => {
  it.each<[Schemas["ExtractionOut"]["values"][string] | undefined, string]>([
    ["A-17", "A-17"],
    ["", ""],
    [120.5, "120.5"],
    [0, "0"],
    [true, "Yes"],
    [false, "No"],
    [null, "Not in the text"],
    [undefined, "Not in the text"],
    [[], "None in the text"],
    [["a", "b"], "a, b"],
    [[1, 2.5], "1, 2.5"],
  ])("%j is shown as %j", (value, shown) => {
    expect(shownValue(value)).toBe(shown);
  });
});

describe("what an answer cost", () => {
  it("is its calls and the tokens read and written", () => {
    expect(runLine(RUN)).toBe("1 call · 120 tokens read, 40 written");
    expect(runLine({ ...RUN, calls: 18, input_tokens: 61_250, output_tokens: 9_004 })).toBe(
      "18 calls · 61,250 tokens read, 9,004 written",
    );
  });
});
