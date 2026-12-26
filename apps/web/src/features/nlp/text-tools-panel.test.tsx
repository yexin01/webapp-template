import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { accessibilityFindings } from "@/ui/axe.testing";

import { TextToolsPanel } from "./text-tools-panel";

const api = vi.hoisted(() => ({
  textLanguages: vi.fn(),
  summarizeText: vi.fn(),
  classifyText: vi.fn(),
  extractFromText: vi.fn(),
  translateText: vi.fn(),
  redactFromText: vi.fn(),
}));
const clerk = vi.hoisted(() => ({ organization: null as { id: string; name: string } | null }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/text-tools" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: clerk.organization, membership: null }),
}));

const RUN: Schemas["TextRun"] = {
  provider: "scripted",
  model: "scripted-model",
  calls: 1,
  input_tokens: 120,
  output_tokens: 40,
};
const NO_RUN: Schemas["TextRun"] = {
  provider: null,
  model: null,
  calls: 0,
  input_tokens: 0,
  output_tokens: 0,
};
const NOTHING: Schemas["RedactionCounts"] = { iban: 0, email: 0, ip: 0, card: 0, phone: 0 };
const LANGUAGES: Schemas["LanguageList"] = {
  languages: [
    { tag: "en", name: "English" },
    { tag: "es", name: "Spanish" },
    { tag: "he", name: "Hebrew" },
  ],
};
const SUMMARY: Schemas["SummaryOut"] = {
  summary: "A short summary.\n\nIn two paragraphs.",
  unchanged: false,
  parts: 1,
  run: RUN,
  removed: null,
};
const LABELS: Schemas["ClassificationOut"] = { labels: ["Invoice"], run: RUN, removed: null };
const VALUES: Schemas["ExtractionOut"] = {
  values: { invoice_number: "A-17", total: 120.5, paid: false, due: null, tags: ["first", "second"] },
  run: RUN,
  removed: null,
};
const TRANSLATION: Schemas["TranslationOut"] = {
  translation: "Un texto.",
  target: "es",
  source: null,
  unchanged: false,
  parts: 1,
  run: RUN,
  removed: null,
};
const REDACTED: Schemas["RedactionOut"] = { text: "Write to [email].", counts: { ...NOTHING, email: 1 } };
const UNUSABLE = new ApiError(
  503,
  "DEPENDENCY_UNAVAILABLE",
  "The model's answer could not be used, and neither could its second try.",
  "req_9",
);

beforeEach(() => {
  clerk.organization = null;
  api.textLanguages.mockReset().mockResolvedValue(LANGUAGES);
  api.summarizeText.mockReset().mockResolvedValue(SUMMARY);
  api.classifyText.mockReset().mockResolvedValue(LABELS);
  api.extractFromText.mockReset().mockResolvedValue(VALUES);
  api.translateText.mockReset().mockResolvedValue(TRANSLATION);
  api.redactFromText.mockReset().mockResolvedValue(REDACTED);
});

const box = () => screen.getByLabelText("Text");
const tab = (name: string) => screen.getByRole("tab", { name });
const button = (name: string) => screen.getByRole("button", { name });
const announced = () => screen.getAllByRole("status").find((element) => element.tagName === "P")?.textContent;
/** The line that says a request is under way; absent when none is. */
const loading = () =>
  screen.queryAllByRole("status").find((element) => element.classList.contains("state"))?.textContent;
const fieldGroup = (position: number) => screen.getByRole("group", { name: `Field ${position}` });
/** Where the labels are typed: the answer's card is named Labels too. */
const labelsBox = () => screen.getByRole("textbox", { name: "Labels" });

/** The page with a tab open and a text in the box, once the languages are there. */
async function open(name = "Summarize", text = "Some text.") {
  const actor = userEvent.setup();
  const view = render(<TextToolsPanel />);
  // The languages are read once, for the two tabs that offer them: wait for them on the tab that is open first.
  await screen.findByRole("option", { name: "Spanish" });
  if (name !== "Summarize") await actor.click(tab(name));
  if (text) await actor.type(box(), text);
  return { actor, view };
}

async function writeLabels(actor: UserEvent, labels: string) {
  await actor.click(labelsBox());
  await actor.paste(labels);
}

