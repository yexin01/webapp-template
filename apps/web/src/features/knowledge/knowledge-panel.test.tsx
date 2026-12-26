import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { track } from "@/lib/analytics";

import { KnowledgePanel } from "./knowledge-panel";

const api = vi.hoisted(() => ({
  listKnowledgeDocuments: vi.fn(),
  getKnowledgeDocument: vi.fn(),
  createKnowledgeDocument: vi.fn(),
  deleteKnowledgeDocument: vi.fn(),
  retryKnowledgeDocument: vi.fn(),
  searchKnowledge: vi.fn(),
  askKnowledge: vi.fn(),
  listFiles: vi.fn(),
  addKnowledgePage: vi.fn(), // pack:scrape
}));
const clerk = vi.hoisted(() => ({ organization: null as { id: string; name: string } | null }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/knowledge" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: clerk.organization, membership: null }),
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

type Doc = Schemas["DocumentOut"];

function doc(id: string, title: string, over: Partial<Doc> = {}): Doc {
  return {
    id,
    title,
    source: "text",
    status: "ready",
    code: null,
    url: null,
    file_id: null,
    passage_count: 3,
    embedded_count: 3,
    organization_scoped: false,
    created_at: "2026-10-01T00:00:00Z",
    ready_at: "2026-10-01T00:00:00Z",
    can_delete: true,
    ...over,
  };
}

function listing(
  items: Doc[],
  over: Partial<Omit<Schemas["DocumentPage"], "items">> = {},
): Schemas["DocumentPage"] {
  const can = { add: true, delete: true };
  return { items, next_cursor: null, can, available: true, answers: true, ...over };
}

function passage(title: string, text: string, label = ""): Schemas["PassageOut"] {
  return { document_id: "d1", title, label, text, score: 0.5 };
}

function answer(over: Partial<Schemas["AnswerOut"]> = {}): Schemas["AnswerOut"] {
  return {
    text: "Ship on Friday [1]. Then rest [2].",
    citations: [
      { number: 1, passage: passage("Release plan", "We ship on Friday.", "Dates") },
      { number: 2, passage: passage("Team notes", "Then everyone rests.") },
    ],
    cut: false,
    found: true,
    waiting_for_reindex: 0,
    ...over,
  };
}

const created = (document: Doc, already = false, truncated = false): Schemas["CreatedDocument"] => ({
  document,
  already_added: already,
  truncated,
});

const file = (id: string, name: string, status: Schemas["FileStatus"] = "ready"): Schemas["FileOut"] => ({
  id,
  name,
  status,
  can_delete: true,
  characters: 10,
  code: null,
  created_at: "2026-10-01T00:00:00Z",
  detected_type: "text/plain",
  media_type: "text/plain",
  organization_scoped: false,
  size_bytes: 10,
});
const filePage = (items: Schemas["FileOut"][], next: string | null = null): Schemas["FilePage"] => ({
  items,
  next_cursor: next,
  can: { create: true, delete: true },
  available: true,
});

const rejected = (field: string, message: string) =>
  new ApiError(422, "VALIDATION_FAILED", "The request body or parameters are invalid.", "req_422", {
    fieldErrors: [{ location: "body", field, message, type: "value_error" }],
  });

beforeEach(() => {
  clerk.organization = null;
  for (const mock of Object.values(api)) mock.mockReset();
  api.listKnowledgeDocuments.mockResolvedValue(listing([doc("d1", "Release plan")]));
  api.listFiles.mockResolvedValue(filePage([file("f1", "report.pdf")]));
  vi.mocked(track).mockReset();
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

async function renderPanel() {
  const view = render(<KnowledgePanel />);
  await screen.findByRole("heading", { name: "Ask" });
  return view;
}

/** A line of the page by all its words, also those a `bdi` holds. */
const line = (text: string) => (_: string, node: Element | null) =>
  node?.tagName === "P" && node.textContent === text;
const row = (title: string) => screen.getByRole("heading", { level: 3, name: title }).closest("li")!;
const ask = async (words: string) => {
  await userEvent.type(screen.getByLabelText("Your question"), words);
  await userEvent.keyboard("{Enter}");
};

describe("knowledge base page", () => {
  it("has its heading and says it is loading until the list answers", async () => {
    api.listKnowledgeDocuments.mockReturnValue(new Promise(() => undefined));
    render(<KnowledgePanel />);
    expect(screen.getByRole("heading", { level: 1, name: "Knowledge base" })).toBeInTheDocument();
    expect(screen.getByText("Loading documents…")).toBeInTheDocument();
    // Nothing is offered before the API says what may be done.
    expect(screen.queryByRole("heading", { name: "Ask" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Add to the knowledge base" })).toBeNull();
  });

  it("says that it holds nothing yet, and where to add", async () => {
    api.listKnowledgeDocuments.mockResolvedValue(listing([]));
    await renderPanel();
    expect(screen.getByText("No documents yet")).toBeInTheDocument();
    expect(screen.getByText("Add one above.")).toBeInTheDocument();
  });

  it("shows a failed first page with a way to try again", async () => {
    api.listKnowledgeDocuments
      .mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", "req_1"))
      .mockResolvedValue(listing([doc("d1", "Release plan")]));
    render(<KnowledgePanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { level: 3, name: "Release plan" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Documents" })).toBeInTheDocument();
  });

  it("names the missing embedding settings, offers no asking or adding, and keeps delete", async () => {
    api.listKnowledgeDocuments.mockResolvedValue(
      listing([doc("d1", "Release plan", { status: "failed", code: "not_configured" })], {
        available: false,
      }),
    );
    api.deleteKnowledgeDocument.mockResolvedValue(undefined);
    render(<KnowledgePanel />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("no embedding model");
    for (const setting of ["LLM_MODE=mock", "LLM_EMBEDDING_PROVIDER"])
      expect(alert).toHaveTextContent(setting);
    expect(screen.queryByRole("heading", { name: "Ask" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Add to the knowledge base" })).toBeNull();
    // Retrying needs the model; deleting does not.
    expect(screen.queryByRole("button", { name: /^Try again/ })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Delete Release plan" }));
    expect(api.deleteKnowledgeDocument).toHaveBeenCalledWith(null, "d1");
    expect(await screen.findByText("No documents yet")).toBeInTheDocument();
    expect(screen.queryByText("Add one above.")).toBeNull();
  });

  it("offers no adding or retrying to a caller the API says may not add (ARCH-03)", async () => {
    api.listKnowledgeDocuments.mockResolvedValue(
      listing([doc("d1", "Plan", { status: "failed", code: "embedding_failed", can_delete: false })], {
        can: { add: false, delete: false },
      }),
    );
    await renderPanel();
    expect(screen.queryByRole("heading", { name: "Add to the knowledge base" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Try again|Delete/ })).toBeNull();
  });

  it("asks in the active organization", async () => {
    clerk.organization = { id: "org_1", name: "Acme" };
    await renderPanel();
    expect(api.listKnowledgeDocuments).toHaveBeenCalledWith("org_1", null, {
      signal: expect.any(AbortSignal),
    });
  });

  it("loads the next page, and keeps focus", async () => {
    api.listKnowledgeDocuments
      .mockResolvedValueOnce(listing([doc("d1", "Alpha")], { next_cursor: "c2" }))
      .mockResolvedValueOnce(listing([doc("d2", "Beta")]));
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByRole("heading", { level: 3, name: "Beta" })).toBeInTheDocument();
    expect(api.listKnowledgeDocuments).toHaveBeenLastCalledWith(null, "c2", {
      signal: expect.any(AbortSignal),
    });
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    await waitFor(() => expect(screen.getByRole("button", { name: "Delete Beta" })).toHaveFocus());
  });
});

describe("a document's state, in words to act on", () => {
  it.each([
    ["no_text", "add its text instead", false],
    ["too_large", "Split it and add the parts", false],
    ["duplicate", "Delete this one", false],
    ["file_unreadable", "add a file that holds text", false],
    // Failed for it, it no longer goes on by itself: three days passed without any progress.
    ["budget_exceeded", "stayed used up for three days. Try again", true],
    ["not_configured", "Ask whoever runs this app", true],
    ["embedding_failed", "Try again later", true],
    ["processing_failed", "Try again", true],
  ] as const)("says what to do about %s", async (code, words, retry) => {
    api.listKnowledgeDocuments.mockResolvedValue(listing([doc("d1", "Plan", { status: "failed", code })]));
    await renderPanel();
    expect(within(row("Plan")).getByText(/^Failed:/)).toHaveTextContent(words);
    expect(screen.queryByRole("button", { name: "Try again Plan" }) !== null).toBe(retry);
  });

  it("says something for a code this build does not know", async () => {
    api.listKnowledgeDocuments.mockResolvedValue(
      listing([doc("d1", "Plan", { status: "failed", code: "melted" as Schemas["DocumentCode"] })]),
    );
    await renderPanel();
    expect(within(row("Plan")).getByText("Failed: It could not be processed.")).toBeInTheDocument();
  });

  it.each([
    [{ status: "waiting", passage_count: null }, "Waiting for the text of its file to be read"],
    [{ status: "processing", passage_count: null }, "Being processed"],
    [
      { status: "processing", passage_count: 200, embedded_count: 64 },
      "Being processed: 64 of 200 passages ready",
    ],
    [
      { status: "processing", code: "budget_exceeded" },
      "Waiting: the allowance of model tokens is used up. It goes on by itself when there is some again.",
    ],
    [
      { status: "processing", code: "embedding_failed", passage_count: 3, embedded_count: 0 },
      "Waiting: the embedding provider does not answer at the moment. It is tried again by itself.",
    ],
    [{ status: "ready", passage_count: 1 }, "Ready: 1 passage"],
  ] as const)("shows %o as %s", async (over, line) => {
    api.listKnowledgeDocuments.mockResolvedValue(listing([doc("d1", "Plan", over)]));
    await renderPanel();
    expect(within(row("Plan")).getByText(line)).toBeInTheDocument();
  });

  it("tries a failed document again, shows it being processed and keeps focus on it", async () => {
    const failed = doc("d1", "Plan", { status: "failed", code: "embedding_failed" });
    api.listKnowledgeDocuments.mockResolvedValue(listing([failed]));
    api.retryKnowledgeDocument.mockResolvedValue({ ...failed, status: "processing", code: null });
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Try again Plan" }));
    expect(api.retryKnowledgeDocument).toHaveBeenCalledWith(null, "d1");
    expect(
      await within(row("Plan")).findByText("Being processed: 3 of 3 passages ready"),
    ).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("heading", { level: 3, name: "Plan" })).toHaveFocus());
    expect(screen.getByText("Trying “Plan” again.")).toBeInTheDocument();
  });

  it("shows why a retry was refused, and drops a document that is gone", async () => {
    const failed = doc("d1", "Plan", { status: "failed", code: "embedding_failed" });
    api.listKnowledgeDocuments.mockResolvedValue(listing([failed]));
    // A refusal that says nothing of the document itself; a 409 is read and shown (the next test).
    api.retryKnowledgeDocument.mockRejectedValueOnce(
      new ApiError(429, "RATE_LIMITED", "Too many.", null, { retryAfterSeconds: 30 }),
    );
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Try again Plan" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Try again in about 30 seconds.");

    api.retryKnowledgeDocument.mockRejectedValueOnce(new ApiError(404, "NOT_FOUND", "Gone.", null));
    await userEvent.click(screen.getByRole("button", { name: "Try again Plan" }));
    expect(await screen.findByText("No documents yet")).toBeInTheDocument();
    expect(screen.getByText("“Plan” is no longer in the knowledge base.")).toBeInTheDocument();
  });

  it("reads a document that was tried again meanwhile, and shows it as it is", async () => {
    api.listKnowledgeDocuments.mockResolvedValue(
      listing([doc("d1", "Plan", { status: "failed", code: "embedding_failed" })]),
    );
    api.retryKnowledgeDocument.mockRejectedValue(
      new ApiError(409, "CONFLICT", "Only a document that failed can be tried again.", null),
    );
    api.getKnowledgeDocument.mockResolvedValue(doc("d1", "Plan", { status: "ready" }));
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Try again Plan" }));

    expect(await within(row("Plan")).findByText("Ready: 3 passages")).toBeInTheDocument();
    expect(api.getKnowledgeDocument).toHaveBeenCalledWith(null, "d1");
    expect(screen.queryByRole("button", { name: "Try again Plan" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText("“Plan”. Ready: 3 passages.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("heading", { level: 3, name: "Plan" })).toHaveFocus());
  });

  it("links a page's address when it is http or https, and only then", async () => {
    api.listKnowledgeDocuments.mockResolvedValue(
      listing([
        doc("d1", "Web", { source: "url", url: "https://example.com/a" }),
        doc("d2", "Odd", { source: "url", url: "javascript:alert(1)" }),
      ]),
    );
    await renderPanel();
    const link = screen.getByRole("link", { name: "https://example.com/a, opens in a new tab" });
    expect(link).toHaveAttribute("href", "https://example.com/a");
    expect(link).toHaveAttribute("rel", "noopener noreferrer nofollow");
    expect(link).toHaveAttribute("target", "_blank");
    expect(within(row("Odd")).queryByRole("link")).toBeNull();
    expect(within(row("Odd")).getByText("javascript:alert(1)")).toBeInTheDocument();
  });
});

describe("adding a text", () => {
  const fill = async (title: string, text: string) => {
    await userEvent.type(screen.getByLabelText("Title"), title);
    await userEvent.click(screen.getByLabelText("Text"));
    await userEvent.paste(text);
  };
  const add = () => userEvent.click(screen.getByRole("button", { name: "Add text" }));

  it("sends it with an Idempotency-Key, lists it, says so and empties the form", async () => {
    const fresh = doc("d9", "Fresh", { status: "processing", passage_count: null });
    api.createKnowledgeDocument.mockResolvedValue(created(fresh));
    api.getKnowledgeDocument.mockReturnValue(new Promise(() => undefined));
    await renderPanel();
    await fill("  Fresh  ", "Some words.");
    await add();
    expect(api.createKnowledgeDocument).toHaveBeenCalledWith(
      null,
      { title: "Fresh", text: "Some words." },
      expect.any(String),
    );
    expect(await screen.findByRole("heading", { level: 3, name: "Fresh" })).toBeInTheDocument();
    expect(
      screen.getByText(line("Added “Fresh”. Its progress is shown under Documents.")),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Title")).toHaveValue("");
    expect(screen.getByLabelText("Text")).toHaveValue("");
  });

  it("says when the knowledge base holds it already, and lists it once", async () => {
    api.createKnowledgeDocument.mockResolvedValue(created(doc("d1", "Release plan"), true));
    await renderPanel();
    await fill("Again", "Some words.");
    await add();
    expect(
      await screen.findByText(line("“Release plan” is already in the knowledge base.")),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 3, name: "Release plan" })).toHaveLength(1);
  });

  it("refuses an empty title or text, and a text that is too long, before it sends anything", async () => {
    await renderPanel();
    await add();
    expect(await screen.findByText("Enter a title.")).toBeInTheDocument();
    expect(screen.getByLabelText("Title")).toHaveAttribute("aria-invalid", "true");
    await userEvent.type(screen.getByLabelText("Title"), "T");
    await add();
    expect(screen.getByText("Enter some text.")).toBeInTheDocument();
    expect(screen.getByLabelText("Text")).toHaveAttribute("aria-invalid", "true");
    await userEvent.click(screen.getByLabelText("Text"));
    await userEvent.paste("a".repeat(200_001));
    await add();
    expect(screen.getByText("Use at most 200,000 characters.")).toBeInTheDocument();
    expect(api.createKnowledgeDocument).not.toHaveBeenCalled();
  });

  it("counts a title's characters as the server does: 200 emoji fit, 201 letters do not", async () => {
    api.createKnowledgeDocument.mockResolvedValue(created(doc("d9", "x")));
    await renderPanel();
    const title = screen.getByLabelText("Title");
    // 200 characters, but 400 UTF-16 units: all of them are typed.
    const emoji = "\u{1F600}".repeat(200);
    await userEvent.click(title);
    await userEvent.paste(emoji);
    expect(title).toHaveValue(emoji);
    await userEvent.click(screen.getByLabelText("Text"));
    await userEvent.paste("words");
    await add();
    expect(api.createKnowledgeDocument).toHaveBeenCalledOnce();
    await userEvent.clear(title);
    await userEvent.click(title);
    await userEvent.paste("a".repeat(201));
    await userEvent.click(screen.getByLabelText("Text"));
    await userEvent.paste("words");
    await add();
    expect(screen.getByText("Use at most 200 characters.")).toBeInTheDocument();
    expect(api.createKnowledgeDocument).toHaveBeenCalledOnce();
  });

  it("puts what the server says about a field beside it, and keeps what was typed", async () => {
    api.createKnowledgeDocument.mockRejectedValue(rejected("title", "A document needs a title."));
    await renderPanel();
    await fill("Plan", "words");
    await add();
    expect(await screen.findByText("A document needs a title.")).toBeInTheDocument();
    expect(screen.getByLabelText("Title")).toHaveValue("Plan");
    expect(screen.getByLabelText("Text")).toHaveValue("words");
  });

  it("puts a full knowledge base beside the text", async () => {
    api.createKnowledgeDocument.mockRejectedValue(
      new ApiError(409, "CONFLICT", "This knowledge base holds 1000 documents, the most it may.", null),
    );
    await renderPanel();
    await fill("Plan", "words");
    await add();
    expect(await screen.findByText(/holds 1000 documents/)).toBeInTheDocument();
    expect(screen.getByLabelText("Text")).toHaveAttribute("aria-invalid", "true");
  });

  it("sends the same key when the same submission is tried again, and a new one for another", async () => {
    api.createKnowledgeDocument
      .mockRejectedValueOnce(new ApiError(0, "TIMEOUT", "Too long.", null))
      .mockResolvedValue(created(doc("d9", "Plan")));
    await renderPanel();
    await fill("Plan", "words");
    await add();
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await screen.findByRole("heading", { level: 3, name: "Plan" });
    const [first, second] = api.createKnowledgeDocument.mock.calls;
    expect(second?.[2]).toBe(first?.[2]);
    await fill("Plan", "words");
    await add();
    await waitFor(() => expect(api.createKnowledgeDocument).toHaveBeenCalledTimes(3));
    expect(api.createKnowledgeDocument.mock.calls[2]?.[2]).not.toBe(first?.[2]);
  });

  it("says in the API's words what is not set up", async () => {
    api.createKnowledgeDocument.mockRejectedValue(
      new ApiError(503, "NOT_CONFIGURED", "The knowledge base has no embedding model. LLM_MODE=mock", null),
    );
    await renderPanel();
    await fill("Plan", "words");
    await add();
    expect(await screen.findByRole("alert")).toHaveTextContent("has no embedding model");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("is kept while another kind of document is chosen", async () => {
    await renderPanel();
    await fill("Plan", "words");
    await userEvent.click(screen.getByRole("radio", { name: "A file" }));
    await userEvent.click(screen.getByRole("radio", { name: "A text" }));
    expect(screen.getByLabelText("Title")).toHaveValue("Plan");
    expect(screen.getByLabelText("Text")).toHaveValue("words");
  });
});

describe("adding a file", () => {
  const chooseFiles = async () => {
    await renderPanel();
    await userEvent.click(screen.getByRole("radio", { name: "A file" }));
  };

  it("asks for the files only when one is wanted, offers the ready ones and links the files page", async () => {
    api.listFiles.mockResolvedValue(
      filePage([
        file("f1", "report.pdf"),
        file("f2", "scan.png", "unsupported"),
        file("f3", "new.txt", "processing"),
      ]),
    );
    await renderPanel();
    expect(api.listFiles).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("radio", { name: "A file" }));
    const select = await screen.findByLabelText("File");
    expect(
      within(select)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["Choose a file…", "report.pdf"]);
    expect(screen.getByRole("link", { name: "Upload and manage files" })).toHaveAttribute("href", "/files");
  });

  it("adds the chosen file and refuses none", async () => {
    api.createKnowledgeDocument.mockResolvedValue(
      created(doc("d9", "report.pdf", { source: "file", file_id: "f1", status: "processing" })),
    );
    api.getKnowledgeDocument.mockReturnValue(new Promise(() => undefined));
    await chooseFiles();
    await screen.findByLabelText("File");
    await userEvent.click(screen.getByRole("button", { name: "Add file" }));
    expect(await screen.findByText("Choose a file.")).toBeInTheDocument();
    expect(api.createKnowledgeDocument).not.toHaveBeenCalled();
    await userEvent.selectOptions(screen.getByLabelText("File"), "f1");
    await userEvent.click(screen.getByRole("button", { name: "Add file" }));
    expect(api.createKnowledgeDocument).toHaveBeenCalledWith(null, { file_id: "f1" }, expect.any(String));
    expect(await screen.findByRole("heading", { level: 3, name: "report.pdf" })).toBeInTheDocument();
    expect(screen.getByLabelText("File")).toHaveValue("");
  });

  it("says that a file deleted meanwhile is gone, and reads the files again", async () => {
    api.listFiles
      .mockResolvedValueOnce(filePage([file("f1", "report.pdf"), file("f2", "notes.txt")]))
      .mockResolvedValue(filePage([file("f2", "notes.txt")]));
    api.createKnowledgeDocument.mockRejectedValue(new ApiError(404, "NOT_FOUND", "Not found.", "req_404"));
    await chooseFiles();
    await userEvent.selectOptions(await screen.findByLabelText("File"), "f1");
    await userEvent.click(screen.getByRole("button", { name: "Add file" }));

    const note = await screen.findByText(/^That file is gone: it was deleted/);
    await waitFor(() => expect(note).toHaveFocus());
    const select = await screen.findByLabelText("File");
    expect(
      within(select)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["Choose a file…", "notes.txt"]);
    expect(select).toHaveValue("");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(api.listFiles).toHaveBeenCalledTimes(2);
    // Gone with the next submission.
    await userEvent.click(screen.getByRole("button", { name: "Add file" }));
    expect(screen.queryByText(/^That file is gone/)).toBeNull();
  });

  it("says when no file is ready", async () => {
    api.listFiles.mockResolvedValue(filePage([file("f2", "scan.png", "unsupported")]));
    await chooseFiles();
    expect(await screen.findByText("No file is ready to add.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add file" })).toBeNull();
    expect(screen.getByRole("link", { name: "Upload and manage files" })).toBeInTheDocument();
  });

  it("reads the next page of files", async () => {
    api.listFiles
      .mockResolvedValueOnce(filePage([file("f2", "scan.png", "unsupported")], "c2"))
      .mockResolvedValueOnce(filePage([file("f1", "report.pdf")]));
    await chooseFiles();
    await userEvent.click(await screen.findByRole("button", { name: "More files" }));
    const select = await screen.findByLabelText("File");
    expect(within(select).getByRole("option", { name: "report.pdf" })).toBeInTheDocument();
    await waitFor(() => expect(select).toHaveFocus());
  });

  const choose = (kind: string) => userEvent.click(screen.getByRole("radio", { name: kind }));
  const offered = () =>
    within(screen.getByLabelText("File"))
      .getAllByRole("option")
      .map((option) => option.textContent);

  it("reads the files again when a file is wanted again, so that one read since is offered", async () => {
    api.listFiles
      .mockResolvedValueOnce(filePage([file("f1", "report.pdf", "processing")]))
      .mockResolvedValue(filePage([file("f1", "report.pdf")]));
    await chooseFiles();
    expect(await screen.findByText("No file is ready to add.")).toBeInTheDocument();
    await choose("A text");
    await choose("A file");

    expect(await screen.findByLabelText("File")).toBeInTheDocument();
    expect(offered()).toEqual(["Choose a file…", "report.pdf"]);
    expect(screen.queryByText("No file is ready to add.")).toBeNull();
    expect(api.listFiles).toHaveBeenCalledTimes(2);
  });

  it("keeps what is chosen while the files are read again", async () => {
    let answer: (page: Schemas["FilePage"]) => void = () => undefined;
    api.listFiles
      .mockResolvedValueOnce(filePage([file("f1", "report.pdf")]))
      .mockReturnValue(new Promise((resolve) => (answer = resolve)));
    await chooseFiles();
    await userEvent.selectOptions(await screen.findByLabelText("File"), "f1");
    await choose("A text");
    await choose("A file");

    expect(screen.getByLabelText("File")).toHaveValue("f1");
    await act(async () => answer(filePage([file("f2", "notes.txt"), file("f1", "report.pdf")])));
    expect(offered()).toEqual(["Choose a file…", "notes.txt", "report.pdf"]);
    expect(screen.getByLabelText("File")).toHaveValue("f1");
  });

  it("keeps one chosen from a later page, which the first page read again does not hold", async () => {
    api.listFiles
      .mockResolvedValueOnce(filePage([file("f1", "report.pdf")], "c2"))
      .mockResolvedValueOnce(filePage([file("f2", "old.txt")]))
      .mockResolvedValue(filePage([file("f1", "report.pdf")], "c2"));
    await chooseFiles();
    await userEvent.click(await screen.findByRole("button", { name: "More files" }));
    await userEvent.selectOptions(screen.getByLabelText("File"), "f2");
    await choose("A text");
    await choose("A file");

    await waitFor(() => expect(api.listFiles).toHaveBeenCalledTimes(3));
    expect(await screen.findByRole("button", { name: "More files" })).toBeInTheDocument();
    expect(screen.getByLabelText("File")).toHaveValue("f2");
  });

  it("shows a failed list of files with a way to try again", async () => {
    api.listFiles
      .mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", null))
      .mockResolvedValue(filePage([file("f1", "report.pdf")]));
    await chooseFiles();
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    // Try again went with its message: the form has the focus, says what it is, and Tab goes on to its list (FE-09).
    expect(screen.getByRole("form", { name: "Add a file" })).toHaveFocus();
    const list = await screen.findByLabelText("File");
    await userEvent.tab();
    expect(list).toHaveFocus();
  });

  it("keeps the keyboard at More files when a failed page of them is asked for again", async () => {
    api.listFiles
      .mockResolvedValueOnce(filePage([file("f1", "report.pdf")], "c1"))
      .mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", null))
      .mockResolvedValue(filePage([file("f2", "old.txt")], "c2"));
    await chooseFiles();
    await userEvent.click(await screen.findByRole("button", { name: "More files" }));
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("option", { name: "old.txt" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "More files" })).toHaveFocus();
  });
});

// pack:scrape:start
describe("adding a web page", () => {
  const choosePage = async () => {
    await renderPanel();
    await userEvent.click(screen.getByRole("radio", { name: "A web page" }));
  };
  const address = () => screen.getByLabelText("Address of the page");

  it("reads it once and lists it", async () => {
    api.addKnowledgePage.mockResolvedValue(created(doc("d9", "Docs", { source: "url" })));
    await choosePage();
    await userEvent.type(address(), "  https://example.com/docs  ");
    await userEvent.click(screen.getByRole("button", { name: "Add page" }));
    expect(api.addKnowledgePage).toHaveBeenCalledWith(null, { url: "https://example.com/docs" });
    expect(await screen.findByRole("heading", { level: 3, name: "Docs" })).toBeInTheDocument();
    expect(address()).toHaveValue("");
  });

  it("says when only the first part of a long page was added", async () => {
    api.addKnowledgePage.mockResolvedValue(created(doc("d9", "Docs", { source: "url" }), false, true));
    await choosePage();
    await userEvent.type(address(), "https://example.com/docs");
    await userEvent.click(screen.getByRole("button", { name: "Add page" }));
    const said = "Added “Docs”, but only its first part: the page is longer than can be read at once.";
    expect(await screen.findByText(line(said))).toHaveClass("notice-warning");
  });

  it("refuses no address, and puts what the server says beside the field", async () => {
    api.addKnowledgePage.mockRejectedValue(
      new ApiError(400, "INVALID_REQUEST", "This page holds no text.", null),
    );
    await choosePage();
    await userEvent.click(screen.getByRole("button", { name: "Add page" }));
    expect(await screen.findByText("Enter the address of a page.")).toBeInTheDocument();
    await userEvent.type(address(), "https://example.com/empty");
    await userEvent.click(screen.getByRole("button", { name: "Add page" }));
    expect(await screen.findByText("This page holds no text.")).toBeInTheDocument();
    expect(address()).toHaveValue("https://example.com/empty");
  });

  it("says in the API's words that reading pages is off", async () => {
    api.addKnowledgePage.mockRejectedValue(
      new ApiError(503, "NOT_CONFIGURED", "Reading web pages is off (SCRAPE_MODE=disabled).", null),
    );
    await choosePage();
    await userEvent.type(address(), "https://example.com");
    await userEvent.click(screen.getByRole("button", { name: "Add page" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("SCRAPE_MODE=disabled");
  });
});

// pack:scrape:end
describe("another kind chosen while one is being added", () => {
  /** A request that this test answers. */
  function held() {
    const request = {} as { resolve: (value: unknown) => void; reject: (error: unknown) => void };
    const sent = new Promise((resolve, reject) => Object.assign(request, { resolve, reject }));
    return { sent, ...request };
  }
  const choose = (kind: string) => userEvent.click(screen.getByRole("radio", { name: kind }));
  async function addFile() {
    await renderPanel();
    await choose("A file");
    await userEvent.selectOptions(await screen.findByLabelText("File"), "f1");
    await userEvent.click(screen.getByRole("button", { name: "Add file" }));
  }

  it("keeps the file's form, and lists what it added", async () => {
    const request = held();
    api.createKnowledgeDocument.mockReturnValue(request.sent);
    await addFile();
    await choose("A text");
    await act(async () => request.resolve(created(doc("d9", "report.pdf", { source: "file" }))));

    expect(screen.getByRole("heading", { level: 3, name: "report.pdf" })).toBeInTheDocument();
    expect(
      screen.getByText(line("Added “report.pdf”. Its progress is shown under Documents.")),
    ).toBeVisible();
    await choose("A file");
    expect(screen.getByLabelText("File")).toHaveValue("");
  });

  it("does not read the files again while one is being added", async () => {
    api.createKnowledgeDocument.mockReturnValue(new Promise(() => undefined));
    await addFile();
    await choose("A text");
    await choose("A file");
    expect(screen.getByRole("button", { name: "Adding…" })).toBeDisabled();
    expect(api.listFiles).toHaveBeenCalledOnce();
  });

  it("says that a file was refused, and why beside it", async () => {
    const request = held();
    api.createKnowledgeDocument.mockReturnValue(request.sent);
    await addFile();
    await choose("A text");
    await userEvent.type(screen.getByLabelText("Title"), "Plan");
    await act(async () =>
      request.reject(new ApiError(400, "INVALID_REQUEST", "This file holds no text.", null)),
    );

    expect(screen.getByText("Not added from “A file”: This file holds no text.")).toBeVisible();
    // What is being typed stays, with the focus.
    expect(screen.getByLabelText("Title")).toHaveValue("Plan");
    expect(screen.getByLabelText("Title")).toHaveFocus();
    await choose("A file");
    expect(screen.getByLabelText("File")).toHaveValue("f1");
    expect(screen.getByRole("alert")).toHaveTextContent("This file holds no text.");
  });

  it("says of a text too that it was refused", async () => {
    const request = held();
    api.createKnowledgeDocument.mockReturnValue(request.sent);
    await renderPanel();
    await userEvent.type(screen.getByLabelText("Title"), "Plan");
    await userEvent.type(screen.getByLabelText("Text"), "words");
    await userEvent.click(screen.getByRole("button", { name: "Add text" }));
    await choose("A file");
    await act(async () =>
      request.reject(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Try again later.", "req_503")),
    );
    expect(screen.getByText("Not added from “A text”: Try again later.")).toBeVisible();
  });
});

describe("deleting", () => {
  it("asks first, deletes, and says so", async () => {
    api.deleteKnowledgeDocument.mockResolvedValue(undefined);
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Delete Release plan" }));
    expect(window.confirm).toHaveBeenCalledWith("Delete “Release plan”? This cannot be undone.");
    expect(await screen.findByText("Deleted “Release plan”.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Documents" })).toHaveFocus();
  });
});

describe("documents being worked on", () => {
  const working = (count: number) =>
    Array.from({ length: count }, (_, at) =>
      doc(`d${at}`, `T${at}`, { status: "processing", passage_count: null, embedded_count: 0 }),
    );
  /** Every `GET` sent, with its signal. */
  let sent: { orgId: string | null; id: string; signal: AbortSignal }[] = [];

  /** Answers each document's `GET` with `found(id)`, one after another, 40 ms apart, unless it is cancelled. */
  function answers(found: (id: string) => Doc | ApiError) {
    api.getKnowledgeDocument.mockImplementation(
      (orgId: string | null, id: string, { signal }: { signal: AbortSignal }) => {
        sent.push({ orgId, id, signal });
        const result = found(id);
        return new Promise((resolve, reject) => {
          const timer = setTimeout(
            () => (result instanceof ApiError ? reject(result) : resolve(result)),
            40 * (Number(id.slice(1)) + 1),
          );
          signal.addEventListener("abort", () => clearTimeout(timer));
        });
      },
    );
  }

  beforeEach(() => {
    sent = [];
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => vi.useRealTimers());

  const announced = () => screen.getAllByRole("status").map((each) => each.textContent);

  it("ends after one look when all of them are ready by then, and says it in one sentence", async () => {
    api.listKnowledgeDocuments.mockResolvedValue(listing(working(10)));
    answers((id) => doc(id, `T${id.slice(1)}`));
    await renderPanel();
    await act(() => vi.advanceTimersByTimeAsync(2_500));

    expect(screen.getAllByText("Ready: 3 passages")).toHaveLength(10);
    expect(announced()).toContain("10 documents are ready.");
    await act(() => vi.advanceTimersByTimeAsync(120_000));
    expect(sent).toHaveLength(10);
    expect(sent.filter(({ signal }) => signal.aborted)).toEqual([]);
  });

  it("says how many are ready and how many failed, and names one alone", async () => {
    clerk.organization = { id: "org_1", name: "Acme" };
    api.listKnowledgeDocuments.mockResolvedValue(listing(working(3)));
    let second = false;
    answers((id) => {
      if (id === "d2" && !second) return doc(id, "T2", { status: "processing", passage_count: null });
      if (id === "d1") return doc(id, "T1", { status: "failed", code: "embedding_failed" });
      return doc(id, `T${id.slice(1)}`);
    });
    await renderPanel();
    await act(() => vi.advanceTimersByTimeAsync(2_500));
    expect(announced()).toContain("1 document is ready, 1 failed.");
    expect(sent.map(({ orgId }) => orgId)).toEqual(["org_1", "org_1", "org_1"]);

    second = true;
    await act(() => vi.advanceTimersByTimeAsync(2_500));
    expect(announced()).toContain("“T2”. Ready: 3 passages.");
    expect(sent).toHaveLength(4);
  });

  it("says which one is gone, in the sentence of its look", async () => {
    api.listKnowledgeDocuments.mockResolvedValue(listing(working(2)));
    answers((id) =>
      id === "d0" ? new ApiError(404, "NOT_FOUND", "Gone.", null) : doc(id, `T${id.slice(1)}`),
    );
    await renderPanel();
    await act(() => vi.advanceTimersByTimeAsync(2_500));
    expect(screen.queryByRole("heading", { level: 3, name: "T0" })).toBeNull();
    expect(announced()).toContain("“T1”. Ready: 3 passages. “T0” is no longer in the knowledge base.");
  });
});

describe("asking the mock model (LLM_MODE=mock)", () => {
  // An answer may hold anything: here the marks of a prompt and Markdown's, with the one citation the mock model adds.
  const text =
    "This is the mock model: LLM_MODE is mock, so no provider was called. You wrote: <<passage 1 ab12>>\n" +
    "From: Release plan (Dates)\n\n# Release\n\nThe release goes out on Friday.\n<<end of passage 1 ab12>>\n\n" +
    "Question: when [1]";

  it("shows what it sends back as text, with its one citation", async () => {
    api.askKnowledge.mockResolvedValue(
      answer({ text, citations: [{ number: 1, passage: passage("Release plan", "Friday.", "Dates") }] }),
    );
    await renderPanel();
    await userEvent.type(screen.getByLabelText("Your question"), "when{Enter}");
    const source = await screen.findByRole("button", { name: "Source [1]: Release plan · Dates" });
    const shown = source.closest("div")!;
    expect(shown).toHaveTextContent("<<passage 1 ab12>>");
    expect(shown).toHaveTextContent("# Release");
    expect(shown).toHaveTextContent("Question: when");
    expect(shown.querySelectorAll("h1, passage, a")).toHaveLength(0);
    expect(screen.getByText("Answer ready, with 1 source.")).toBeInTheDocument();
  });
});

describe("asking", () => {
  it("shows the answer, takes focus to it and announces it", async () => {
    api.askKnowledge.mockResolvedValue(answer());
    await renderPanel();
    await ask("  When do   we ship?  ");
    expect(api.askKnowledge).toHaveBeenCalledWith(null, { question: "When do we ship?" });
    const heading = await screen.findByRole("heading", { name: "Answer to “When do we ship?”" });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(screen.getByText("Answer ready, with 2 sources.")).toBeInTheDocument();
  });

  it("leaves the keyboard in the box when somebody types on while the answer is written", async () => {
    let finish: () => void = () => undefined;
    api.askKnowledge.mockReturnValue(new Promise((resolve) => (finish = () => resolve(answer()))));
    await renderPanel();
    await ask("When do we ship?");

    await userEvent.type(screen.getByLabelText("Your question"), " And where");
    await act(async () => finish());

    expect(screen.getByRole("heading", { name: "Answer to “When do we ship?”" })).toBeInTheDocument();
    expect(screen.getByLabelText("Your question")).toHaveFocus();
    expect(screen.getByLabelText("Your question")).toHaveValue("When do we ship? And where");
  });

  it("makes each citation a button named after its document, which opens that passage", async () => {
    api.askKnowledge.mockResolvedValue(answer());
    await renderPanel();
    await ask("When?");
    const first = await screen.findByRole("button", { name: "Source [1]: Release plan · Dates" });
    expect(screen.getByRole("button", { name: "Source [2]: Team notes" })).toBeInTheDocument();
    const source = screen.getByRole("group", { name: "[1] Release plan · Dates" }).closest("details")!;
    expect(source.open).toBe(false);
    await userEvent.click(first);
    expect(source.open).toBe(true);
    expect(within(source).getByText("We ship on Friday.")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "[1] Release plan · Dates" })).toHaveFocus();
    await userEvent.click(within(source).getByRole("button", { name: "Back to the answer" }));
    expect(first).toHaveFocus();
  });

  it("opens a citation from the keyboard", async () => {
    api.askKnowledge.mockResolvedValue(answer());
    await renderPanel();
    await ask("When?");
    const second = await screen.findByRole("button", { name: "Source [2]: Team notes" });
    second.focus();
    await userEvent.keyboard("{Enter}");
    expect(screen.getByRole("group", { name: "[2] Team notes" })).toHaveFocus();
  });

  it("starts each answer's sources closed, and goes back to no button of an earlier one", async () => {
    api.askKnowledge
      .mockResolvedValueOnce(answer())
      .mockResolvedValueOnce(
        answer({ citations: [{ number: 1, passage: passage("Other", "new") }], text: "Other [1]." }),
      );
    await renderPanel();
    await ask("First?");
    await userEvent.click(await screen.findByRole("button", { name: "Source [1]: Release plan · Dates" }));
    await userEvent.clear(screen.getByLabelText("Your question"));
    await ask("Second?");
    await screen.findByRole("heading", { name: "Answer to “Second?”" });
    const source = screen.getByRole("group", { name: "[1] Other" }).closest("details")!;
    expect(source.open).toBe(false);
    // Opened by its summary, not by a citation: "Back" has no button to return to and goes to the answer.
    await userEvent.click(within(source).getByText("[1] Other"));
    await userEvent.click(within(source).getByRole("button", { name: "Back to the answer" }));
    expect(screen.getByRole("button", { name: "Source [1]: Other" }).closest("div")).toHaveFocus();
  });

  it("leaves a number without a citation, and one in code, as text", async () => {
    api.askKnowledge.mockResolvedValue(
      answer({
        text: "See [99], and `rows[1]`.\n\nDone [1].",
        citations: [{ number: 1, passage: passage("Release plan", "x") }],
      }),
    );
    await renderPanel();
    await ask("When?");
    const source = await screen.findByRole("button", { name: "Source [1]: Release plan" });
    expect(screen.getAllByRole("button", { name: /^Source / })).toHaveLength(1);
    // Two paragraphs: the first is text alone, and the one button stands in the second.
    const [first, second] = [...source.closest("div")!.querySelectorAll("p")];
    expect(first).toHaveTextContent(/^See \[99\], and `rows\[1\]`\.$/);
    expect(within(first!).queryByRole("button")).toBeNull();
    expect(second).toContainElement(source);
  });

  it("says when nothing was found, and counts documents that wait for reindexing", async () => {
    api.askKnowledge.mockResolvedValue(
      answer({
        found: false,
        citations: [],
        text: "Nothing in the knowledge base answers this question.",
        waiting_for_reindex: 2,
      }),
    );
    await renderPanel();
    await ask("Unknown?");
    expect(await screen.findByText("Nothing found")).toBeInTheDocument();
    expect(screen.getByText("Nothing in the knowledge base answers this question.")).toBeInTheDocument();
    expect(screen.getByText(/2 documents were made with another embedding model/)).toBeInTheDocument();
    expect(screen.queryByText("Sources")).toBeNull();
  });

  it("says that an answer was cut, and when it cites nothing", async () => {
    api.askKnowledge.mockResolvedValue(answer({ cut: true, citations: [], text: "Partly" }));
    await renderPanel();
    await ask("When?");
    expect(await screen.findByText(/cut short/)).toBeInTheDocument();
    expect(screen.getByText(/cites no passage/)).toBeInTheDocument();
  });

  it("says once that the model ran out of room before it wrote a word", async () => {
    const said = "The model ran out of room before it wrote an answer. A narrower question may fit.";
    api.askKnowledge.mockResolvedValue(answer({ cut: true, citations: [], text: said }));
    await renderPanel();
    await ask("When?");
    expect(await screen.findByText(said)).toBeInTheDocument();
    // No second line beside it, neither on the page nor to a reader of the screen.
    expect(screen.queryByText(/cut short/)).toBeNull();
    expect(screen.queryByText(/cites no passage/)).toBeNull();
    expect(screen.getByText("No answer was written: the model ran out of room.")).toBeInTheDocument();
    expect(screen.queryByText(/Answer ready/)).toBeNull();
  });

  it("searches alone, without a language model", async () => {
    api.searchKnowledge.mockResolvedValue({
      passages: [passage("Release plan", "We ship on Friday.\nAt noon.", "Dates")],
      waiting_for_reindex: 1,
    });
    await renderPanel();
    await userEvent.type(screen.getByLabelText("Your question"), "friday");
    await userEvent.click(screen.getByRole("button", { name: "Search only" }));
    expect(api.searchKnowledge).toHaveBeenCalledWith(null, { query: "friday", limit: 8 });
    expect(api.askKnowledge).not.toHaveBeenCalled();
    expect(await screen.findByRole("heading", { name: "Release plan · Dates" })).toBeInTheDocument();
    expect(screen.getByText(/We ship on Friday\./)).toHaveTextContent("We ship on Friday. At noon.");
    expect(screen.getByText("1 passage found.")).toBeInTheDocument();
    expect(
      screen.getByText(/1 document was made with another embedding model and is not searched/),
    ).toBeInTheDocument();
  });

  it("says when a search finds no passage", async () => {
    api.searchKnowledge.mockResolvedValue({ passages: [], waiting_for_reindex: 0 });
    await renderPanel();
    await userEvent.type(screen.getByLabelText("Your question"), "zz");
    await userEvent.click(screen.getByRole("button", { name: "Search only" }));
    expect(await screen.findByText("No passages found")).toBeInTheDocument();
  });

  it("refuses an empty question, and one that is too long", async () => {
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText("Type a question.")).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Your question"));
    await userEvent.paste("a".repeat(1001));
    await userEvent.click(screen.getByRole("button", { name: "Search only" }));
    expect(screen.getByText("Use at most 1000 characters.")).toBeInTheDocument();
    expect(api.askKnowledge).not.toHaveBeenCalled();
    expect(api.searchKnowledge).not.toHaveBeenCalled();
  });

  it("says both buttons are off while it waits, and runs one request", async () => {
    api.askKnowledge.mockReturnValue(new Promise(() => undefined));
    await renderPanel();
    await ask("When?");
    expect(screen.getByRole("button", { name: "Answering…" })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByRole("button", { name: "Search only" })).toHaveAttribute("aria-disabled", "true");
    await userEvent.type(screen.getByLabelText("Your question"), "{Enter}");
    await userEvent.click(screen.getByRole("button", { name: "Search only" }));
    expect(api.askKnowledge).toHaveBeenCalledOnce();
    expect(api.searchKnowledge).not.toHaveBeenCalled();
  });

  // A browser takes the focus from a button that becomes disabled, which jsdom does not show: so these are never
  // disabled, they say that they are off and start nothing.
  it.each([
    {
      name: "Ask",
      waiting: "Answering…",
      heading: /^Answer to/,
      request: () => api.askKnowledge,
      result: (): unknown => answer(),
    },
    {
      name: "Search only",
      waiting: "Searching…",
      heading: /^Passages for/,
      request: () => api.searchKnowledge,
      result: (): unknown => ({ passages: [], waiting_for_reindex: 0 }),
    },
  ])("leaves the keyboard on $name while it waits, then takes it to the result", async (button) => {
    let finish: () => void = () => undefined;
    button.request().mockReturnValue(new Promise((resolve) => (finish = () => resolve(button.result()))));
    const user = userEvent.setup();
    await renderPanel();
    await user.type(screen.getByLabelText("Your question"), "When?");

    const pressed = screen.getByRole("button", { name: button.name });
    await user.click(pressed);
    expect(pressed).toHaveTextContent(button.waiting);
    expect(pressed).toHaveFocus();
    expect(pressed).toBeEnabled();
    expect(pressed).toHaveAttribute("aria-disabled", "true");
    // Pressed again, with the mouse and with each key that presses a button: nothing more is sent.
    await user.click(pressed);
    await user.keyboard("{Enter}");
    await user.keyboard(" ");
    expect(button.request()).toHaveBeenCalledOnce();
    expect(pressed).toHaveFocus();

    await act(async () => finish());
    expect(screen.getByRole("heading", { level: 3, name: button.heading })).toHaveFocus();
    expect(pressed).toHaveAttribute("aria-disabled", "false");
  });

  it("names both models' settings when an answer is refused for one, while search still works", async () => {
    // The API says the same of a key that either model's provider refuses.
    api.askKnowledge.mockRejectedValue(
      new ApiError(503, "NOT_CONFIGURED", "The language model refused the request.", null),
    );
    api.searchKnowledge.mockResolvedValue({ passages: [passage("Plan", "words")], waiting_for_reindex: 0 });
    await renderPanel();
    await ask("When?");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The language model refused the request.");
    for (const setting of [
      "LLM_MODE",
      "LLM_PROVIDER",
      "LLM_API_KEY",
      "LLM_MODEL",
      "LLM_EMBEDDING_PROVIDER",
    ]) {
      expect(alert).toHaveTextContent(setting);
    }
    await userEvent.click(screen.getByRole("button", { name: "Search only" }));
    expect(await screen.findByRole("heading", { name: "Plan" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("names the embedding settings when a search is refused for them", async () => {
    api.searchKnowledge.mockRejectedValue(
      new ApiError(503, "NOT_CONFIGURED", "The provider refused the key.", null),
    );
    await renderPanel();
    await userEvent.type(screen.getByLabelText("Your question"), "x");
    await userEvent.click(screen.getByRole("button", { name: "Search only" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("LLM_EMBEDDING_PROVIDER");
  });

  it("puts what the server says about the question beside it", async () => {
    api.askKnowledge.mockRejectedValue(rejected("question", "String should have at most 1000 characters"));
    await renderPanel();
    await ask("When?");
    expect(await screen.findByText("String should have at most 1000 characters")).toBeInTheDocument();
  });

  it("keeps the last answer and offers to try again when a question fails", async () => {
    api.askKnowledge
      .mockResolvedValueOnce(answer())
      .mockRejectedValueOnce(new ApiError(429, "RATE_LIMITED", "Too many.", null, { retryAfterSeconds: 30 }))
      .mockResolvedValue(answer({ text: "New [1].", citations: [] }));
    await renderPanel();
    await ask("First?");
    await screen.findByRole("heading", { name: "Answer to “First?”" });
    await userEvent.clear(screen.getByLabelText("Your question"));
    await ask("Second?");
    expect(await screen.findByRole("alert")).toHaveTextContent("Try again in about 30 seconds.");
    expect(screen.getByRole("heading", { name: "Answer to “First?”" })).toBeInTheDocument();
    expect(screen.queryByText(/^Answer ready/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Answer to “Second?”" })).toBeInTheDocument();
  });
});

describe("without a chat model", () => {
  beforeEach(() => {
    api.listKnowledgeDocuments.mockResolvedValue(listing([doc("d1", "Release plan")], { answers: false }));
    api.searchKnowledge.mockResolvedValue({
      passages: [passage("Release plan", "We ship on Friday.")],
      waiting_for_reindex: 0,
    });
  });

  it("offers the search alone and says what to set, before anything is asked", async () => {
    render(<KnowledgePanel />);
    await screen.findByRole("heading", { level: 2, name: "Search" });
    const notice = screen.getByRole("alert");
    expect(notice).toHaveTextContent("No language model is set up, so no question is answered.");
    for (const setting of ["LLM_MODE", "LLM_PROVIDER", "LLM_API_KEY", "LLM_MODEL"]) {
      expect(notice).toHaveTextContent(setting);
    }
    expect(screen.queryByRole("button", { name: "Ask" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Search only" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Ask" })).toBeNull();
  });

  it("searches on Enter, and asks nothing", async () => {
    render(<KnowledgePanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Search" }));
    expect(screen.getByText("Type what to search for.")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Search for"), "friday{Enter}");
    expect(api.searchKnowledge).toHaveBeenCalledWith(null, { query: "friday", limit: 8 });
    expect(await screen.findByRole("heading", { name: "Passages for “friday”" })).toBeInTheDocument();
    expect(api.askKnowledge).not.toHaveBeenCalled();
  });
});

describe("what a document, a page or a model wrote (R5)", () => {
  const hostile = '<img src="https://evil.example/p.png" onerror="x()"> <a href="javascript:x()">go</a>';

  it("is shown as text, in titles, passages, answers and labels", async () => {
    api.listKnowledgeDocuments.mockResolvedValue(listing([doc("d1", hostile)]));
    api.askKnowledge.mockResolvedValue(
      answer({
        text: `${hostile} [1]`,
        citations: [{ number: 1, passage: passage(hostile, hostile, hostile) }],
      }),
    );
    const { container } = await renderPanel();
    await userEvent.type(screen.getByLabelText("Your question"), "q{Enter}");
    await screen.findByRole("button", { name: /^Source \[1\]/ });
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector('a[href^="javascript:"]')).toBeNull();
    expect(container).toHaveTextContent('<img src="https://evil.example/p.png"');
  });

  it("goes into no address, attribute a report copies, or analytics event", async () => {
    const secret = "zebra-quartz-41";
    api.listKnowledgeDocuments.mockResolvedValue(listing([doc("d1", `${secret} title`)]));
    api.askKnowledge.mockResolvedValue(
      answer({
        text: `${secret} [1]`,
        citations: [{ number: 1, passage: passage(`${secret} title`, `${secret} text`) }],
      }),
    );
    api.searchKnowledge.mockResolvedValue({
      passages: [passage(`${secret} title`, `${secret} text`)],
      waiting_for_reindex: 0,
    });
    const before = window.location.href;
    const { container } = await renderPanel();
    await userEvent.type(screen.getByLabelText("Your question"), `${secret}{Enter}`);
    await userEvent.click(await screen.findByRole("button", { name: /^Source \[1\]/ }));
    await userEvent.click(screen.getByRole("button", { name: "Search only" }));
    await screen.findByRole("heading", { name: /^Passages for/ });
    const attributes = [...container.querySelectorAll("*")].flatMap((element) =>
      [...element.attributes]
        .filter(
          ({ name }) =>
            ["aria-label", "title", "name", "alt", "href", "id", "class"].includes(name) ||
            name.startsWith("data-"),
        )
        .map(({ value }) => value),
    );
    expect(attributes.join(" ")).not.toContain(secret);
    expect(window.location.href).toBe(before);
    expect(track).not.toHaveBeenCalled();
    for (const form of container.querySelectorAll("form")) {
      // A submit before React runs would put named fields into the address: none of these has a name.
      expect(form.querySelector("input:not([type=radio])[name], textarea[name], select[name]")).toBeNull();
    }
    await act(async () => undefined);
  });
});

describe("the day's tokens, which the page shows", () => {
  const Usage = ({ refresh }: { refresh: number }) => <p>Spent here: {refresh}</p>;
  const spent = () => screen.getByText(/^Spent here:/).textContent;
  const renderWithUsage = async (heading = "Ask") => {
    render(<KnowledgePanel Usage={Usage} />);
    await screen.findByRole("heading", { level: 2, name: heading });
  };
  const nothingFound = { passages: [], waiting_for_reindex: 0 };

  it("are read again once a question is answered, not while it waits", async () => {
    let finish: (value: Schemas["AnswerOut"]) => void = () => undefined;
    api.askKnowledge.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    await renderWithUsage();
    await ask("When?");
    expect(spent()).toBe("Spent here: 0");

    await act(async () => finish(answer()));
    expect(spent()).toBe("Spent here: 1");
  });

  it("are read again after a question that failed, and after a search, whether it failed or not", async () => {
    // A request that fails may have spent tokens before it did: the question is embedded before it is answered.
    const failed = new ApiError(502, "DEPENDENCY_UNAVAILABLE", "No usable answer.", null);
    api.askKnowledge.mockRejectedValue(failed);
    api.searchKnowledge.mockResolvedValueOnce(nothingFound).mockRejectedValue(failed);
    await renderWithUsage();
    await ask("When?");
    await screen.findByRole("alert");
    expect(spent()).toBe("Spent here: 1");

    await userEvent.click(screen.getByRole("button", { name: "Search only" }));
    await waitFor(() => expect(spent()).toBe("Spent here: 2"));
    await userEvent.click(screen.getByRole("button", { name: "Search only" }));
    await waitFor(() => expect(spent()).toBe("Spent here: 3"));
  });

  it("are not read again for a question that was never sent", async () => {
    await renderWithUsage();
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(screen.getByText("Type a question.")).toBeInTheDocument();
    expect(spent()).toBe("Spent here: 0");
  });

  it("are read again when a look finds a document embedded", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const working = doc("d1", "Notes", { status: "processing", passage_count: null, embedded_count: 0 });
      api.listKnowledgeDocuments.mockResolvedValue(listing([working]));
      api.getKnowledgeDocument.mockResolvedValueOnce(working).mockResolvedValue(doc("d1", "Notes"));
      await renderWithUsage();
      await act(() => vi.advanceTimersByTimeAsync(2_500));
      expect(spent()).toBe("Spent here: 0"); // still being worked on

      // One act() for each look: what a look finds is on the page only when its act() ends.
      await act(() => vi.advanceTimersByTimeAsync(3_000));
      expect(spent()).toBe("Spent here: 1");
      await act(() => vi.advanceTimersByTimeAsync(30_000));
      expect(spent()).toBe("Spent here: 1"); // once for each document
    } finally {
      vi.useRealTimers();
    }
  });

  it("stand after the documents, so that nothing moves when they arrive", async () => {
    await renderWithUsage();
    const documents = screen.getByRole("heading", { level: 2, name: "Documents" }).closest("section")!;
    const shown = screen.getByText(/^Spent here:/);
    expect(documents.compareDocumentPosition(shown)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("are shown where no chat model is set up: a search embeds its words", async () => {
    api.listKnowledgeDocuments.mockResolvedValue(listing([], { answers: false }));
    api.searchKnowledge.mockResolvedValue(nothingFound);
    await renderWithUsage("Search");
    await userEvent.type(screen.getByLabelText("Search for"), "ship{Enter}");
    await waitFor(() => expect(spent()).toBe("Spent here: 1"));
  });

  it("are not shown where the knowledge base is not set up", async () => {
    api.listKnowledgeDocuments.mockResolvedValue(listing([], { available: false }));
    render(<KnowledgePanel Usage={Usage} />);
    await screen.findByText("No documents yet");
    expect(screen.queryByText(/^Spent here:/)).toBeNull();
  });
});

describe("words written right to left (Hebrew, Arabic)", () => {
  const passageOf = () => passage("תוכנית", "אנחנו שולחים ביום שישי.");

  it("have their own direction: titles, the question, the answer, its sources and passages", async () => {
    api.listKnowledgeDocuments.mockResolvedValue(listing([doc("d1", "תוכנית")]));
    api.askKnowledge.mockResolvedValue(
      answer({ text: "ביום שישי [1].", citations: [{ number: 1, passage: passageOf() }] }),
    );
    api.searchKnowledge.mockResolvedValue({ passages: [passageOf()], waiting_for_reindex: 0 });
    await renderPanel();

    expect(await screen.findByRole("heading", { level: 3, name: "תוכנית" })).toHaveAttribute("dir", "auto");
    expect(screen.getByLabelText("Your question")).toHaveAttribute("dir", "auto");
    expect(screen.getByLabelText("Title")).toHaveAttribute("dir", "auto");
    expect(screen.getByLabelText("Text")).toHaveAttribute("dir", "auto");

    await ask("מתי?");
    const heading = await screen.findByRole("heading", { name: "Answer to “מתי?”" });
    expect(heading.querySelector("bdi")).toHaveTextContent("מתי?");
    const source = screen.getByRole("button", { name: "Source [1]: תוכנית" });
    expect(source.parentElement).toHaveAttribute("dir", "auto");
    // The number and its hidden English words do not decide a paragraph's direction.
    expect(source).toHaveAttribute("dir", "ltr");
    expect(screen.getByText("[1] תוכנית")).toHaveAttribute("dir", "auto");
    expect(screen.getByText("אנחנו שולחים ביום שישי.")).toHaveAttribute("dir", "auto");

    await userEvent.click(screen.getByRole("button", { name: "Search only" }));
    const found = await screen.findByRole("heading", { level: 4, name: "תוכנית" });
    expect(found).toHaveAttribute("dir", "auto");
    expect(screen.getByText("אנחנו שולחים ביום שישי.")).toHaveAttribute("dir", "auto");
  });

  it("keep a title apart from the English sentence about it, and in the list of files", async () => {
    api.createKnowledgeDocument.mockResolvedValue(created(doc("d2", "חדש.")));
    api.listFiles.mockResolvedValue(filePage([file("f1", "דוח.pdf")]));
    await renderPanel();
    await userEvent.type(screen.getByLabelText("Title"), "חדש.");
    await userEvent.type(screen.getByLabelText("Text"), "מילים");
    await userEvent.click(screen.getByRole("button", { name: "Add text" }));
    const said = await screen.findByText(line("Added “חדש.”. Its progress is shown under Documents."));
    expect(said.querySelector("bdi")).toHaveTextContent("חדש.");

    await userEvent.click(screen.getByRole("radio", { name: "A file" }));
    expect(await screen.findByRole("option", { name: "דוח.pdf" })).toHaveAttribute("dir", "auto");
  });
});
