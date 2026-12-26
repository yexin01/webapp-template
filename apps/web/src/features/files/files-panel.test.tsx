import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { FIRST_LOOK_MS } from "@/lib/api/use-processing-refresh";

import { formatBytes } from "./describe";
import { FilesPanel } from "./files-panel";
import { PROGRESS_EVERY_MS } from "./upload-area";
import { FakeXhr } from "./xhr.testing";

const api = vi.hoisted(() => ({
  listFiles: vi.fn(),
  createFile: vi.fn(),
  getFile: vi.fn(),
  completeFile: vi.fn(),
  downloadFile: vi.fn(),
  fileText: vi.fn(),
  deleteFile: vi.fn(),
  getOcr: vi.fn(), // pack:ocr
}));
const clerk = vi.hoisted(() => ({
  userId: "user_1",
  organization: null as { id: string; name: string } | null,
}));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/files" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: clerk.userId }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: clerk.organization, membership: null }),
}));

type FileOut = Schemas["FileOut"];

function fileOut(id: string, name: string, patch: Partial<FileOut> = {}): FileOut {
  return {
    id,
    name,
    media_type: "text/plain",
    size_bytes: 12_000,
    status: "ready",
    code: null,
    detected_type: "text/plain",
    characters: 40,
    organization_scoped: false,
    // A file still being read was added just now: the words for it depend on how long ago.
    created_at: patch.status === "processing" ? new Date().toISOString() : "2026-12-22T10:00:00Z",
    can_delete: true,
    ...patch,
  };
}

const mayAll = { create: true, delete: true };
const listing = (
  items: FileOut[],
  nextCursor: string | null = null,
  can: Schemas["FileCapabilities"] = mayAll,
): Schemas["FilePage"] => ({ items, next_cursor: nextCursor, can, available: true });

/** What the API answers to a declaration: the row, and where its bytes go. */
function declared(id: string, name: string, expiresInMs = 600_000): Schemas["CreatedFile"] {
  return {
    file: fileOut(id, name, { status: "pending", detected_type: null, characters: null }),
    upload: {
      method: "PUT",
      url: `http://localhost:3000/api/v1/file-store?token=${id}`,
      headers: { "Content-Type": "text/plain" },
      expires_at: new Date(Date.now() + expiresInMs).toISOString(),
    },
  };
}

const textFile = (name: string, content = "hello") =>
  new File([content], name, { type: "text/plain", lastModified: 1 });

/** A drop as a browser describes it: an item per file or folder. */
function dropped(...entries: (File | "folder")[]) {
  const items = entries.map((entry) => ({
    kind: "file",
    webkitGetAsEntry: () => ({ isDirectory: entry === "folder" }),
    getAsFile: () => (entry === "folder" ? new File([], "papers") : entry),
  }));
  return { items, files: entries.filter((entry) => entry !== "folder"), types: ["Files"] };
}