describe("the tabs", () => {
  it("are one for each operation over one text, the first open, with one stop in the tab order", async () => {
    await open("Summarize", "");

    expect(screen.getByRole("heading", { name: "Text tools", level: 1 })).toBeInTheDocument();
    const tabs = within(screen.getByRole("tablist", { name: "What to do with the text" })).getAllByRole(
      "tab",
    );
    expect(tabs.map((each) => each.textContent)).toEqual([
      "Summarize",
      "Classify",
      "Extract fields",
      "Translate",
      "Redact",
    ]);
    expect(tabs.map((each) => each.getAttribute("aria-selected"))).toEqual([
      "true",
      "false",
      "false",
      "false",
      "false",
    ]);
    expect(tabs.map((each) => each.tabIndex)).toEqual([0, -1, -1, -1, -1]);
    const panel = screen.getByRole("tabpanel", { name: "Summarize" });
    expect(tabs.every((each) => each.getAttribute("aria-controls") === panel.id)).toBe(true);
    expect(within(panel).getByLabelText("Text")).toBeInTheDocument();
  });

  it("open by the arrow keys, Home and End, and the keyboard goes with the tab that opens", async () => {
    const { actor } = await open("Summarize", "");
    tab("Summarize").focus();

    await actor.keyboard("{ArrowRight}");
    expect(tab("Classify")).toHaveFocus();
    expect(tab("Classify")).toHaveAttribute("aria-selected", "true");
    expect(tab("Summarize")).toHaveAttribute("tabindex", "-1");
    expect(screen.getByRole("tabpanel", { name: "Classify" })).toBeInTheDocument();

    await actor.keyboard("{ArrowLeft}{ArrowLeft}");
    expect(tab("Redact")).toHaveFocus();
    expect(tab("Redact")).toHaveAttribute("aria-selected", "true");

    await actor.keyboard("{ArrowRight}");
    expect(tab("Summarize")).toHaveFocus();

    await actor.keyboard("{End}");
    expect(tab("Redact")).toHaveFocus();
    await actor.keyboard("{Home}");
    expect(tab("Summarize")).toHaveFocus();
    expect(tab("Summarize")).toHaveAttribute("aria-selected", "true");

    // Another key is the browser's: nothing opens.
    await actor.keyboard("{ArrowDown}a");
    expect(tab("Summarize")).toHaveAttribute("aria-selected", "true");
  });

  it("keep the text, and what was entered in each, while another is open", async () => {
    const { actor } = await open("Classify", "A text to keep.");
    await writeLabels(actor, "Invoice\nOther");
    await actor.click(screen.getByRole("checkbox", { name: /Every label that fits/ }));

    await actor.click(tab("Translate"));
    await actor.selectOptions(screen.getByLabelText("Translate into"), "Spanish");
    await actor.click(tab("Classify"));

    expect(box()).toHaveValue("A text to keep.");
    expect(labelsBox()).toHaveValue("Invoice\nOther");
    expect(screen.getByRole("checkbox", { name: /Every label that fits/ })).toBeChecked();
    await actor.click(tab("Translate"));
    expect(screen.getByLabelText("Translate into")).toHaveValue("es");
  });

  it.each([
    ["Summarize", "Up to 200,000 characters."],
    ["Classify", "Up to 20,000 characters."],
    ["Extract fields", "Up to 20,000 characters."],
    ["Translate", "Up to 50,000 characters."],
    ["Redact", "Up to 200,000 characters."],
  ])("say how long a text each takes (%s)", async (name, bound) => {
    await open(name, "");

    expect(box()).toHaveAccessibleDescription(bound);
  });
});

describe("a summary", () => {
  it("is asked for with what was chosen, and shown as text with the model that wrote it", async () => {
    const { actor } = await open("Summarize", "  Some text. ");
    await actor.selectOptions(screen.getByLabelText("Length"), "Short, about 60 words");
    await actor.selectOptions(screen.getByLabelText("Format"), "A list of points");
    await actor.selectOptions(screen.getByLabelText("Language of the summary"), "Spanish");

    await actor.click(button("Summarize"));

    expect(await screen.findByRole("heading", { name: "Summary", level: 2 })).toBeInTheDocument();
    expect(api.summarizeText).toHaveBeenCalledExactlyOnceWith(null, {
      text: "Some text.",
      length: "short",
      format: "bullets",
      language: "es",
      redact: false,
    });
    expect(screen.getByRole("region", { name: "The summary" }).textContent).toBe(SUMMARY.summary);
    expect(
      screen.getByText("Model: scripted-model (scripted) · 1 call · 120 tokens read, 40 written"),
    ).toBeInTheDocument();
    expect(screen.queryByText(/mock model/)).toBeNull();
    expect(announced()).toBe("Summary ready.");
  });

  it("is of medium length, in running text and in the language of the text, unless another is chosen", async () => {
    const { actor } = await open();

    await actor.click(button("Summarize"));

    await screen.findByRole("heading", { name: "Summary" });
    expect(api.summarizeText).toHaveBeenCalledExactlyOnceWith(null, {
      text: "Some text.",
      length: "medium",
      format: "paragraph",
      language: null,
      redact: false,
    });
  });

  it("is asked for the organization that is active", async () => {
    clerk.organization = { id: "org_1", name: "Acme" };
    const { actor } = await open();

    await actor.click(button("Summarize"));

    await screen.findByRole("heading", { name: "Summary" });
    expect(api.summarizeText.mock.calls[0]?.[0]).toBe("org_1");
  });

  it("says that a short text is its own summary, and names no model, since none was asked", async () => {
    api.summarizeText.mockResolvedValue({ ...SUMMARY, summary: "Some text.", unchanged: true, run: NO_RUN });
    const { actor } = await open();

    await actor.click(button("Summarize"));

    expect(await screen.findByText(/it is its own summary. No model was asked./)).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "The summary" }).textContent).toBe("Some text.");
    expect(screen.queryByText(/^Model:/)).toBeNull();
    expect(announced()).toBe("The text is short enough to be its own summary. No model was asked.");
  });

  it("says in how many parts a long text was read, and how many calls that took", async () => {
    api.summarizeText.mockResolvedValue({
      ...SUMMARY,
      parts: 3,
      run: { ...RUN, calls: 4, input_tokens: 9_100, output_tokens: 1_250 },
    });
    const { actor } = await open();

    await actor.click(button("Summarize"));

    expect(
      await screen.findByText(
        "Model: scripted-model (scripted) · 4 calls · 9,100 tokens read, 1,250 written · read in 3 parts",
      ),
    ).toBeInTheDocument();
  });

  it("says that the mock model's answer is the mock's", async () => {
    api.summarizeText.mockResolvedValue({
      ...SUMMARY,
      run: { ...RUN, provider: "mock", model: "mock-model" },
    });
    const { actor } = await open();

    await actor.click(button("Summarize"));

    expect(await screen.findByText(/^Model: mock-model \(mock\)/)).toBeInTheDocument();
    expect(screen.getByText(/This is the mock model's answer: LLM_MODE is mock/)).toBeInTheDocument();
  });

  it("shows markup a model writes as the characters it is (TXT-03)", async () => {
    const markup =
      '<img src="https://evil.example/a" onerror="alert(1)"> [x](javascript:alert(1)) <b>bold</b>';
    api.summarizeText.mockResolvedValue({ ...SUMMARY, summary: markup });
    const { actor, view } = await open();

    await actor.click(button("Summarize"));

    expect((await screen.findByRole("region", { name: "The summary" })).textContent).toBe(markup);
    expect(view.container.querySelectorAll("img, script, iframe, a, b")).toHaveLength(0);
  });

  it("is copied by its button, which says so", async () => {
    const { actor } = await open();
    await actor.click(button("Summarize"));

    await actor.click(await screen.findByRole("button", { name: "Copy summary" }));

    await waitFor(() => expect(screen.getByText("Copied.")).toHaveAttribute("role", "status"));
    expect(await navigator.clipboard.readText()).toBe(SUMMARY.summary);
  });

  it("says when the browser does not let it copy", async () => {
    const { actor } = await open();
    await actor.click(button("Summarize"));
    const copy = await screen.findByRole("button", { name: "Copy summary" });
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));

    await actor.click(copy);

    expect(await screen.findByText(/Copying did not work/)).toBeInTheDocument();
  });
});

