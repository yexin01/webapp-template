import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

import { AuditLogPanel } from "./audit-log-panel";

const api = vi.hoisted(() => ({ listAuditLog: vi.fn(), exportAuditLog: vi.fn() }));
const clerk = vi.hoisted(() => ({ organization: null as { id: string; name: string } | null }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/audit-log" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: clerk.organization, membership: null }),
}));

const ACTOR = "00000000-0000-4000-8000-000000000001";

function entry(over: Partial<Schemas["AuditLogEntry"]> = {}): Schemas["AuditLogEntry"] {
  return {
    id: "1",
    occurred_at: "2026-12-02T10:00:00Z",
    actor_user_id: ACTOR,
    you: false,
    action: "project:delete",
    target_type: "project",
    target_id: "p1",
    outcome: "succeeded",
    request_id: "req_123456",
    impersonated: false,
    ...over,
  };
}

const page = (items: Schemas["AuditLogEntry"][], next_cursor: string | null = null) => ({
  items,
  next_cursor,
});

function answer(over: Partial<Schemas["AuditLogExport"]> = {}): Schemas["AuditLogExport"] {
  return {
    format: "csv",
    filename: "audit-log-2026-11-01-2026-12-02.csv",
    content: '"id"\r\n',
    entries: 2,
    more: false,
    next_cursor: null,
    since: "2026-11-01T12:00:00Z",
    until: "2026-12-02T12:00:00Z",
    ...over,
  };
}

/** The downloads made: each the name the link gave and what the file held. */
let downloads: { name: string; blob: Blob }[];
let revoked: string[];

beforeEach(() => {
  clerk.organization = null;
  api.listAuditLog.mockReset().mockResolvedValue(page([entry()]));
  api.exportAuditLog.mockReset().mockResolvedValue(answer());
  downloads = [];
  revoked = [];
  const blobs = new Map<string, Blob>();
  vi.spyOn(URL, "createObjectURL").mockImplementation((blob) => {
    const url = `blob:${blobs.size}`;
    blobs.set(url, blob as Blob);
    return url;
  });
  vi.spyOn(URL, "revokeObjectURL").mockImplementation((url) => void revoked.push(url));
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    downloads.push({ name: this.download, blob: blobs.get(this.getAttribute("href") ?? "") as Blob });
  });
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
});

const rows = () => within(screen.getByRole("list")).getAllByRole("listitem");