let rows = 0;
beforeEach(() => {
  rows = 0;
  clerk.userId = "user_1";
  clerk.organization = null;
  FakeXhr.sent = [];
  vi.stubGlobal("XMLHttpRequest", FakeXhr);
  api.listFiles.mockReset().mockResolvedValue(listing([]));
  api.createFile.mockReset().mockImplementation(async (_orgId: unknown, body: Schemas["NewFile"]) => {
    rows += 1;
    return declared(`new-${rows}`, body.name);
  });
  api.completeFile
    .mockReset()
    .mockImplementation(async (_orgId: unknown, id: string) =>
      fileOut(id, "a.txt", { status: "processing", characters: null }),
    );
  api.getFile.mockReset().mockImplementation(() => new Promise(() => undefined));
  api.downloadFile.mockReset();
  api.fileText.mockReset();
  api.deleteFile.mockReset().mockResolvedValue(undefined);
  api.getOcr.mockReset().mockResolvedValue({ enabled: false }); // pack:ocr
  vi.spyOn(window, "confirm").mockReturnValue(true);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function renderPanel() {
  const view = render(<FilesPanel />);
  await screen.findByRole("heading", { name: /files$/i, level: 2 });
  await waitFor(() => expect(screen.queryByText("Loading files…")).not.toBeInTheDocument());
  const input = () => view.container.querySelector<HTMLInputElement>('input[type="file"]')!;
  return { ...view, choose: (...files: File[]) => userEvent.upload(input(), files) };
}

const zone = () => screen.getByTestId("drop-zone");
const request = (index = 0) => FakeXhr.sent[index] as FakeXhr;
const sent = (count: number) => waitFor(() => expect(FakeXhr.sent).toHaveLength(count));
/** The row of an upload or a file, by its name. */
const row = (name: string) => screen.getByText(name).closest("li") as HTMLElement;
/** The live regions that are paragraphs or divs of their own, by what they say. */
const says = (text: string | RegExp) =>
  screen
    .getAllByRole("status")
    .find((region) =>
      typeof text === "string" ? region.textContent === text : text.test(region.textContent ?? ""),
    );
/** Whether leaving the page now would be asked about. */
const asksBeforeLeaving = () => !window.dispatchEvent(new Event("beforeunload", { cancelable: true }));

// pack:ocr:start
it("keeps the keyboard on the list's heading when Try again reads the scans' status again (FE-09)", async () => {
  api.getOcr.mockReset().mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", "req_1"));
  api.getOcr.mockReturnValue(new Promise(() => undefined));
  await renderPanel();

  await userEvent.click(await screen.findByRole("button", { name: "Try again" }));

  expect(screen.getByRole("heading", { level: 2, name: "Your files" })).toHaveFocus();
});
// pack:ocr:end

describe("the list of files (FILE-01, FILE-06, FILE-07)", () => {
  it("shows each file's size and state, and offers only what each allows", async () => {
    api.listFiles.mockResolvedValue(
      listing([
        fileOut("f1", "ready.txt"),
        fileOut("f2", "reading.pdf", { status: "processing" }),
        fileOut("f3", "half.txt", { status: "pending" }),
        fileOut("f4", "scan.pdf", { status: "unsupported", code: "no_text", size_bytes: 2_500_000 }),
        fileOut("f5", "gone.txt", { status: "failed", code: "object_missing", can_delete: false }),
      ]),
    );
    await renderPanel();
    const actions = (name: string) =>
      within(row(name))
        .queryAllByRole("button")
        .map((button) => button.textContent);

    expect(within(row("ready.txt")).getByText("12 kB")).toBeInTheDocument();
    expect(within(row("ready.txt")).getByText("Text ready")).toBeInTheDocument();
    expect(actions("ready.txt")).toEqual(["Show text", "Download", "Delete"]);
    expect(within(row("reading.pdf")).getByText("Reading its text…")).toBeInTheDocument();
    expect(actions("reading.pdf")).toEqual(["Download", "Delete"]);
    expect(within(row("half.txt")).getByText("Upload not finished")).toBeInTheDocument();
    expect(actions("half.txt")).toEqual(["Delete"]);
    expect(within(row("scan.pdf")).getByText("2.5 MB")).toBeInTheDocument();
    expect(
      within(row("scan.pdf")).getByText("No text: it holds no text (a scanned or empty document)"),
    ).toBeInTheDocument();
    expect(actions("scan.pdf")).toEqual(["Download", "Delete"]);
    expect(actions("gone.txt")).toEqual([]);
    expect(screen.getByRole("button", { name: "Delete ready.txt" })).toBeInTheDocument();
  });

  it("does not say of every encrypted file that it has a password: a book with DRM has none", async () => {
    api.listFiles.mockResolvedValue(
      listing([fileOut("f1", "novel.epub", { status: "unsupported", code: "encrypted" })]),
    );
    await renderPanel();

    expect(within(row("novel.epub")).getByText("No text: it is encrypted or protected")).toBeInTheDocument();
  });

  it("names a file as text, never as markup", async () => {
    const name = '<img src=x onerror="alert(1)">.txt';
    api.listFiles.mockResolvedValue(listing([fileOut("f1", name)]));
    const { container } = await renderPanel();
    expect(screen.getByText(name)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
    // Error reports copy these attributes: no file name may be in one.
    for (const attribute of ["aria-label", "title", "alt", "name"]) {
      for (const element of container.querySelectorAll(`[${attribute}]`)) {
        expect(element.getAttribute(attribute)).not.toContain(".txt");
      }
    }
  });

  it("asks for the active organization's files, and names them as its own", async () => {
    clerk.organization = { id: "org_1", name: "Acme" };
    await renderPanel();
    expect(api.listFiles).toHaveBeenCalledWith("org_1", null, expect.anything());
    expect(screen.getByRole("heading", { name: "Organization files" })).toBeInTheDocument();
  });

  it("offers no upload and no delete to who may do neither", async () => {
    api.listFiles.mockResolvedValue(
      listing([fileOut("f1", "a.txt", { can_delete: false })], null, { create: false, delete: false }),
    );
    await renderPanel();
    expect(screen.queryByRole("button", { name: "Choose files" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Delete/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Download a.txt" })).toBeInTheDocument();
  });

  it("loads the next page", async () => {
    api.listFiles.mockImplementation(async (_orgId: unknown, cursor: string | null) =>
      cursor ? listing([fileOut("f2", "second.txt")]) : listing([fileOut("f1", "first.txt")], "c2"),
    );
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("second.txt")).toBeInTheDocument();
    expect(api.listFiles).toHaveBeenLastCalledWith(null, "c2", expect.anything());
    expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
  });

  it("moves the keyboard to the first file of a further page, also one with no Delete", async () => {
    const theirs = (id: string, name: string) => fileOut(id, name, { can_delete: false });
    const member = { create: true, delete: false };
    api.listFiles.mockImplementation(async (_orgId: unknown, cursor: string | null) =>
      cursor
        ? listing([theirs("f2", "second.txt")], null, member)
        : listing([theirs("f1", "first.txt")], "c2", member),
    );
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    await screen.findByText("second.txt");
    await waitFor(() => expect(row("second.txt")).toHaveFocus());
  });

  it("says that there are none", async () => {
    await renderPanel();
    expect(screen.getByText("No files yet")).toBeInTheDocument();
    expect(screen.getByText("Add your first file above.")).toBeInTheDocument();
  });
});

describe("uploading (FILE-02, FILE-03)", () => {
  it("declares, sends the bytes with progress, completes, and lists the file first", async () => {
    api.listFiles.mockResolvedValue(listing([fileOut("f0", "old.txt")]));
    const { choose } = await renderPanel();
    await choose(textFile("a.txt"));
    await sent(1);
    expect(api.createFile).toHaveBeenCalledWith(
      null,
      { name: "a.txt", media_type: "text/plain", size_bytes: 5 },
      expect.any(String),
    );
    expect(request().url).toBe("http://localhost:3000/api/v1/file-store?token=new-1");
    expect(request().headers).toEqual({ "Content-Type": "text/plain" });
    expect(says("Uploading 1 file.")).toBeDefined();

    act(() => request().progress(3));
    expect(within(row("a.txt")).getByText("60%")).toBeInTheDocument();
    expect(within(row("a.txt")).getByRole("progressbar", { name: "a.txt" })).toHaveAttribute("value", "3");

    act(() => request().respond(200));
    await screen.findByText("Uploaded “a.txt”.");
    expect(api.completeFile).toHaveBeenCalledWith(null, "new-1");
    expect(screen.getByText("Reading its text…")).toBeInTheDocument();
    const names = screen.getAllByRole("listitem").map((item) => item.firstElementChild?.textContent);
    expect(names).toEqual(["a.txt", "old.txt"]);
  });

  it("refuses a file that is too large before anything of it is sent", async () => {
    api.createFile.mockRejectedValue(
      new ApiError(400, "INVALID_REQUEST", "A file is at most 20,000,000 bytes.", "req_1"),
    );
    const { choose } = await renderPanel();
    await choose(textFile("big.txt"));
    expect(await screen.findByRole("alert")).toHaveTextContent("A file is at most 20,000,000 bytes.");
    expect(FakeXhr.sent).toHaveLength(0);
    expect(api.completeFile).not.toHaveBeenCalled();
    expect(asksBeforeLeaving()).toBe(false);
  });

  it("says for each file what the API refused it for", async () => {
    api.createFile.mockImplementation(async (_orgId: unknown, body: Schemas["NewFile"]) => {
      if (body.name === "a.txt") return declared("new-1", "a.txt");
      throw new ApiError(409, "CONFLICT", "At most 50 uploads can be under way at once.", null);
    });
    const { choose } = await renderPanel();
    await choose(textFile("a.txt"), textFile("b.txt"));
    await sent(1);
    // With its name, for who hears the message and does not see which row it is in.
    expect(await within(row("b.txt")).findByRole("alert")).toHaveTextContent(
      "b.txt: At most 50 uploads can be under way at once.",
    );
    expect(within(row("a.txt")).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("has the way to sign in beside a file refused because the session ended", async () => {
    api.createFile.mockRejectedValue(
      new ApiError(401, "UNAUTHENTICATED", "Authentication is required.", "req_1"),
    );
    const { choose } = await renderPanel();
    await choose(textFile("a.txt"));
    const refusal = await within(row("a.txt")).findByRole("alert");
    expect(refusal).toHaveTextContent("a.txt: Sign in again to continue.");
    expect(within(refusal).getByRole("link", { name: "Sign in" })).toHaveAttribute(
      "href",
      "/sign-in?redirect_url=%2Ffiles",
    );
  });

  it("says that uploading is turned off", async () => {
    api.createFile.mockRejectedValue(new ApiError(503, "NOT_CONFIGURED", "Not configured.", "req_1"));
    const { choose } = await renderPanel();
    await choose(textFile("a.txt"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Uploading is turned off");
  });

  it("does not take the same file twice", async () => {
    const { choose } = await renderPanel();
    await choose(textFile("a.txt"));
    await sent(1);
    await choose(textFile("a.txt"));
    expect(says("“a.txt” is already being uploaded.")).toBeDefined();
    expect(api.createFile).toHaveBeenCalledOnce();
    // One row: the message above names the file too.
    expect(screen.getAllByText("a.txt", { selector: "li > span" })).toHaveLength(1);
  });

  it("takes the files of a drop, and says that a folder in it cannot be uploaded", async () => {
    await renderPanel();
    fireEvent.drop(zone(), { dataTransfer: dropped("folder", textFile("a.txt")) });
    expect(says("A folder cannot be uploaded: choose the files in it instead.")).toBeDefined();
    await sent(1);
    expect(api.createFile).toHaveBeenCalledOnce();
    expect(screen.queryByText("papers")).not.toBeInTheDocument();
  });

  it.each([
    ["a folder alone", dropped("folder"), /A folder cannot be uploaded/],
    ["text or a link", { items: [], files: [], types: ["text/plain"] }, /Nothing to upload/],
    ["a browser's drop of nothing", { items: [], files: [], types: [] }, /Nothing to upload/],
  ])("sends nothing for a drop of %s, and says so", async (_case, dataTransfer, message) => {
    await renderPanel();
    fireEvent.drop(zone(), { dataTransfer });
    expect(says(message)).toBeDefined();
    expect(api.createFile).not.toHaveBeenCalled();
  });

  it("keeps a file dropped beside the zone from being opened in the page's place", async () => {
    await renderPanel();
    const over = (target: Element, types: string[]) =>
      fireEvent.dragOver(target, { dataTransfer: { types } });
    // fireEvent answers false when the default action was prevented.
    expect(over(document.body, ["Files"])).toBe(false);
    expect(fireEvent.drop(document.body, { dataTransfer: { types: ["Files"] } })).toBe(false);
    expect(over(document.body, ["text/plain"])).toBe(true);
  });

  it("keeps an upload whose connection was lost in the middle, to retry it", async () => {
    const { choose } = await renderPanel();
    await choose(textFile("a.txt"));
    await sent(1);
    act(() => request().progress(2));
    act(() => request().lose());
    const alert = await within(row("a.txt")).findByRole("alert");
    expect(alert).toHaveTextContent("The connection to the file store was lost.");

    const retry = screen.getByRole("button", { name: "Retry a.txt" });
    await userEvent.click(retry);
    await sent(2);
    // The same address, still good: nothing is declared again.
    expect(api.createFile).toHaveBeenCalledOnce();
    expect(request(1).url).toBe(request(0).url);
    // Retry goes away with the failure: focus goes to Cancel, not to the page.
    expect(screen.getByRole("button", { name: "Cancel a.txt" })).toHaveFocus();
    act(() => request(1).respond(200));
    await screen.findByText("Uploaded “a.txt”.");
  });

  it("asks for a new address when the one it got had expired before the upload began", async () => {
    api.createFile
      .mockResolvedValueOnce(declared("old-1", "a.txt", -1000))
      .mockResolvedValueOnce(declared("new-1", "a.txt"));
    const { choose } = await renderPanel();
    await choose(textFile("a.txt"));
    await sent(1);
    expect(request().url).toContain("token=new-1");
    expect(api.deleteFile).toHaveBeenCalledWith(null, "old-1");
  });

  it("cancels an upload, deletes its row, and leaves focus on the page's controls", async () => {
    const { choose } = await renderPanel();
    await choose(textFile("a.txt"));
    await sent(1);
    await userEvent.click(screen.getByRole("button", { name: "Cancel a.txt" }));
    expect(request().aborted).toBe(true);
    await waitFor(() => expect(api.deleteFile).toHaveBeenCalledWith(null, "new-1"));
    expect(screen.queryByText("a.txt")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Choose files" })).toHaveFocus();
    expect(api.completeFile).not.toHaveBeenCalled();
  });

  it("offers no retry for a file the API will never take", async () => {
    api.createFile.mockRejectedValue(new ApiError(400, "INVALID_REQUEST", "The file is too large.", null));
    const { choose } = await renderPanel();
    await choose(textFile("a.txt"));
    await within(row("a.txt")).findByRole("alert");
    expect(screen.queryByRole("button", { name: "Retry a.txt" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove a.txt" })).toBeInTheDocument();
  });

  it("offers to retry everything once two or more uploads can be tried again", async () => {
    api.createFile.mockRejectedValue(new ApiError(429, "RATE_LIMITED", "Too many uploads.", null));
    const { choose } = await renderPanel();
    await choose(textFile("a.txt"));
    await within(row("a.txt")).findByRole("alert");
    expect(screen.queryByRole("button", { name: "Retry all" })).not.toBeInTheDocument();
    await choose(textFile("b.txt"));
    const all = await screen.findByRole("button", { name: "Retry all" });
    api.createFile.mockImplementation(async (_orgId: unknown, body: Schemas["NewFile"]) =>
      declared(`id-of-${body.name}`, body.name),
    );
    await userEvent.click(all);
    await sent(2);
    expect(screen.queryByRole("button", { name: "Retry all" })).not.toBeInTheDocument();
    // The button is gone, so the first of the retried rows takes the keyboard.
    expect(screen.getByRole("button", { name: "Cancel a.txt" })).toHaveFocus();
  });

  it("keeps the keyboard's place when a dropped file leaves only one upload to try again", async () => {
    api.createFile.mockRejectedValue(new ApiError(429, "RATE_LIMITED", "Too many uploads.", null));
    const { choose } = await renderPanel();
    await choose(textFile("a.txt"), textFile("b.txt"));
    const all = await screen.findByRole("button", { name: "Retry all" });
    // The one dropped again starts over and stays under way, so one failure is left.
    api.createFile.mockImplementation(() => new Promise(() => undefined));
    all.focus();
    fireEvent.drop(zone(), { dataTransfer: dropped(textFile("a.txt")) });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Retry all" })).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Retry b.txt" })).toHaveFocus();
  });

  it("says a second upload of one name differently, so that it is read too", async () => {
    const { choose } = await renderPanel();
    await choose(textFile("a.txt", "one"));
    await sent(1);
    await act(async () => request(0).respond(200));
    await screen.findByText("Uploaded “a.txt”.");
    await choose(textFile("a.txt", "another"));
    await sent(2);
    await act(async () => request(1).respond(200));
    await screen.findByText("Uploaded “a.txt” (2 times now).");
  });

  /** An upload whose bytes are in the store and whose completion got no answer, then removed. */
  async function removeAfterAFailedCompletion() {
    api.completeFile.mockRejectedValue(new ApiError(0, "NETWORK_ERROR", "No answer.", null));
    const { choose } = await renderPanel();
    await choose(textFile("a.txt"));
    await sent(1);
    await act(async () => request().respond(200));
    await within(row("a.txt")).findByRole("alert");
    expect(screen.queryByRole("button", { name: "Delete a.txt" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Remove a.txt" }));
  }

  it("lists the file that a removed upload may have left behind, and says so", async () => {
    api.getFile.mockResolvedValue(fileOut("new-1", "a.txt"));
    await removeAfterAFailedCompletion();
    expect(await screen.findByRole("button", { name: "Show text a.txt" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete a.txt" })).toBeInTheDocument();
    expect(api.getFile).toHaveBeenCalledWith(null, "new-1");
    expect(api.deleteFile).not.toHaveBeenCalled();
    expect(says(/“a\.txt”.*may already have it/)).toBeDefined();
  });

  it("lists it as it was declared when it cannot be looked up, so that it can be deleted", async () => {
    api.getFile.mockRejectedValue(new ApiError(0, "NETWORK_ERROR", "No answer.", null));
    await removeAfterAFailedCompletion();
    expect(await screen.findByRole("button", { name: "Delete a.txt" })).toBeInTheDocument();
    expect(within(row("a.txt")).getByText("Upload not finished")).toBeInTheDocument();
  });

  it("lists nothing when there is no such file", async () => {
    api.getFile.mockRejectedValue(new ApiError(404, "NOT_FOUND", "Not found.", null));
    await removeAfterAFailedCompletion();
    await waitFor(() => expect(api.getFile).toHaveBeenCalledOnce());
    expect(screen.queryByText("a.txt")).not.toBeInTheDocument();
    expect(screen.getByText("No files yet")).toBeInTheDocument();
  });

  it("does not repeat an old percentage when a failed upload is tried again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { choose } = await renderPanel();
    await choose(textFile("a.txt", "x".repeat(100)));
    await sent(1);
    act(() => request().progress(40));
    await act(() => vi.advanceTimersByTimeAsync(PROGRESS_EVERY_MS));
    expect(says("Uploading 1 file: 40% done.")).toBeDefined();
    act(() => request().lose());
    await userEvent.click(await screen.findByRole("button", { name: "Retry a.txt" }));
    await sent(2);
    expect(says(/40% done/)).toBeUndefined();
  });

  it("tells a screen reader how far the uploads are, every few seconds at most", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { choose } = await renderPanel();
    await choose(textFile("a.txt", "x".repeat(100)));
    await sent(1);
    const heard = new Set<string>();
    const progressRegion = () => says(/^Uploading 1 file/)?.textContent ?? "";
    // Ten reports in the first few seconds say nothing new.
    for (let step = 1; step <= 10; step += 1) {
      act(() => request().progress(step * 4));
      heard.add(progressRegion());
    }
    expect([...heard]).toEqual(["Uploading 1 file."]);
    await act(() => vi.advanceTimersByTimeAsync(PROGRESS_EVERY_MS));
    expect(progressRegion()).toBe("Uploading 1 file: 40% done.");
    act(() => request().progress(90));
    expect(progressRegion()).toBe("Uploading 1 file: 40% done.");
    await act(() => vi.advanceTimersByTimeAsync(PROGRESS_EVERY_MS));
    expect(progressRegion()).toBe("Uploading 1 file: 90% done.");
    // The bar is not a live region: it changes as the bytes go.
    expect(screen.getByRole("progressbar")).not.toHaveAttribute("aria-live");
  });
});

describe("leaving the page during an upload (FILE-03)", () => {
  it("asks before a reload or a close, and only while something is being uploaded", async () => {
    const { choose } = await renderPanel();
    expect(asksBeforeLeaving()).toBe(false);
    await choose(textFile("a.txt"));
    await sent(1);
    expect(asksBeforeLeaving()).toBe(true);
    expect(screen.getByText("Keep this page open until your uploads finish.")).toBeInTheDocument();
    act(() => request().respond(200));
    await screen.findByText("Uploaded “a.txt”.");
    expect(asksBeforeLeaving()).toBe(false);
  });

  it("asks before a link to another page of the app, and stays when told to", async () => {
    const elsewhere = document.createElement("a");
    elsewhere.href = "/dashboard";
    document.body.append(elsewhere);
    // What the link's own handler finds, as Next's Link reads it; jsdom cannot navigate, so none does.
    let stopped = false;
    elsewhere.addEventListener("click", (event) => {
      stopped = event.defaultPrevented;
      event.preventDefault();
    });
    const followed = (init?: MouseEventInit) => {
      fireEvent.click(elsewhere, init);
      return !stopped;
    };
    const { choose } = await renderPanel();
    expect(followed()).toBe(true);
    await choose(textFile("a.txt"));
    await sent(1);

    vi.mocked(window.confirm).mockReturnValue(false);
    expect(followed()).toBe(false);
    expect(window.confirm).toHaveBeenLastCalledWith(
      "Your uploads are not finished and would be lost. Leave this page?",
    );
    vi.mocked(window.confirm).mockReturnValue(true);
    expect(followed()).toBe(true);
    // A new tab or a download leaves this page as it is.
    vi.mocked(window.confirm).mockClear();
    followed({ metaKey: true });
    elsewhere.target = "_blank";
    followed();
    elsewhere.target = "";
    elsewhere.download = "x";
    followed();
    expect(window.confirm).not.toHaveBeenCalled();
    elsewhere.remove();
  });

  it.each([
    ["organization", () => (clerk.organization = { id: "org_2", name: "Two" }), "org_2"],
    ["user", () => (clerk.userId = "user_2"), null],
  ])("stops the uploads and shows no name of theirs after a switch of %s", async (_of, change, orgId) => {
    const { choose, rerender } = await renderPanel();
    await choose(textFile("payroll-a.txt"), textFile("payroll-b.txt"), textFile("payroll-c.txt", ""));
    await sent(2);
    expect(screen.getByText(/payroll-c.txt/)).toBeInTheDocument();
    change();
    rerender(<FilesPanel />);
    expect(FakeXhr.sent.map((each) => each.aborted)).toEqual([true, true]);
    await waitFor(() => expect(api.listFiles).toHaveBeenCalledTimes(2));
    expect(api.listFiles).toHaveBeenLastCalledWith(orgId, null, expect.anything());
    // Neither the rows nor what was said about a file that was not added.
    expect(screen.queryByText(/payroll/)).not.toBeInTheDocument();
    await act(async () => request().respond(200));
    expect(api.completeFile).not.toHaveBeenCalled();
    expect(api.deleteFile).not.toHaveBeenCalled();
  });

  it("stops the uploads once the page is gone, and asks the API for nothing more", async () => {
    const { choose, unmount } = await renderPanel();
    await choose(textFile("a.txt"), textFile("b.txt"), textFile("c.txt"), textFile("d.txt"));
    await sent(3);
    unmount();
    expect(FakeXhr.sent.map((each) => each.aborted)).toEqual([true, true, true]);
    // Whatever the store says now.
    await act(async () => request().respond(200));
    expect(api.createFile).toHaveBeenCalledTimes(3);
    expect(api.completeFile).not.toHaveBeenCalled();
    expect(api.deleteFile).not.toHaveBeenCalled();
    expect(asksBeforeLeaving()).toBe(false);
  });
});

describe("a file being read (FILE-04)", () => {
  const reading = fileOut("f1", "a.pdf", { status: "processing", characters: null });
  const setVisibility = (state: "hidden" | "visible") => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
  };
  afterEach(() => {
    Reflect.deleteProperty(document, "visibilityState");
  });

  it("is looked at again until its text is there, and the result is announced", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.listFiles.mockResolvedValue(listing([reading]));
    api.getFile.mockResolvedValueOnce(reading).mockResolvedValue(fileOut("f1", "a.pdf"));
    await renderPanel();
    expect(api.getFile).not.toHaveBeenCalled();
    await act(() => vi.advanceTimersByTimeAsync(FIRST_LOOK_MS));
    expect(api.getFile).toHaveBeenCalledOnce();
    await act(() => vi.advanceTimersByTimeAsync(FIRST_LOOK_MS * 1.5));
    expect(screen.getByText("Text ready")).toBeInTheDocument();
    expect(says("“a.pdf”: Text ready.")).toBeDefined();
    // Nothing is being read any more: nothing more is asked.
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(api.getFile).toHaveBeenCalledTimes(2);
    expect(api.listFiles).toHaveBeenCalledOnce();
  });

  it("says, ten minutes after it was added, that it takes longer than usual and needs nothing done", async () => {
    const later =
      "Reading its text is taking longer than usual. It is tried again by itself: nothing has to be done.";
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2026-12-22T10:09:55Z"));
    const added = (id: string, name: string, at: string) => ({ ...reading, id, name, created_at: at });
    const files = [
      added("f1", "a.pdf", "2026-12-22T10:00:00Z"),
      added("f2", "old.pdf", "2026-12-22T09:00:00Z"),
    ];
    api.listFiles.mockResolvedValue(listing(files));
    api.getFile.mockImplementation(async (_org: string | null, id: string) => ({
      ...files.find((file) => file.id === id)!,
    }));
    await renderPanel();
    expect(within(row("a.pdf")).getByText("Reading its text…")).toBeInTheDocument();
    expect(within(row("old.pdf")).getByText(later)).toBeInTheDocument();
    // The words change at the next look: the page asks no more than it did.
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(within(row("a.pdf")).getByText(later)).toBeInTheDocument();
  });

  it("is not looked at while the tab is hidden, and at once when it is seen again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.listFiles.mockResolvedValue(listing([reading]));
    api.getFile.mockResolvedValue(reading);
    await renderPanel();
    setVisibility("hidden");
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(api.getFile).not.toHaveBeenCalled();
    setVisibility("visible");
    await waitFor(() => expect(api.getFile).toHaveBeenCalledOnce());
  });

  it("asks once for each when all are read by the next look, and says it in one sentence", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const names: Record<string, string> = { f1: "a.pdf", f2: "b.pdf", f3: "c.pdf" };
    const signals: AbortSignal[] = [];
    api.listFiles.mockResolvedValue(
      listing(Object.entries(names).map(([id, name]) => ({ ...reading, id, name }))),
    );
    // The answers arrive one after another, so that the set of files being read shrinks during the look.
    api.getFile.mockImplementation((_org: string | null, id: string, { signal }: { signal: AbortSignal }) => {
      signals.push(signal);
      const found =
        id === "f3"
          ? fileOut(id, "c.pdf", { status: "unsupported", code: "no_text" })
          : fileOut(id, names[id]!);
      return new Promise((resolve) => setTimeout(() => resolve(found), 40 * Number(id.slice(1))));
    });
    await renderPanel();
    await act(() => vi.advanceTimersByTimeAsync(FIRST_LOOK_MS + 500));

    expect(says("2 files are ready, 1 has no text.")).toBeDefined();
    expect(signals.map((signal) => signal.aborted)).toEqual([false, false, false]);
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(api.getFile).toHaveBeenCalledTimes(3);
  });

  it("leaves the list when it is gone", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.listFiles.mockResolvedValue(listing([reading]));
    api.getFile.mockRejectedValue(new ApiError(404, "NOT_FOUND", "Not found.", null));
    await renderPanel();
    await act(() => vi.advanceTimersByTimeAsync(FIRST_LOOK_MS));
    expect(screen.queryByText("a.pdf")).not.toBeInTheDocument();
    expect(screen.getByText("No files yet")).toBeInTheDocument();
  });
});

describe("a file's text (FILE-05)", () => {
  const part = (position: number, label: string, text: string) => ({ position, label, text });

  it("opens in a panel of its own, as text, page by page, and closes back to its button", async () => {
    api.listFiles.mockResolvedValue(listing([fileOut("f1", "a.txt")]));
    api.fileText.mockImplementation(async (_orgId: unknown, _id: string, cursor: string | null) =>
      cursor
        ? { items: [part(1, "Page 2", "the second part")], next_cursor: null }
        : { items: [part(0, "Page 1", "<script>alert(1)</script>")], next_cursor: "c2" },
    );
    const { container } = await renderPanel();
    const open = screen.getByRole("button", { name: "Show text a.txt" });
    await userEvent.click(open);
    const heading = await screen.findByRole("heading", { name: "Text of “a.txt”" });
    expect(heading).toHaveFocus();
    expect(await screen.findByText("<script>alert(1)</script>")).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
    expect(screen.getByRole("heading", { name: "Page 1", level: 3 })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Load more text" }));
    expect(await screen.findByText("the second part")).toBeInTheDocument();
    expect(api.fileText).toHaveBeenLastCalledWith(null, "f1", "c2", expect.anything());
    expect(screen.queryByRole("button", { name: "Load more text" })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Close text" }));
    expect(screen.queryByRole("heading", { name: "Text of “a.txt”" })).not.toBeInTheDocument();
    expect(open).toHaveFocus();
  });

  it("says why it could not be read, and tries again", async () => {
    api.listFiles.mockResolvedValue(listing([fileOut("f1", "a.txt")]));
    api.fileText
      .mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", "req_1"))
      .mockResolvedValue({ items: [part(0, "", "hello")], next_cursor: null });
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Show text a.txt" }));
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("hello")).toBeInTheDocument();
  });

  /** A text of two parts whose second one fails as given, then arrives. */
  async function openWithSecondPage(...failures: ApiError[]) {
    api.listFiles.mockResolvedValue(listing([fileOut("f1", "a.txt")]));
    const toFail = [...failures];
    api.fileText.mockImplementation(async (_orgId: unknown, _id: string, cursor: string | null) => {
      if (!cursor) return { items: [part(0, "", "the first part")], next_cursor: "c2" };
      const failure = toFail.shift();
      if (failure) throw failure;
      return { items: [part(1, "", "the second part")], next_cursor: null };
    });
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Show text a.txt" }));
    await screen.findByText("the first part");
    await userEvent.click(screen.getByRole("button", { name: "Load more text" }));
  }
  const down = () => new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", "req_1");

  it("keeps the keyboard's place when a further part fails to load, and when Try again brings it", async () => {
    await openWithSecondPage(down(), down());
    const more = screen.getByRole("button", { name: "Load more text" });
    await screen.findByRole("alert");
    expect(more).toHaveFocus();
    // It fails again: the button that was used goes with its message, so Load more takes its place.
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByRole("alert");
    await waitFor(() => expect(more).toHaveFocus());
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByText("the second part");
    await waitFor(() => expect(screen.getByText("the second part").closest("[tabindex]")).toHaveFocus());
  });

  it("goes to the message's Try again when the place to go on from is refused", async () => {
    await openWithSecondPage(new ApiError(400, "INVALID_REQUEST", "Invalid cursor.", null));
    await screen.findByRole("alert");
    expect(screen.queryByRole("button", { name: "Load more text" })).not.toBeInTheDocument();
    const again = screen.getByRole("button", { name: "Try again" });
    await waitFor(() => expect(again).toHaveFocus());
    await userEvent.click(again);
    expect(screen.getByRole("heading", { name: "Text of “a.txt”" })).toHaveFocus();
  });

  it("takes the reader back to the text when its button is used again", async () => {
    api.listFiles.mockResolvedValue(listing([fileOut("f1", "a.txt")]));
    api.fileText.mockResolvedValue({ items: [part(0, "", "hello")], next_cursor: null });
    await renderPanel();
    const open = screen.getByRole("button", { name: "Show text a.txt" });
    await userEvent.click(open);
    const heading = await screen.findByRole("heading", { name: "Text of “a.txt”" });
    await userEvent.click(open);
    expect(heading).toHaveFocus();
    expect(api.fileText).toHaveBeenCalledOnce();
  });

  it("closes once its file is deleted", async () => {
    api.listFiles.mockResolvedValue(listing([fileOut("f1", "a.txt")]));
    api.fileText.mockResolvedValue({ items: [part(0, "", "hello")], next_cursor: null });
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Show text a.txt" }));
    await screen.findByText("hello");
    await userEvent.click(screen.getByRole("button", { name: "Delete a.txt" }));
    await screen.findByText("Deleted “a.txt”.");
    expect(screen.queryByText("hello")).not.toBeInTheDocument();
  });
});

describe("download and delete (FILE-07)", () => {
  it("follows a link that downloads, and the page does not ask about leaving for it", async () => {
    api.listFiles.mockResolvedValue(listing([fileOut("f1", "a.txt")]));
    const url = "https://bucket.example.com/files/1?X-Amz-Signature=abc";
    api.downloadFile.mockResolvedValue({ url, expires_at: "2026-12-22T12:00:00Z" });
    const links: { href: string; download: string; rel: string; asked: boolean }[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      const { href, download, rel } = this;
      links.push({ href, download, rel, asked: asksBeforeLeaving() });
    });
    const open = vi.spyOn(window, "open");
    const { choose, container } = await renderPanel();
    // While another file is being uploaded.
    await choose(textFile("b.txt"));
    await sent(1);
    await userEvent.click(screen.getByRole("button", { name: "Download a.txt" }));
    await waitFor(() => expect(links).toHaveLength(1));
    expect(links[0]).toEqual({
      href: url,
      download: "a.txt",
      rel: "noopener noreferrer nofollow",
      asked: false,
    });
    expect(asksBeforeLeaving()).toBe(true);
    // Never opened in this page: no window, no frame, and the link is not left behind.
    expect(open).not.toHaveBeenCalled();
    expect(container.querySelector("iframe, embed, object")).toBeNull();
    expect(document.querySelector("a[download]")).toBeNull();
  });

  it.each([
    ["the page was left", (view: Awaited<ReturnType<typeof renderPanel>>) => view.unmount()],
    [
      "another workspace was chosen",
      (view: Awaited<ReturnType<typeof renderPanel>>) => {
        clerk.organization = { id: "org_2", name: "Two" };
        view.rerender(<FilesPanel />);
      },
    ],
    [
      "the user signed out",
      (view: Awaited<ReturnType<typeof renderPanel>>) => {
        clerk.userId = "";
        view.rerender(<FilesPanel />);
      },
    ],
  ])("starts no download whose address arrives after %s", async (_when, leave) => {
    api.listFiles.mockResolvedValue(listing([fileOut("f1", "a.txt")]));
    let arrive: (link: Schemas["DownloadLink"]) => void = () => undefined;
    api.downloadFile.mockReturnValue(new Promise((resolve) => (arrive = resolve)));
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click");
    const view = await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Download a.txt" }));

    leave(view);
    await act(async () =>
      arrive({ url: "https://bucket.example.com/1", expires_at: "2026-12-22T12:00:00Z" }),
    );
    expect(click).not.toHaveBeenCalled();
  });

  it("follows no address that is not a web one", async () => {
    api.listFiles.mockResolvedValue(listing([fileOut("f1", "a.txt")]));
    api.downloadFile.mockResolvedValue({ url: "javascript:alert(1)", expires_at: "2026-12-22T12:00:00Z" });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click");
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Download a.txt" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(click).not.toHaveBeenCalled();
  });

  it("deletes after a confirmation, and not without one", async () => {
    api.listFiles.mockResolvedValue(listing([fileOut("f1", "a.txt"), fileOut("f2", "b.txt")]));
    await renderPanel();
    vi.mocked(window.confirm).mockReturnValue(false);
    await userEvent.click(screen.getByRole("button", { name: "Delete a.txt" }));
    const added = new Date("2026-12-22T10:00:00Z").toLocaleString();
    expect(window.confirm).toHaveBeenCalledWith(
      `Delete “a.txt” (12 kB, added ${added})? This cannot be undone.`,
    );
    expect(api.deleteFile).not.toHaveBeenCalled();

    vi.mocked(window.confirm).mockReturnValue(true);
    await userEvent.click(screen.getByRole("button", { name: "Delete a.txt" }));
    await screen.findByText("Deleted “a.txt”.");
    expect(api.deleteFile).toHaveBeenCalledWith(null, "f1");
    expect(screen.queryByText("a.txt")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete b.txt" })).toHaveFocus();
  });

  it("tells two files of one name apart, by their size on the buttons and in the question", async () => {
    api.listFiles.mockResolvedValue(
      listing([fileOut("f1", "a.txt"), fileOut("f2", "a.txt", { size_bytes: 2_500_000 })]),
    );
    await renderPanel();
    const buttons = screen.getAllByRole("button", { name: "Delete a.txt" });
    expect(buttons[0]).toHaveAccessibleDescription("12 kB");
    expect(buttons[1]).toHaveAccessibleDescription("2.5 MB");
    vi.mocked(window.confirm).mockReturnValue(false);
    await userEvent.click(buttons[1]!);
    expect(window.confirm).toHaveBeenLastCalledWith(expect.stringContaining("(2.5 MB, added "));
  });
});

describe("a deployment with no file store (FILES_MODE=disabled)", () => {
  const off = (items: FileOut[]) => ({ ...listing(items), available: false });
  const words =
    "Files are turned off, so nothing can be uploaded or downloaded. Whoever runs this app sets FILES_MODE to " +
    "mock, or to sandbox or live with FILES_S3_ENDPOINT, FILES_S3_BUCKET, FILES_S3_ACCESS_KEY_ID and " +
    "FILES_S3_SECRET_ACCESS_KEY.";
  const notice = () => screen.getByText((_, node) => node?.tagName === "P" && node.textContent === words);

  it("says so where files would be added, and offers no upload", async () => {
    api.listFiles.mockResolvedValue(off([]));
    const { container } = await renderPanel();
    expect(notice()).toBeInTheDocument();
    expect(container.querySelector('input[type="file"]')).toBeNull();
    expect(screen.queryByTestId("drop-zone")).toBeNull();
    expect(screen.queryByText("Add your first file above.")).toBeNull();
  });

  it("keeps what is stored listed, with its text and Delete, and offers no download", async () => {
    api.listFiles.mockResolvedValue(off([fileOut("f1", "a.txt")]));
    await renderPanel();
    expect(screen.getByRole("button", { name: "Show text a.txt" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete a.txt" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Download a.txt" })).toBeNull();
  });

  it("says of a file still to be read what would get it read, and does not ask about it", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.listFiles.mockResolvedValue(
      off([fileOut("f1", "a.pdf", { status: "processing", characters: null })]),
    );
    await renderPanel();
    expect(
      screen.getByText("Its text is read if files are turned on again within a week of the upload."),
    ).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(api.getFile).not.toHaveBeenCalled();
  });

  it("says nothing of it where there is a store", async () => {
    api.listFiles.mockResolvedValue(listing([fileOut("f1", "a.txt")]));
    await renderPanel();
    expect(screen.queryByText(/Files are turned off/)).toBeNull();
    expect(screen.getByRole("button", { name: "Download a.txt" })).toBeInTheDocument();
  });
});

describe("words written right to left (Hebrew, Arabic)", () => {
  it("have their own direction: names, a file's text, and a name inside an English sentence", async () => {
    api.listFiles.mockResolvedValue(listing([fileOut("f1", "דוח.txt")]));
    api.fileText.mockResolvedValue({
      items: [{ position: 0, label: "גיליון", text: "שלום עולם." }],
      next_cursor: null,
    });
    const { choose } = await renderPanel();
    expect(screen.getByText("דוח.txt")).toHaveAttribute("dir", "auto");

    await userEvent.click(screen.getByRole("button", { name: "Show text דוח.txt" }));
    expect(await screen.findByText("שלום עולם.")).toHaveAttribute("dir", "auto");
    expect(screen.getByRole("heading", { level: 3, name: "גיליון" })).toHaveAttribute("dir", "auto");
    const heading = screen.getByRole("heading", { name: "Text of “דוח.txt”" });
    expect(heading.querySelector("bdi")).toHaveTextContent("דוח.txt");

    await choose(textFile("חדש.txt"));
    await sent(1);
    expect(screen.getByText("חדש.txt", { selector: "span[id]" })).toHaveAttribute("dir", "auto");
    await choose(textFile("חדש.txt"));
    const said = says("“חדש.txt” is already being uploaded.");
    expect(said?.querySelector("bdi")).toHaveTextContent("חדש.txt");
  });
});

// pack:ocr:start
describe("scans on the files page (OCR-04)", () => {
  const status = (left: number): Schemas["OcrStatus"] => ({
    enabled: true,
    mode: "sandbox",
    pages_used_today: 100 - left,
    pages_per_day: 100,
    pages_left_today: left,
    max_pages_per_file: 50,
  });

  it("says how many pages of today are left, and asks again once a file was read", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.getOcr.mockResolvedValueOnce(status(40)).mockResolvedValue(status(38));
    api.listFiles.mockResolvedValue(
      listing([fileOut("f1", "scan.pdf", { status: "processing", characters: null })]),
    );
    api.getFile.mockResolvedValue(fileOut("f1", "scan.pdf"));
    await renderPanel();
    expect(await screen.findByText(/up to 40 more pages today/)).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(FIRST_LOOK_MS));
    expect(await screen.findByText(/up to 38 more pages today/)).toBeInTheDocument();
    expect(api.getOcr).toHaveBeenCalledTimes(2);
  });
});
// pack:ocr:end

it.each([
  [999, "999 B"],
  [999_499, "999 kB"],
  [999_500, "1 MB"],
  [999_960_000, "1 GB"],
])("says %i bytes as %s", (bytes, said) => expect(formatBytes(bytes)).toBe(said));