describe("the labels a text fits", () => {
  it("are chosen among those typed, one on a line, each with what belongs under it", async () => {
    const { actor } = await open("Classify");
    await writeLabels(actor, "Invoice: a bill to pay\n\n  Complaint \nQuestion");

    await actor.click(button("Classify"));

    expect(await screen.findByRole("heading", { name: "Labels", level: 2 })).toBeInTheDocument();
    expect(api.classifyText).toHaveBeenCalledExactlyOnceWith(null, {
      text: "Some text.",
      labels: [
        { name: "Invoice", description: "a bill to pay" },
        { name: "Complaint", description: "" },
        { name: "Question", description: "" },
      ],
      multiple: false,
      redact: false,
    });
    const card = screen.getByRole("region", { name: "Labels" });
    expect(
      within(card)
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual(["Invoice"]);
    expect(within(card).getByText(/^Model: scripted-model \(scripted\)/)).toBeInTheDocument();
    expect(announced()).toBe("1 label fits.");
  });

  it("are every one that fits when that is asked for, and the page says when none does", async () => {
    api.classifyText.mockResolvedValue({ ...LABELS, labels: [] });
    const { actor } = await open("Classify");
    await writeLabels(actor, "Invoice\nComplaint");
    await actor.click(screen.getByRole("checkbox", { name: /Every label that fits/ }));

    await actor.click(button("Classify"));

    expect(await screen.findByText("No label fits the text.")).toBeInTheDocument();
    expect(api.classifyText.mock.calls[0]?.[1]).toMatchObject({ multiple: true });
    expect(screen.queryByRole("button", { name: "Copy labels" })).toBeNull();
    expect(announced()).toBe("No label fits.");
  });

  it("are copied one on a line", async () => {
    api.classifyText.mockResolvedValue({ ...LABELS, labels: ["Invoice", "Question"] });
    const { actor } = await open("Classify");
    await writeLabels(actor, "Invoice\nComplaint\nQuestion");
    await actor.click(button("Classify"));

    await actor.click(await screen.findByRole("button", { name: "Copy labels" }));

    await screen.findByText("Copied.");
    expect(await navigator.clipboard.readText()).toBe("Invoice\nQuestion");
  });

  it("are asked for before anything is sent when there are fewer than two, next to where they go", async () => {
    const { actor } = await open("Classify");
    await writeLabels(actor, "Only one");

    await actor.click(button("Classify"));

    expect(screen.getByRole("alert")).toHaveTextContent("Write 2 to 50 labels, one on each line.");
    expect(labelsBox()).toHaveAttribute("aria-invalid", "true");
    expect(labelsBox()).toHaveAccessibleDescription(/Write 2 to 50 labels, one on each line\.$/);
    expect(api.classifyText).not.toHaveBeenCalled();
  });
});

describe("the fields of a text", () => {
  async function enter(actor: UserEvent, position: number, name: string) {
    await actor.type(within(fieldGroup(position)).getByLabelText("Name"), name);
  }

  it("are asked for as they are entered, and each value is shown, also one the text does not give", async () => {
    const { actor } = await open("Extract fields");
    await enter(actor, 1, "invoice_number");
    await actor.type(within(fieldGroup(1)).getByLabelText("What to look for (optional)"), "The number on it");
    await actor.click(button("Add a field"));
    await enter(actor, 2, "total");
    await actor.selectOptions(within(fieldGroup(2)).getByLabelText("Type"), "Number");
    await actor.click(within(fieldGroup(2)).getByRole("checkbox", { name: "The text must give it" }));
    await actor.click(button("Add a field"));
    await enter(actor, 3, "status");
    await actor.selectOptions(within(fieldGroup(3)).getByLabelText("Type"), "One of these values");
    await actor.type(within(fieldGroup(3)).getByLabelText("Values, separated by commas"), "paid, open");
    await actor.click(button("Add a field"));
    await enter(actor, 4, "tags");
    await actor.click(within(fieldGroup(4)).getByRole("checkbox", { name: /as a list/ }));

    await actor.click(button("Extract"));

    expect(await screen.findByRole("heading", { name: "Fields", level: 2 })).toBeInTheDocument();
    expect(api.extractFromText).toHaveBeenCalledExactlyOnceWith(null, {
      text: "Some text.",
      fields: [
        {
          name: "invoice_number",
          type: "string",
          description: "The number on it",
          required: false,
          many: false,
        },
        { name: "total", type: "number", description: "", required: true, many: false },
        {
          name: "status",
          type: "choice",
          description: "",
          required: false,
          many: false,
          values: ["paid", "open"],
        },
        { name: "tags", type: "string", description: "", required: false, many: true },
      ],
      redact: false,
    });
    const rows = within(screen.getByRole("table", { name: "The value of each field" })).getAllByRole("row");
    expect(rows.map((row) => [...row.children].map((cell) => cell.textContent))).toEqual([
      ["Field", "Value"],
      ["invoice_number", "A-17"],
      ["total", "120.5"],
      ["paid", "No"],
      ["due", "Not in the text"],
      ["tags", "first, second"],
    ]);
    expect(announced()).toBe("4 of 5 fields found in the text.");
  });

  it("are copied as the JSON the API gave", async () => {
    const { actor } = await open("Extract fields");
    await enter(actor, 1, "total");
    await actor.click(button("Extract"));

    await actor.click(await screen.findByRole("button", { name: "Copy as JSON" }));

    await screen.findByText("Copied.");
    expect(JSON.parse(await navigator.clipboard.readText())).toEqual(VALUES.values);
  });

  it("offer a list only for a type that can be one, and values only for a choice", async () => {
    const { actor } = await open("Extract fields");
    const first = () => within(fieldGroup(1));

    expect(first().getByRole("checkbox", { name: /as a list/ })).toBeInTheDocument();
    expect(first().queryByLabelText("Values, separated by commas")).toBeNull();

    await actor.selectOptions(first().getByLabelText("Type"), "Date");
    expect(first().queryByRole("checkbox", { name: /as a list/ })).toBeNull();

    await actor.selectOptions(first().getByLabelText("Type"), "One of these values");
    expect(first().getByLabelText("Values, separated by commas")).toBeInTheDocument();
    expect(first().queryByRole("checkbox", { name: /as a list/ })).toBeNull();
  });

  it("take the keyboard to the field that was added, and to the button that adds one when one is removed", async () => {
    const { actor } = await open("Extract fields");
    // One field is always asked for: the only one cannot be removed.
    expect(screen.queryByRole("button", { name: /^Remove field/ })).toBeNull();

    await actor.click(button("Add a field"));
    expect(within(fieldGroup(2)).getByLabelText("Name")).toHaveFocus();
    await actor.keyboard("second");

    await actor.click(button("Remove field 1"));

    expect(button("Add a field")).toHaveFocus();
    // What was the second field is the first now, with what was entered in it.
    expect(within(fieldGroup(1)).getByLabelText("Name")).toHaveValue("second");
    expect(screen.queryByRole("group", { name: "Field 2" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Remove field/ })).toBeNull();
  });

  it("stop being added at the most the API takes", async () => {
    await open("Extract fields");
    // Found once and clicked as an event: thirty rows are slow to search by role, and slower to click as a person
    // does, and the time a test has is a busy machine's too.
    const add = button("Add a field");

    for (let added = 1; added < 30; added += 1) fireEvent.click(add);

    expect(screen.getAllByRole("group", { name: /^Field \d+$/ })).toHaveLength(30);
    expect(add).toBeDisabled();
  });

  it("say what is wrong with a name before anything is sent, under the fields", async () => {
    const { actor } = await open("Extract fields");
    await enter(actor, 1, "Invoice Number");

    await actor.click(button("Extract"));

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Field 1 needs a name of lower-case letters, digits and underscores that starts with a letter",
    );
    expect(screen.getByRole("group", { name: "Fields to extract" })).toHaveAccessibleDescription(
      /^Field 1 needs a name/,
    );
    expect(api.extractFromText).not.toHaveBeenCalled();
  });

  it("are asked for with Enter in a name, and the keyboard goes to what came back", async () => {
    const { actor } = await open("Extract fields");

    await enter(actor, 1, "total{Enter}");

    expect(await screen.findByRole("heading", { name: "Fields" })).toHaveFocus();
    expect(api.extractFromText).toHaveBeenCalledTimes(1);
  });

  it("leave the keyboard in the name where somebody typed on after Enter, when the values come back", async () => {
    let answer: (values: Schemas["ExtractionOut"]) => void = () => undefined;
    api.extractFromText.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const { actor } = await open("Extract fields");
    await enter(actor, 1, "total{Enter}");
    const name = within(fieldGroup(1)).getByLabelText("Name");

    // The name still has the keyboard, so nothing but what was typed since says that somebody is at work there.
    await actor.keyboard("_due");
    await act(async () => answer(VALUES));

    expect(screen.getByRole("heading", { name: "Fields" })).toBeInTheDocument();
    expect(name).toHaveFocus();
    expect(name).toHaveValue("total_due");
  });
});