describe("the audit log", () => {
  it("shows what each entry holds, and who", async () => {
    api.listAuditLog.mockResolvedValue(
      page([
        entry({ id: "4", you: true, outcome: "denied" }),
        entry({ id: "3", impersonated: true }),
        entry({ id: "2", actor_user_id: null, target_type: null, target_id: null, request_id: null }),
        entry({ id: "1", you: true, impersonated: true, outcome: "failed" }),
      ]),
    );
    render(<AuditLogPanel />);
    await screen.findByRole("heading", { name: "What you did in your personal workspace" });

    const [mine, theirs, gone, forMe] = await waitFor(() => {
      expect(rows()).toHaveLength(4);
      return rows();
    });

    expect(mine).toHaveTextContent("project:delete Denied");
    expect(mine).toHaveTextContent("By you");
    expect(mine).toHaveTextContent("On project p1");
    expect(mine).toHaveTextContent("Request req_123456");
    expect(mine?.querySelector("time")).toHaveAttribute("datetime", "2026-12-02T10:00:00Z");
    expect(theirs).toHaveTextContent(`By ${ACTOR} (someone else acted for them)`);
    // An operator's command writes entries that name no user, and they are in an organization's log too.
    expect(gone).toHaveTextContent("By an operator’s command or a removed user");
    expect(gone).not.toHaveTextContent("On ");
    expect(gone).not.toHaveTextContent("Request");
    expect(forMe).toHaveTextContent("By you (someone else acted for you)");
    expect(forMe).toHaveTextContent("Failed");
    expect(api.listAuditLog).toHaveBeenCalledWith(null, { limit: 20 }, { signal: expect.any(AbortSignal) });
  });

  it("marks a refusal and a failure in the colour of one, and nothing that was let through", async () => {
    const outcomes = ["allowed", "denied", "failed", "succeeded"] as const;
    api.listAuditLog.mockResolvedValue(page(outcomes.map((outcome) => entry({ id: outcome, outcome }))));
    render(<AuditLogPanel />);
    await screen.findByText("Allowed", { selector: ".badge" });

    const marked = rows().map((row) => /refused/.test(row.querySelector(".badge")!.className));
    expect(marked).toEqual([false, true, true, false]);
  });

  it("asks for the active organization's", async () => {
    clerk.organization = { id: "org_1", name: "Acme" };
    render(<AuditLogPanel />);

    await screen.findByRole("heading", { name: "What was done in this organization" });
    await screen.findByText("project:delete");
    expect(api.listAuditLog).toHaveBeenCalledWith(
      "org_1",
      { limit: 20 },
      { signal: expect.any(AbortSignal) },
    );
  });

  it("is only for administrators of an organization, and says so", async () => {
    clerk.organization = { id: "org_1", name: "Acme" };
    api.listAuditLog.mockRejectedValue(new ApiError(403, "FORBIDDEN", "Not permitted.", "req1"));
    render(<AuditLogPanel />);

    expect(await screen.findByText("Only administrators read the audit log")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Export CSV" })).toBeNull();
    expect(screen.queryByLabelText("Action")).toBeNull();
  });

  it("says when there is nothing yet, and when nothing matches", async () => {
    api.listAuditLog.mockResolvedValue(page([]));
    const user = userEvent.setup();
    render(<AuditLogPanel />);
    expect(await screen.findByText("No entries yet")).toBeInTheDocument();

    await user.type(screen.getByLabelText("Action"), "file:delete");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));

    expect(await screen.findByText("No entries match these filters")).toBeInTheDocument();
  });

  it("loads the next page where the last one ended", async () => {
    api.listAuditLog
      .mockResolvedValueOnce(page([entry({ id: "2" })], "c2"))
      .mockResolvedValueOnce(page([entry({ id: "1", action: "project:create" })]));
    const user = userEvent.setup();
    render(<AuditLogPanel />);

    await user.click(await screen.findByRole("button", { name: "Load more" }));

    await waitFor(() => expect(rows()).toHaveLength(2));
    expect(api.listAuditLog).toHaveBeenLastCalledWith(
      null,
      { limit: 20, cursor: "c2" },
      { signal: expect.any(AbortSignal) },
    );
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("filters by what is typed, a day at a time, once applied, and clears", async () => {
    // A zone whose midnight is not UTC's: in UTC a day would start where it should whatever the page did.
    vi.stubEnv("TZ", "Asia/Tokyo");
    const user = userEvent.setup();
    render(<AuditLogPanel />);
    await screen.findByText("project:delete");

    await user.type(screen.getByLabelText("Action"), " file:create ");
    await user.type(screen.getByLabelText("Target type"), " file ");
    await user.selectOptions(screen.getByLabelText("Outcome"), "failed");
    await user.type(screen.getByLabelText("User ID"), ` ${ACTOR} `);
    await user.type(screen.getByLabelText("From"), "2026-11-30");
    await user.type(screen.getByLabelText("To"), "2026-12-01");
    expect(api.listAuditLog).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: "Apply filters" }));

    await waitFor(() => expect(api.listAuditLog).toHaveBeenCalledTimes(2));
    const sent = {
      action: "file:create",
      target_type: "file",
      outcome: "failed",
      actor: ACTOR,
      // Midnight here, on the first day, and at the end of the last one.
      since: new Date(2026, 10, 30).toISOString(),
      until: new Date(2026, 11, 2).toISOString(),
    };
    expect(api.listAuditLog).toHaveBeenLastCalledWith(
      null,
      { ...sent, limit: 20 },
      { signal: expect.any(AbortSignal) },
    );

    await user.click(screen.getByRole("button", { name: "Export CSV" }));
    expect(api.exportAuditLog).toHaveBeenCalledWith(null, { format: "csv", ...sent });

    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect(api.listAuditLog).toHaveBeenCalledTimes(3));
    expect(api.listAuditLog).toHaveBeenLastCalledWith(
      null,
      { limit: 20 },
      { signal: expect.any(AbortSignal) },
    );
    expect(screen.getByLabelText("Action")).toHaveValue("");
  });

  it("takes one day as a range, and a user ID in capitals", async () => {
    const id = "ABCDEF00-0000-4000-8000-000000000001";
    const user = userEvent.setup();
    render(<AuditLogPanel />);
    await screen.findByText("project:delete");

    await user.type(screen.getByLabelText("User ID"), id);
    await user.type(screen.getByLabelText("From"), "2026-11-30");
    await user.type(screen.getByLabelText("To"), "2026-11-30");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));

    await waitFor(() => expect(api.listAuditLog).toHaveBeenCalledTimes(2));
    expect(api.listAuditLog).toHaveBeenLastCalledWith(
      null,
      {
        actor: id,
        since: new Date(2026, 10, 30).toISOString(),
        until: new Date(2026, 11, 1).toISOString(),
        limit: 20,
      },
      { signal: expect.any(AbortSignal) },
    );
  });

  it("takes a user ID pasted with a space before it", async () => {
    const user = userEvent.setup();
    render(<AuditLogPanel />);
    await screen.findByText("project:delete");

    await user.click(screen.getByLabelText("User ID"));
    await user.paste(` ${ACTOR}`);
    await user.click(screen.getByRole("button", { name: "Apply filters" }));

    expect(screen.queryByRole("alert")).toBeNull();
    await waitFor(() =>
      expect(api.listAuditLog).toHaveBeenLastCalledWith(
        null,
        { actor: ACTOR, limit: 20 },
        { signal: expect.any(AbortSignal) },
      ),
    );
  });

  it("no longer says what was wrong once it is put right", async () => {
    const user = userEvent.setup();
    render(<AuditLogPanel />);
    await screen.findByText("project:delete");
    await user.type(screen.getByLabelText("User ID"), "someone");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));

    await user.clear(screen.getByLabelText("User ID"));
    await user.type(screen.getByLabelText("User ID"), ACTOR);
    await user.click(screen.getByRole("button", { name: "Apply filters" }));

    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByLabelText("User ID")).not.toHaveAttribute("aria-invalid", "true");
  });

  it("drops the failure of a next page when other filters are applied", async () => {
    api.listAuditLog
      .mockResolvedValueOnce(page([entry()], "c2"))
      .mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Later.", "req1"))
      .mockResolvedValue(page([]));
    const user = userEvent.setup();
    render(<AuditLogPanel />);
    await user.click(await screen.findByRole("button", { name: "Load more" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Later.");

    await user.type(screen.getByLabelText("Action"), "file:delete");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));

    expect(await screen.findByText("No entries match these filters")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([
    ["a user ID that is none", "User ID", "someone", "Enter a user ID as the entries show it."],
    ["a last day before the first", "To", "2026-10-01", "Choose a day on or after “From”."],
  ])("says what is wrong with %s, and asks for nothing", async (_case, label, value, message) => {
    const user = userEvent.setup();
    render(<AuditLogPanel />);
    await screen.findByText("project:delete");
    if (label === "To") await user.type(screen.getByLabelText("From"), "2026-11-01");

    await user.type(screen.getByLabelText(label), value);
    await user.click(screen.getByRole("button", { name: "Apply filters" }));

    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(screen.getByLabelText(label)).toHaveAttribute("aria-invalid", "true");
    expect(api.listAuditLog).toHaveBeenCalledTimes(1);
  });
});

describe("an export", () => {
  it.each([
    ["Export CSV", "csv", "text/csv;charset=utf-8"],
    ["Export JSON Lines", "jsonl", "application/x-ndjson"],
  ] as const)("downloads the file that %s answers", async (button, format, type) => {
    // The file is named by the days of the machine's zone: from UTC+12 on, the answer's noons are the day after.
    vi.stubEnv("TZ", "UTC");
    clerk.organization = { id: "org_1", name: "Acme" };
    api.exportAuditLog.mockResolvedValue(answer({ format, content: "the content", entries: 1 }));
    const user = userEvent.setup();
    render(<AuditLogPanel />);

    await user.click(await screen.findByRole("button", { name: button }));

    const name = `audit-log-2026-11-01-2026-12-02.${format}`;
    expect(await screen.findByText(/^Downloaded /)).toHaveTextContent(`Downloaded ${name}: 1 entry`);
    expect(api.exportAuditLog).toHaveBeenCalledWith("org_1", { format });
    expect(downloads.map((made) => [made.name, made.blob.type])).toEqual([[name, type]]);
    expect(await downloads[0]?.blob.text()).toBe("the content");
    await waitFor(() => expect(revoked).toHaveLength(1));
    expect(document.querySelector("a[download]")).toBeNull();
    expect(screen.queryByRole("button", { name: "Download the next part" })).toBeNull();
  });

  it("names the last day the file covers, not the midnight its range ends before", async () => {
    // As the form sends the whole of March: up to the start of 1 April, which is left out.
    api.exportAuditLog.mockResolvedValue(
      answer({ since: new Date(2026, 2, 1).toISOString(), until: new Date(2026, 3, 1).toISOString() }),
    );
    const user = userEvent.setup();
    render(<AuditLogPanel />);

    await user.click(await screen.findByRole("button", { name: "Export CSV" }));

    const [first, last] = [new Date(2026, 2, 1), new Date(2026, 2, 31)].map((day) =>
      day.toLocaleDateString(),
    );
    expect(await screen.findByText(/^Downloaded/)).toHaveTextContent(`from ${first} to ${last}.`);
    expect(downloads[0]?.name).toBe("audit-log-2026-03-01-2026-03-31.csv");
  });

  it.each([
    ["Europe/Berlin", "2026-09-30T22:00:00Z", "2026-10-31T23:00:00Z"],
    ["America/Los_Angeles", "2026-10-01T07:00:00Z", "2026-11-01T07:00:00Z"],
  ])("names the file by the days chosen in %s, not by UTC's", async (zone, since, until) => {
    vi.stubEnv("TZ", zone);
    api.exportAuditLog.mockResolvedValue(answer({ since, until, filename: "audit-log-as-utc-has-it.csv" }));
    const user = userEvent.setup();
    render(<AuditLogPanel />);

    await user.click(await screen.findByRole("button", { name: "Export CSV" }));

    const name = "audit-log-2026-10-01-2026-10-31.csv";
    expect(await screen.findByText(/^Downloaded/)).toHaveTextContent(name);
    expect(downloads.map((made) => made.name)).toEqual([name]);
  });

  it("offers the next part of a range with more than a file holds, which goes on where it ended", async () => {
    api.exportAuditLog
      .mockResolvedValueOnce(answer({ entries: 10_000, more: true, next_cursor: "after-10000" }))
      .mockResolvedValueOnce(answer({ entries: 3 }));
    const user = userEvent.setup();
    render(<AuditLogPanel />);
    await screen.findByText("project:delete");
    await user.type(screen.getByLabelText("Action"), "file:create");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    await user.click(await screen.findByRole("button", { name: "Export CSV" }));
    expect(await screen.findByText(/The range holds more/)).toHaveTextContent("10000 entries");

    await user.click(screen.getByRole("button", { name: "Download the next part" }));

    await waitFor(() => expect(downloads).toHaveLength(2));
    expect(api.exportAuditLog).toHaveBeenLastCalledWith(null, {
      format: "csv",
      action: "file:create",
      since: "2026-11-01T12:00:00Z",
      until: "2026-12-02T12:00:00Z",
      cursor: "after-10000",
    });
    expect(screen.queryByRole("button", { name: "Download the next part" })).toBeNull();
  });

  it("offers a next part that failed again", async () => {
    api.exportAuditLog
      .mockResolvedValueOnce(answer({ more: true, next_cursor: "after" }))
      .mockRejectedValueOnce(new ApiError(429, "RATE_LIMITED", "Too many requests.", "req1"))
      .mockResolvedValueOnce(answer({ entries: 1 }));
    const user = userEvent.setup();
    render(<AuditLogPanel />);
    await user.click(await screen.findByRole("button", { name: "Export CSV" }));
    await user.click(await screen.findByRole("button", { name: "Download the next part" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many requests.");
    expect(screen.queryByText(/^Downloaded/)).toBeNull();

    await user.click(screen.getByRole("button", { name: "Download the next part" }));

    await waitFor(() => expect(downloads).toHaveLength(2));
    expect(api.exportAuditLog).toHaveBeenLastCalledWith(null, expect.objectContaining({ cursor: "after" }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("ends the offer of a next part when other filters are applied", async () => {
    api.exportAuditLog.mockResolvedValue(answer({ more: true, next_cursor: "after" }));
    const user = userEvent.setup();
    render(<AuditLogPanel />);
    await user.click(await screen.findByRole("button", { name: "Export CSV" }));
    await screen.findByRole("button", { name: "Download the next part" });

    await user.type(screen.getByLabelText("Action"), "file:delete");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));

    await waitFor(() => expect(screen.queryByRole("button", { name: "Download the next part" })).toBeNull());
    expect(screen.queryByText(/^Downloaded/)).toBeNull();
  });

  it("cannot be started twice at once, and says that it is under way", async () => {
    api.exportAuditLog.mockReturnValue(new Promise(() => undefined));
    const user = userEvent.setup();
    render(<AuditLogPanel />);

    await user.click(await screen.findByRole("button", { name: "Export CSV" }));

    expect(screen.getByText("Exporting…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export CSV" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Export JSON Lines" })).toBeDisabled();
  });

  it("says why one failed, and downloads nothing", async () => {
    api.exportAuditLog.mockRejectedValue(
      new ApiError(400, "INVALID_REQUEST", "An export covers at most 31 days.", "req1"),
    );
    const user = userEvent.setup();
    render(<AuditLogPanel />);

    await user.click(await screen.findByRole("button", { name: "Export CSV" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("An export covers at most 31 days.");
    // The API names its range since and until; what a reader can change is called "From" and "To" here.
    expect(screen.getByText(/Set “From” and “To” above/)).toHaveTextContent(
      "Set “From” and “To” above to a range of at most 31 days, apply them, and export again.",
    );
    expect(downloads).toEqual([]);
  });
});