describe("a translation", () => {
  it("is asked for into the language chosen, naming the text's own when it is chosen", async () => {
    api.translateText.mockResolvedValue({ ...TRANSLATION, source: "en" });
    const { actor } = await open("Translate");
    await actor.selectOptions(screen.getByLabelText("Translate into"), "Spanish");
    await actor.selectOptions(screen.getByLabelText("Language of the text"), "English");

    await actor.click(button("Translate"));

    expect(await screen.findByRole("heading", { name: "Translation", level: 2 })).toBeInTheDocument();
    expect(api.translateText).toHaveBeenCalledExactlyOnceWith(null, {
      text: "Some text.",
      target: "es",
      source: "en",
      redact: false,
    });
    expect(screen.getByText("From English into Spanish.")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "The translation" }).textContent).toBe("Un texto.");
    expect(screen.getByText(/^Model: scripted-model \(scripted\)/)).toBeInTheDocument();
    expect(announced()).toBe("Translation ready.");
  });

  it("leaves the text's language to the model unless one is chosen", async () => {
    const { actor } = await open("Translate");
    await actor.selectOptions(screen.getByLabelText("Translate into"), "Spanish");

    await actor.click(button("Translate"));

    expect(await screen.findByText("Into Spanish.")).toBeInTheDocument();
    expect(api.translateText).toHaveBeenCalledExactlyOnceWith(null, {
      text: "Some text.",
      target: "es",
      source: null,
      redact: false,
    });
  });

  it("is not asked for before a language is chosen, and the choice says so", async () => {
    const { actor } = await open("Translate");

    await actor.click(button("Translate"));

    expect(screen.getByRole("alert")).toHaveTextContent("Choose the language to translate into.");
    expect(screen.getByLabelText("Translate into")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Translate into")).toHaveAccessibleDescription(
      "Choose the language to translate into.",
    );
    expect(screen.getByLabelText("Language of the text")).not.toHaveAttribute("aria-invalid");
    expect(api.translateText).not.toHaveBeenCalled();
  });

  it("says that the text is as it was when its language was named as the one to translate into", async () => {
    api.translateText.mockResolvedValue({
      ...TRANSLATION,
      translation: "Some text.",
      target: "en",
      source: "en",
      unchanged: true,
      run: NO_RUN,
    });
    const { actor } = await open("Translate");
    await actor.selectOptions(screen.getByLabelText("Translate into"), "English");
    await actor.selectOptions(screen.getByLabelText("Language of the text"), "English");

    await actor.click(button("Translate"));

    expect(
      await screen.findByText(
        "The text was named as English already, so it is as it was. No model was asked.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/^Model:/)).toBeNull();
    expect(announced()).toBe("The text is already in that language. No model was asked.");
  });

  it("offers to read the languages again when they could not be read, on the tabs that offer them", async () => {
    api.textLanguages.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Sign-in could not be checked just now.", "req_4"),
    );
    const actor = userEvent.setup();
    render(<TextToolsPanel />);
    const retry = await screen.findByRole("button", { name: "Try again" });
    expect(screen.queryByRole("option", { name: "Spanish" })).toBeNull();
    // It stands in the middle of the form: without a line of its own, nothing says what failed.
    expect(screen.getByText("The list of languages could not be loaded.")).toBeInTheDocument();

    // A tab that offers no language says nothing of them.
    await actor.click(tab("Redact"));
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    await actor.click(tab("Translate"));
    expect(retry).not.toBeInTheDocument();

    await actor.click(screen.getByRole("button", { name: "Try again" }));

    // Both choices of the tab offer the languages now.
    expect(await screen.findAllByRole("option", { name: "Spanish" })).toHaveLength(2);
    expect(api.textLanguages).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    // Try again went away with its error: the keyboard waits on the open tab (FE-09).
    expect(tab("Translate")).toHaveFocus();
  });
});

describe("redaction", () => {
  it("takes out every kind unless some are left out, and shows the text with what was replaced", async () => {
    const { actor } = await open("Redact", "Write to someone at an address.");

    await actor.click(button("Redact"));

    expect(await screen.findByRole("heading", { name: "Redacted text", level: 2 })).toBeInTheDocument();
    expect(api.redactFromText).toHaveBeenCalledExactlyOnceWith(null, {
      text: "Write to someone at an address.",
      kinds: ["iban", "email", "ip", "card", "phone"],
    });
    expect(screen.getByRole("region", { name: "The redacted text" }).textContent).toBe("Write to [email].");
    expect(
      screen.getByText(
        "Replaced by a mark: 1 email address. Redaction does not find names or street addresses. No model was asked.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/^Model:/)).toBeNull();
    expect(announced()).toBe("Replaced by a mark: 1 email address.");
  });

  it("takes out only the kinds that are ticked, named in the API's order", async () => {
    const { actor } = await open("Redact");
    await actor.click(screen.getByRole("checkbox", { name: "IBANs" }));
    await actor.click(screen.getByRole("checkbox", { name: "Phone numbers" }));
    await actor.click(screen.getByRole("checkbox", { name: "Card numbers" }));
    await actor.click(screen.getByRole("checkbox", { name: "Card numbers" }));

    await actor.click(button("Redact"));

    await screen.findByRole("heading", { name: "Redacted text" });
    expect(api.redactFromText).toHaveBeenCalledExactlyOnceWith(null, {
      text: "Some text.",
      kinds: ["email", "ip", "card"],
    });
  });

  it("says when nothing was found, and still that names and street addresses are not looked for", async () => {
    api.redactFromText.mockResolvedValue({ text: "Some text.", counts: NOTHING });
    const { actor } = await open("Redact");

    await actor.click(button("Redact"));

    expect(
      await screen.findByText(
        "Nothing to take out was found. Redaction does not find names or street addresses. No model was asked.",
      ),
    ).toBeInTheDocument();
    expect(announced()).toBe("Nothing to take out was found.");
  });

  it("is not asked for with no kind ticked", async () => {
    const { actor } = await open("Redact");
    for (const kind of ["IBANs", "Email addresses", "IP addresses", "Card numbers", "Phone numbers"]) {
      await actor.click(screen.getByRole("checkbox", { name: kind }));
    }

    await actor.click(button("Redact"));

    expect(screen.getByRole("alert")).toHaveTextContent("Choose at least one kind to take out.");
    expect(screen.getByRole("group", { name: "What to take out" })).toHaveAccessibleDescription(
      "Choose at least one kind to take out.",
    );
    expect(api.redactFromText).not.toHaveBeenCalled();
  });

  it("says on its tab what it finds, and that it finds no names or street addresses", async () => {
    await open("Redact", "");

    expect(screen.getByRole("tabpanel", { name: "Redact" })).toHaveTextContent(
      "Redaction finds IBANs, email addresses, IP addresses, card numbers and phone numbers by their form, and " +
        "nothing else: it does not find names or street addresses.",
    );
    // It asks no model, so there is no redaction before one to offer.
    expect(screen.queryByRole("checkbox", { name: "Redact the text before the model sees it" })).toBeNull();
  });
});

describe("redaction before the model sees the text", () => {
  it.each([
    ["Summarize", "Summarize", "summarizeText", "Summary"],
    ["Classify", "Classify", "classifyText", "Labels"],
    ["Extract fields", "Extract", "extractFromText", "Fields"],
    ["Translate", "Translate", "translateText", "Translation"],
  ] as const)(
    "is asked for with the request, and what was taken out is said (%s)",
    async (name, run, method, title) => {
      const removed = { ...NOTHING, email: 2, phone: 1 };
      const answers = {
        summarizeText: SUMMARY,
        classifyText: LABELS,
        extractFromText: VALUES,
        translateText: TRANSLATION,
      };
      api[method].mockResolvedValue({ ...answers[method], removed });
      const { actor } = await open(name);
      if (name === "Classify") await writeLabels(actor, "Invoice\nOther");
      if (name === "Extract fields") await actor.type(within(fieldGroup(1)).getByLabelText("Name"), "total");
      if (name === "Translate") await actor.selectOptions(screen.getByLabelText("Translate into"), "Spanish");
      const first = screen.getByRole("checkbox", { name: "Redact the text before the model sees it" });
      expect(first).not.toBeChecked();
      expect(first).toHaveAccessibleDescription(/does not find names or street addresses/);

      await actor.click(first);
      await actor.click(button(run));

      await screen.findByRole("heading", { name: title });
      expect(api[method].mock.calls[0]?.[1]).toMatchObject({ redact: true });
      expect(
        screen.getByText(
          "Taken out of the text first: 2 email addresses, 1 phone number. Redaction does not find names or street addresses.",
        ),
      ).toBeInTheDocument();
    },
  );

  it("says when nothing was found to take out, and nothing of it when it was not asked for", async () => {
    api.summarizeText.mockResolvedValueOnce({ ...SUMMARY, removed: NOTHING });
    const { actor } = await open();
    await actor.click(screen.getByRole("checkbox", { name: "Redact the text before the model sees it" }));
    await actor.click(button("Summarize"));
    expect(
      await screen.findByText(
        "Nothing was found to take out of the text first. Redaction does not find names or street addresses.",
      ),
    ).toBeInTheDocument();

    await actor.click(screen.getByRole("checkbox", { name: "Redact the text before the model sees it" }));
    await actor.click(button("Summarize"));

    await waitFor(() => expect(api.summarizeText).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText(/take out of the text first/)).toBeNull());
    expect(api.summarizeText.mock.calls[1]?.[1]).toMatchObject({ redact: false });
  });
});

describe("what goes wrong", () => {
  it.each([
    ["Summarize", "Summarize", "summarizeText"],
    ["Classify", "Classify", "classifyText"],
    ["Extract fields", "Extract", "extractFromText"],
    ["Translate", "Translate", "translateText"],
    ["Redact", "Redact", "redactFromText"],
  ] as const)("asks for nothing without a text (%s)", async (name, run, method) => {
    const { actor } = await open(name, "  \n ");

    await actor.click(button(run));

    expect(screen.getByRole("alert")).toHaveTextContent("Enter a text.");
    expect(box()).toHaveAttribute("aria-invalid", "true");
    expect(box()).toHaveAccessibleDescription(/Enter a text\.$/);
    expect(api[method]).not.toHaveBeenCalled();
  });

  // A box that cut a paste would send another text than the one the reader meant, and say nothing.
  it("refuses a text longer than the tab takes, with all of it left in the box", async () => {
    const { actor } = await open("Classify", "");
    const long = "a".repeat(20_001);
    fireEvent.change(box(), { target: { value: long } });
    await writeLabels(actor, "Invoice\nOther");

    await actor.click(button("Classify"));

    expect(box()).toHaveValue(long);
    expect(box()).toHaveAccessibleDescription(/Use at most 20,000 characters here\.$/);
    expect(api.classifyText).not.toHaveBeenCalled();
    // The same text is short enough for another tab.
    await actor.click(tab("Redact"));
    await actor.click(button("Redact"));
    await screen.findByRole("heading", { name: "Redacted text" });
    expect(api.redactFromText.mock.calls[0]?.[1]).toMatchObject({ text: long });
  });

  it("puts what the API says about the text next to it, and what it says of anything else under the options", async () => {
    api.classifyText.mockRejectedValue(
      new ApiError(422, "VALIDATION_FAILED", "The request is not valid.", "req_1", {
        fieldErrors: [
          {
            location: "body",
            field: "text",
            message: "Value error, The text is empty.",
            type: "value_error",
          },
          {
            location: "body",
            field: "labels.1.name",
            message: "Value error, Label 2 needs a name of 1 to 60 characters.",
            type: "value_error",
          },
        ],
      }),
    );
    const { actor } = await open("Classify");
    await writeLabels(actor, "Invoice\nOther");

    await actor.click(button("Classify"));

    await waitFor(() => expect(box()).toHaveAccessibleDescription(/Value error, The text is empty\.$/));
    expect(box()).toHaveAttribute("aria-invalid", "true");
    expect(box()).toHaveValue("Some text.");
    expect(screen.getAllByRole("alert").map((alert) => alert.textContent)).toEqual([
      "Value error, The text is empty.",
      "Value error, Label 2 needs a name of 1 to 60 characters.",
    ]);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("puts a model's refusal to work on the text next to the text, which stays", async () => {
    const refusal = "The model declined to work on this text. Sending it again would be declined again.";
    api.summarizeText.mockRejectedValue(new ApiError(400, "INVALID_REQUEST", refusal, "req_2"));
    const { actor } = await open();

    await actor.click(button("Summarize"));

    expect(await screen.findByRole("alert")).toHaveTextContent(refusal);
    expect(box()).toHaveAccessibleDescription(`Up to 200,000 characters. ${refusal}`);
    expect(box()).toHaveValue("Some text.");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(announced()).toBe("");
  });

  it("offers to try again when the model's answer could not be used, and sends the same request again", async () => {
    api.summarizeText.mockRejectedValueOnce(UNUSABLE);
    const { actor } = await open();
    await actor.click(button("Summarize"));
    const retry = await screen.findByRole("button", { name: "Try again" });
    expect(screen.getByText("Reference: req_9")).toBeInTheDocument();
    // What is typed and chosen after the failure belongs to the next request, not to this one.
    await actor.type(box(), " And more.");
    await actor.selectOptions(screen.getByLabelText("Length"), "Long, about 400 words");

    await actor.click(retry);

    // Try again went away with its error: the keyboard is at what came back (FE-09).
    expect(await screen.findByRole("heading", { name: "Summary" })).toHaveFocus();
    const sent = { text: "Some text.", length: "medium", format: "paragraph", language: null, redact: false };
    expect(api.summarizeText.mock.calls).toEqual([
      [null, sent],
      [null, sent],
    ]);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(box()).toHaveValue("Some text. And more.");
  });

  it("tries the request that failed again, not the one of the tab that is open by then", async () => {
    api.translateText.mockRejectedValueOnce(UNUSABLE);
    const { actor } = await open("Translate");
    await actor.selectOptions(screen.getByLabelText("Translate into"), "Spanish");
    await actor.click(button("Translate"));
    const retry = await screen.findByRole("button", { name: "Try again" });
    await actor.click(tab("Redact"));

    await actor.click(retry);

    expect(await screen.findByRole("heading", { name: "Translation" })).toBeInTheDocument();
    expect(api.translateText).toHaveBeenCalledTimes(2);
    expect(api.redactFromText).not.toHaveBeenCalled();
  });

  it.each([
    ["Summarize", "Summarize", "summarizeText"],
    ["Translate", "Translate", "translateText"],
  ] as const)(
    "says that no model is set up, in the API's words, with nothing to try again (%s)",
    async (name, run, method) => {
      const sentence =
        "No language model is configured in this environment, and this operation needs one. Set LLM_MODE, and with " +
        "sandbox or live LLM_PROVIDER and LLM_API_KEY. Redaction works without a model.";
      api[method].mockRejectedValue(new ApiError(503, "NOT_CONFIGURED", sentence, "req_3"));
      const { actor } = await open(name);
      if (name === "Translate") await actor.selectOptions(screen.getByLabelText("Translate into"), "Spanish");

      await actor.click(button(run));

      expect(await screen.findByRole("alert")).toHaveTextContent(sentence);
      expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
      expect(screen.queryByText(/Temporarily unavailable/)).toBeNull();
      expect(announced()).toBe("");
    },
  );

  it("says that a text is too long for the model, with nothing to try again", async () => {
    api.summarizeText.mockRejectedValue(
      new ApiError(400, "CONTEXT_TOO_LONG", "The text is longer than the model reads at once.", "req_5"),
    );
    const { actor } = await open();

    await actor.click(button("Summarize"));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Too longThe text is longer than the model reads at once.",
    );
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("says how long to wait when the minute's operations are used up", async () => {
    api.redactFromText.mockRejectedValue(
      new ApiError(429, "RATE_LIMITED", "Too many requests.", "req_6", { retryAfterSeconds: 30 }),
    );
    const { actor } = await open("Redact");

    await actor.click(button("Redact"));

    expect(await screen.findByRole("alert")).toHaveTextContent("Try again in about 30 seconds.");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("runs one request at a time, and keeps the last answer until the next is answered", async () => {
    const { actor } = await open();
    await actor.click(button("Summarize"));
    await screen.findByRole("heading", { name: "Summary" });
    let answer: (summary: Schemas["SummaryOut"]) => void = () => undefined;
    api.summarizeText.mockReturnValue(new Promise((resolve) => (answer = resolve)));

    await actor.click(button("Summarize"));

    expect(button("Summarizing…")).toBeDisabled();
    expect(loading()).toBe("Summarizing…");
    expect(announced()).toBe("");
    expect(screen.getByRole("region", { name: "The summary" }).textContent).toBe(SUMMARY.summary);
    // Another tab's button waits too, under its own name: what is under way is the summary.
    await actor.click(tab("Redact"));
    expect(button("Redact")).toBeDisabled();
    expect(loading()).toBe("Summarizing…");

    await act(async () => answer({ ...SUMMARY, summary: "The next summary." }));

    expect(screen.getByRole("region", { name: "The summary" }).textContent).toBe("The next summary.");
    expect(loading()).toBeUndefined();
    expect(button("Redact")).toBeEnabled();
    expect(api.summarizeText).toHaveBeenCalledTimes(2);
    expect(api.redactFromText).not.toHaveBeenCalled();
    expect(announced()).toBe("Summary ready.");
  });

  it("keeps the last answer when the next request fails, and the keyboard on the button", async () => {
    const { actor } = await open();
    await actor.click(button("Summarize"));
    await screen.findByRole("heading", { name: "Summary" });
    api.summarizeText.mockRejectedValue(UNUSABLE);

    await actor.click(button("Summarize"));

    await screen.findByRole("button", { name: "Try again" });
    expect(screen.getByRole("region", { name: "The summary" }).textContent).toBe(SUMMARY.summary);
    expect(button("Summarize")).toHaveFocus();
    expect(announced()).toBe("");
  });

  it("starts each answer afresh: nothing of the one before is said about it", async () => {
    const { actor } = await open();
    await actor.click(button("Summarize"));
    await actor.click(await screen.findByRole("button", { name: "Copy summary" }));
    await screen.findByText("Copied.");

    await actor.click(button("Summarize"));

    await waitFor(() => expect(screen.queryByText("Copied.")).toBeNull());
    expect(api.summarizeText).toHaveBeenCalledTimes(2);
  });

  it("says nothing more of what was wrong once another tab is open", async () => {
    const { actor } = await open("Classify");
    await actor.click(button("Classify"));
    expect(screen.getByRole("alert")).toHaveTextContent("Write 2 to 50 labels");

    await actor.click(tab("Summarize"));

    expect(screen.queryByRole("alert")).toBeNull();
    expect(box()).not.toHaveAttribute("aria-invalid");
    await actor.click(tab("Classify"));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("takes the keyboard to the answer when it was asked for with the button", async () => {
    const { actor } = await open();

    await actor.click(button("Summarize"));

    expect(await screen.findByRole("heading", { name: "Summary" })).toHaveFocus();
  });

  it("leaves the keyboard where somebody went on working while the answer was written", async () => {
    let answer: (summary: Schemas["SummaryOut"]) => void = () => undefined;
    api.summarizeText.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const { actor } = await open();
    await actor.click(button("Summarize"));

    await actor.type(box(), " More.");
    await act(async () => answer(SUMMARY));

    expect(screen.getByRole("heading", { name: "Summary" })).toBeInTheDocument();
    expect(box()).toHaveFocus();
    expect(box()).toHaveValue("Some text. More.");
  });
});

describe("the day's tokens", () => {
  function Usage({ refresh }: { refresh: number }) {
    return <p data-testid="usage">Read {refresh} times again</p>;
  }

  it("stand last, and are read again after each request to a model, answered or not, and not after a redaction", async () => {
    const actor = userEvent.setup();
    const view = render(<TextToolsPanel Usage={Usage} />);
    await screen.findByRole("option", { name: "Spanish" });
    const usage = () => screen.getByTestId("usage");
    expect(usage()).toHaveTextContent("Read 0 times again");
    await actor.type(box(), "Some text.");

    await actor.click(button("Summarize"));
    await screen.findByRole("heading", { name: "Summary" });
    expect(usage()).toHaveTextContent("Read 1 times again");

    api.summarizeText.mockRejectedValueOnce(UNUSABLE);
    await actor.click(button("Summarize"));
    await screen.findByRole("button", { name: "Try again" });
    expect(usage()).toHaveTextContent("Read 2 times again");

    await actor.click(tab("Redact"));
    await actor.click(button("Redact"));
    await screen.findByRole("heading", { name: "Redacted text" });
    expect(usage()).toHaveTextContent("Read 2 times again");
    // Last on the page, so that nothing moves when the figure arrives.
    expect(view.container.querySelector(".stack .stack")?.lastElementChild).toBe(usage());
  });

  it("are not shown where the page gives nothing to show them with", async () => {
    await open();

    expect(screen.queryByTestId("usage")).toBeNull();
  });
});

describe("accessibility", () => {
  it.each([
    ["Summarize", "Summarize"],
    ["Classify", "Classify"],
    ["Extract fields", "Extract"],
    ["Translate", "Translate"],
    ["Redact", "Redact"],
  ])(
    "has no violation on the %s tab, with what is wrong said and with an answer shown",
    async (name, run) => {
      const { actor, view } = await open(name, "");
      await actor.click(button(run));
      expect(screen.getByRole("alert")).toBeInTheDocument();

      expect(await accessibilityFindings(view.container)).toEqual([]);

      await actor.type(box(), "Some text.");
      if (name === "Classify") await writeLabels(actor, "Invoice\nOther");
      if (name === "Extract fields") await actor.type(within(fieldGroup(1)).getByLabelText("Name"), "total");
      if (name === "Translate") await actor.selectOptions(screen.getByLabelText("Translate into"), "Spanish");
      await actor.click(button(run));
      await screen.findByRole("heading", { level: 2 });

      expect(await accessibilityFindings(view.container)).toEqual([]);
    },
  );
});

describe("words written right to left (Hebrew, Arabic)", () => {
  it("have their own direction where they are typed: the text, the labels, a field's values and description", async () => {
    const { actor } = await open("Classify", "");

    expect(box()).toHaveAttribute("dir", "auto");
    expect(labelsBox()).toHaveAttribute("dir", "auto");
    await actor.click(tab("Extract fields"));
    await actor.selectOptions(within(fieldGroup(1)).getByLabelText("Type"), "One of these values");
    expect(within(fieldGroup(1)).getByLabelText("Values, separated by commas")).toHaveAttribute(
      "dir",
      "auto",
    );
    expect(within(fieldGroup(1)).getByLabelText("What to look for (optional)")).toHaveAttribute(
      "dir",
      "auto",
    );
  });

  it("have their own direction where they come back: a summary, a translation and a redacted text", async () => {
    api.summarizeText.mockResolvedValue({ ...SUMMARY, summary: "סיכום קצר." });
    api.translateText.mockResolvedValue({ ...TRANSLATION, translation: "טקסט.", target: "he" });
    api.redactFromText.mockResolvedValue({ text: "כתבו אל [email].", counts: { ...NOTHING, email: 1 } });
    const { actor } = await open();

    await actor.click(button("Summarize"));
    expect(await screen.findByText("סיכום קצר.")).toHaveAttribute("dir", "auto");

    await actor.click(tab("Translate"));
    await actor.selectOptions(screen.getByLabelText("Translate into"), "Hebrew");
    await actor.click(button("Translate"));
    expect(await screen.findByText("טקסט.")).toHaveAttribute("dir", "auto");
    expect(screen.getByText("Into Hebrew.")).toBeInTheDocument();

    await actor.click(tab("Redact"));
    await actor.click(button("Redact"));
    expect(await screen.findByText("כתבו אל [email].")).toHaveAttribute("dir", "auto");
  });

  it("have their own direction where they come back: labels and the values of fields", async () => {
    api.classifyText.mockResolvedValue({ ...LABELS, labels: ["חשבונית", "שאלה"] });
    api.extractFromText.mockResolvedValue({ ...VALUES, values: { name: "דנה", tags: ["אחת", "שתיים"] } });
    const { actor } = await open("Classify");
    await writeLabels(actor, "חשבונית\nשאלה\nתלונה");

    await actor.click(button("Classify"));
    // The list takes its direction from its first item, which has none of its own.
    const list = (await screen.findByText("חשבונית")).closest("ul");
    expect(list).toHaveAttribute("dir", "auto");
    expect(screen.getByText("חשבונית")).not.toHaveAttribute("dir");

    await actor.click(tab("Extract fields"));
    await actor.type(within(fieldGroup(1)).getByLabelText("Name"), "name");
    await actor.click(button("Extract"));
    expect(await screen.findByText("דנה")).toHaveAttribute("dir", "auto");
    expect(screen.getByText("אחת, שתיים")).toHaveAttribute("dir", "auto");
  });
});
