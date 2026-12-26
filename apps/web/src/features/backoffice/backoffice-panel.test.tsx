import { readFileSync } from "node:fs";
import path from "node:path";

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { ReadOptions, Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { accessibilityFindings } from "@/ui/axe.testing";

import { BackofficePanel } from "./backoffice-panel";
import { formatAge } from "./format";

const api = {
  backofficeOutbox: vi.fn<(readOptions?: ReadOptions) => Promise<Schemas["BackofficeOutbox"]>>(),
  backofficeDeadEvents:
    vi.fn<
      (cursor?: string | null, readOptions?: ReadOptions) => Promise<Schemas["BackofficeDeadEventPage"]>
    >(),
  backofficeJobs: vi.fn<(readOptions?: ReadOptions) => Promise<Schemas["BackofficeJobs"]>>(),
  backofficeMigrations: vi.fn<(readOptions?: ReadOptions) => Promise<Schemas["BackofficeMigrations"]>>(),
};

const auth = vi.hoisted(() => ({ isLoaded: true, isSignedIn: true, sessionId: "sess_1", userId: "user_a" }));

vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/backoffice" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => auth,
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ organization: null }),
}));
vi.mock("@/lib/error-reporting", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/error-reporting")>()),
  reportError: vi.fn(),
}));

const summary: Schemas["BackofficeOutbox"] = {
  states: [
    { state: "pending", events: 3, more: false },
    { state: "leased", events: 1, more: false },
    { state: "processed", events: 10000, more: true },
    { state: "dead", events: 1, more: false },
  ],
  types: [{ event_type: "projects.created", pending: 3, leased: 1, processed: 10000, dead: 1 }],
  oldest_pending_at: "2026-12-26T09:00:00Z",
  oldest_pending_age_seconds: 7200,
};

const dead = (n: number, over: Partial<Schemas["BackofficeDeadEvent"]> = {}) => ({
  id: `00000000-0000-0000-0000-00000000000${n}`,
  event_type: `projects.created`,
  attempts: 10,
  occurred_at: "2026-12-25T10:00:00Z",
  due_at: "2026-12-25T13:00:00Z",
  failure: "handler_failed" as const,
  handlers: ["notify.owner", "audit.note"],
  ...over,
});

const jobs: Schemas["BackofficeJobs"] = {
  items: [
    {
      name: "drain-outbox",
      description: "Dispatch due events.",
      schedule: "*/5 * * * *",
      state: "succeeded",
      started_at: "2026-12-26T08:00:00Z",
      ended_at: "2026-12-26T08:00:02Z",
      error_type: null,
      error_code: null,
    },
    {
      name: "prune-expired",
      description: "Delete what has expired.",
      schedule: "0 3 * * *",
      state: "failed",
      started_at: "2026-12-26T03:00:00Z",
      ended_at: "2026-12-26T03:00:01Z",
      error_type: "DependencyUnavailableError",
      error_code: "DEPENDENCY_UNAVAILABLE",
    },
    {
      name: "sample-job",
      description: "A job that never ran.",
      schedule: "0 1 * * *",
      state: "never",
      started_at: null,
      ended_at: null,
      error_type: null,
      error_code: null,
    },
  ],
};

const migrations: Schemas["BackofficeMigrations"] = {
  files_present: true,
  pending: 1,
  items: [
    { version: "20261226000500", state: "pending", applied_at: null },
    { version: "20261226000400", state: "applied", applied_at: "2026-12-26T00:00:00Z" },
  ],
};

beforeEach(() => {
  auth.userId = "user_a";
  api.backofficeOutbox.mockReset().mockResolvedValue(summary);
  api.backofficeDeadEvents.mockReset().mockResolvedValue({ items: [dead(1)], next_cursor: null });
  api.backofficeJobs.mockReset().mockResolvedValue(jobs);
  api.backofficeMigrations.mockReset().mockResolvedValue(migrations);
});
afterEach(() => vi.restoreAllMocks());

const section = (name: string) => screen.getByRole("region", { name });

async function loaded() {
  const rendered = render(<BackofficePanel />);
  await screen.findByRole("heading", { name: "Migrations" });
  await screen.findByText("drain-outbox");
  await screen.findAllByText("20261226000500", { selector: "th" });
  return rendered;
}

const notFound = new ApiError(404, "NOT_FOUND", "Not found.", null);
const unavailable = new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The service is down.", "req_503");

describe("operators' console", () => {
  it("shows the outbox's counts, how old the oldest pending event is, and the types", async () => {
    await loaded();
    const outbox = section("Outbox");
    expect(within(outbox).getByText("Leased by a worker")).toBeInTheDocument();
    expect(within(outbox).getByText("10,000 or more")).toBeInTheDocument();
    expect(outbox).toHaveTextContent("2 hours old, from");
    const row = within(outbox).getByRole("row", { name: /projects\.created/ });
    expect(
      within(row)
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    ).toEqual(["3", "1", "10,000", "1"]);
    expect(outbox).toHaveTextContent("Counting stops at a limit");
  });

  it("writes its counts in English, as its words are, in a browser of another language too", async () => {
    // A German browser writes 10.000 for a page that does not say in which language.
    const { toLocaleString } = Number.prototype;
    vi.spyOn(Number.prototype, "toLocaleString").mockImplementation(function (this: number, ...asked) {
      return toLocaleString.call(this, asked[0] ?? "de-DE", asked[1]);
    });
    expect((10000).toLocaleString()).toBe("10.000");
    const count = 10000;
    api.backofficeOutbox.mockResolvedValue({
      ...summary,
      states: summary.states.map((state) => ({ ...state, events: count, more: false })),
      types: [
        { event_type: "projects.created", pending: count, leased: count, processed: count, dead: count },
      ],
    });
    await loaded();
    expect(within(section("Outbox")).getAllByText("10,000")).toHaveLength(8);
  });

  it("says that nothing is pending, and shows no table of types, for an empty outbox", async () => {
    api.backofficeOutbox.mockResolvedValue({
      states: summary.states.map((state) => ({ ...state, events: 0, more: false })),
      types: [],
      oldest_pending_at: null,
      oldest_pending_age_seconds: null,
    });
    await loaded();
    const outbox = section("Outbox");
    expect(within(outbox).getByText("None")).toBeInTheDocument();
    expect(within(outbox).queryByRole("table")).toBeNull();
    expect(outbox).not.toHaveTextContent("Counting stops");
  });

  it("lists each dead event with the class of its failure and how to put it back", async () => {
    await loaded();
    const events = section("Dead events");
    expect(events).toHaveTextContent("00000000-0000-0000-0000-000000000001");
    expect(events).toHaveTextContent("A handler failed: notify.owner, audit.note");
    expect(events).toHaveTextContent("uv run python -m app.cli outbox retry ID");
    expect(within(events).queryByRole("button")).toBeNull(); // nothing here changes anything
  });

  it.each([
    ["lease_expired", "The worker stopped or timed out"],
    ["unknown_event_type", "No code of this release declares the event type"],
    ["attempts_exhausted", "No attempts were left"],
    ["other", "Another failure (see the logs)"],
  ] as const)("words a %s failure", async (failure, words) => {
    api.backofficeDeadEvents.mockResolvedValue({
      items: [dead(1, { failure, handlers: [] })],
      next_cursor: null,
    });
    await loaded();
    expect(section("Dead events")).toHaveTextContent(words);
  });

  it("says that there is no dead event", async () => {
    api.backofficeDeadEvents.mockResolvedValue({ items: [], next_cursor: null });
    await loaded();
    expect(within(section("Dead events")).getByText("No dead events")).toBeInTheDocument();
  });

  it("loads more dead events with the cursor, and stops offering when there are none", async () => {
    api.backofficeDeadEvents
      .mockResolvedValueOnce({ items: [dead(1)], next_cursor: "c2" })
      .mockResolvedValueOnce({ items: [dead(2)], next_cursor: null });
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Load more dead events" }));
    await waitFor(() => expect(section("Dead events")).toHaveTextContent("000000000002"));
    expect(api.backofficeDeadEvents).toHaveBeenLastCalledWith("c2", { signal: expect.any(AbortSignal) });
    expect(screen.queryByRole("button", { name: "Load more dead events" })).toBeNull();
    expect(section("Dead events")).toHaveTextContent("000000000001");
  });

  it("shows each job's schedule, last run and result, with the class and code of a failure", async () => {
    await loaded();
    const table = within(section("Jobs"));
    const drain = table.getByRole("row", { name: /drain-outbox/ });
    expect(drain).toHaveTextContent("*/5 * * * *");
    expect(drain).toHaveTextContent("Succeeded");
    expect(drain).toHaveTextContent("Started");
    expect(drain).toHaveTextContent("Ended");
    const prune = table.getByRole("row", { name: /prune-expired/ });
    expect(prune).toHaveTextContent("Failed");
    expect(prune).toHaveTextContent("DependencyUnavailableError (DEPENDENCY_UNAVAILABLE)");
    expect(table.getByRole("row", { name: /sample-job/ })).toHaveTextContent("No run recorded");
  });

  it("counts the applied and pending migrations, and shows those that need a look first", async () => {
    await loaded();
    const shown = section("Migrations");
    expect(shown).toHaveTextContent("1 applied, 1 pending.");
    const unusual = within(shown).getByRole("table", { name: "Migrations that need a look" });
    expect(unusual).toHaveTextContent("20261226000500");
    expect(unusual).not.toHaveTextContent("20261226000400");
    await userEvent.click(within(shown).getByText("All migrations"));
    expect(within(shown).getByRole("table", { name: /All migrations/ })).toHaveTextContent("20261226000400");
  });

  it("shows each moment as the answer gave it, and not another of the row's", async () => {
    await loaded();
    const moments = (element: HTMLElement) =>
      [...element.querySelectorAll("time")].map((time) => [time.getAttribute("datetime"), time.textContent]);
    const as = (...values: string[]) => values.map((value) => [value, new Date(value).toLocaleString()]);
    expect(moments(within(section("Jobs")).getByRole("row", { name: /drain-outbox/ }))).toEqual(
      as("2026-12-26T08:00:00Z", "2026-12-26T08:00:02Z"),
    );
    expect(moments(section("Dead events"))).toEqual(as("2026-12-25T10:00:00Z", "2026-12-25T13:00:00Z"));
    const unusual = within(section("Migrations")).getByRole("table", { name: "Migrations that need a look" });
    expect(unusual).toHaveTextContent("Not yet");
    await userEvent.click(within(section("Migrations")).getByText("All migrations"));
    const all = within(section("Migrations")).getByRole("table", { name: /All migrations/ });
    expect(moments(all)).toEqual(as("2026-12-26T00:00:00Z"));
  });

  it("lists a migration this release does not hold among those that need a look", async () => {
    api.backofficeMigrations.mockResolvedValue({
      files_present: true,
      pending: 0,
      items: [{ version: "20261226000900", state: "not_in_release", applied_at: "2026-12-26T00:00:00Z" }],
    });
    render(<BackofficePanel />);
    await screen.findByText("All migrations");
    const shown = section("Migrations");
    // None pending is said, not left out: it is another thing than not knowing.
    expect(shown).toHaveTextContent("1 applied, 0 pending.");
    expect(within(shown).getByRole("table", { name: "Migrations that need a look" })).toHaveTextContent(
      "Not in this release",
    );
  });

  it("says how often a dead event was tried, and that no failure was recorded", async () => {
    api.backofficeDeadEvents.mockResolvedValue({
      items: [dead(1, { attempts: 7, failure: null, handlers: [] })],
      next_cursor: null,
    });
    await loaded();
    const events = section("Dead events");
    expect(within(events).getByText("7")).toBeInTheDocument();
    expect(events).toHaveTextContent("None recorded");
  });

  it("says when more dead events cannot be read, and reads them on Try again", async () => {
    api.backofficeDeadEvents
      .mockResolvedValueOnce({ items: [dead(1)], next_cursor: "c2" })
      .mockRejectedValueOnce(unavailable)
      .mockResolvedValueOnce({ items: [dead(2)], next_cursor: null });
    await loaded();
    await userEvent.click(screen.getByRole("button", { name: "Load more dead events" }));
    const events = section("Dead events");
    await userEvent.click(await within(events).findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(events).toHaveTextContent("000000000002"));
    expect(events).toHaveTextContent("000000000001");
  });

  it("says where a deployment cannot tell what is pending, and how to find out", async () => {
    api.backofficeMigrations.mockResolvedValue({
      files_present: false,
      pending: null,
      items: [{ version: "20261226000400", state: "applied", applied_at: "2026-12-26T00:00:00Z" }],
    });
    render(<BackofficePanel />);
    await screen.findByText(/holds no migration files/);
    const shown = section("Migrations");
    expect(shown).toHaveTextContent("1 applied.");
    expect(shown).toHaveTextContent("pnpm db:migrate --plan");
    expect(within(shown).queryByRole("table", { name: "Migrations that need a look" })).toBeNull();
  });

  it("lets a table scroll sideways, by keyboard too, rather than breaking its words", async () => {
    await loaded();
    await userEvent.click(screen.getByText("All migrations"));
    const tables = screen.getAllByRole("table");
    expect(tables).toHaveLength(4);
    for (const table of tables) {
      // jsdom lays nothing out: what is held is what makes the browser's layout right. At 320 px, and with text at
      // twice its size, headers read "Sc he dul e" and "No ne" while a cell broke its words to fit (seen in Chromium).
      const scroller = table.parentElement!;
      expect(scroller).toHaveAttribute("tabindex", "0");
      expect(scroller).toBe(
        screen.getByRole("region", { name: table.querySelector("caption")!.textContent! }),
      );
    }
    const css = readFileSync(path.join(import.meta.dirname, "backoffice.module.css"), "utf8");
    const rules = css.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{([^{}]*)\}/g);
    for (const [, selector = "", body = ""] of rules) {
      if (selector.includes(".scroll")) expect(body).toContain("overflow-x: auto");
      if (selector.includes(".table")) expect(body).not.toContain("overflow-wrap");
    }
    expect(css).toContain(".scroll");
  });

  it("is not available to whom the API answers 404, and asks for nothing else", async () => {
    api.backofficeOutbox.mockRejectedValue(notFound);
    render(<BackofficePanel />);
    await screen.findByText(/not available for your account/);
    expect(screen.getByRole("heading", { level: 1, name: "Operations" })).toBeInTheDocument();
    expect(api.backofficeDeadEvents).not.toHaveBeenCalled();
    expect(api.backofficeJobs).not.toHaveBeenCalled();
    expect(api.backofficeMigrations).not.toHaveBeenCalled();
  });

  it("shows a section's own failure with Try again, and the others still", async () => {
    api.backofficeOutbox.mockRejectedValueOnce(unavailable);
    api.backofficeJobs.mockRejectedValueOnce(unavailable);
    render(<BackofficePanel />);
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Try again" })).toHaveLength(2));
    // The other two sections answered, and are shown.
    await within(section("Dead events")).findByText("A handler failed: notify.owner, audit.note");
    await within(section("Migrations")).findByText("All migrations");
    await userEvent.click(within(section("Jobs")).getByRole("button", { name: "Try again" }));
    await screen.findByText("drain-outbox");
    expect(screen.getByRole("heading", { name: "Jobs" })).toHaveFocus();
    await userEvent.click(within(section("Outbox")).getByRole("button", { name: "Try again" }));
    await within(section("Outbox")).findByText("Leased by a worker");
    // The outbox is read before the rest is asked for, so the whole page waits for it: only its own heading stays.
    expect(screen.getByRole("heading", { level: 1, name: "Operations" })).toHaveFocus();
  });

  it("keeps the keyboard at the migrations when they are read again", async () => {
    api.backofficeMigrations.mockRejectedValueOnce(unavailable);
    render(<BackofficePanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await within(section("Migrations")).findByText("All migrations");
    expect(screen.getByRole("heading", { name: "Migrations" })).toHaveFocus();
  });

  it("starts over for another user: nothing of the previous one stays", async () => {
    const { rerender } = await loaded();
    api.backofficeOutbox.mockRejectedValue(notFound);
    auth.userId = "user_b";
    rerender(<BackofficePanel />);
    await screen.findByText(/not available for your account/);
    expect(screen.queryByText("drain-outbox")).toBeNull();
  });

  it.each([
    ["1 second", 1],
    ["0 seconds", 0],
    ["90 seconds", 90],
    ["2 minutes", 120],
    ["119 minutes", 7199],
    ["2 hours", 7200],
    ["47 hours", 172799],
    ["2 days", 172800],
  ])("says an age as %s", (words, seconds) => {
    expect(formatAge(seconds)).toBe(words);
  });
});

describe("operators' console accessibility (axe, WCAG 2.2 A and AA)", () => {
  const scan = async (container: HTMLElement) => {
    expect(container).not.toBeEmptyDOMElement();
    expect(await accessibilityFindings(container)).toEqual([]);
  };

  it("loading", async () => {
    api.backofficeOutbox.mockReturnValue(new Promise(() => undefined));
    const { container } = render(<BackofficePanel />);
    await screen.findByText("Loading operations…");
    await scan(container);
  });

  it("loaded, with every section and the migrations opened", async () => {
    api.backofficeDeadEvents.mockResolvedValue({ items: [dead(1), dead(2)], next_cursor: "c" });
    const { container } = await loaded();
    await userEvent.click(screen.getByText("All migrations"));
    await scan(container);
  });

  it("not available to the account", async () => {
    api.backofficeOutbox.mockRejectedValue(notFound);
    const { container } = render(<BackofficePanel />);
    await screen.findByText(/not available/);
    await scan(container);
  });

  it("every section failed to load", async () => {
    api.backofficeOutbox.mockRejectedValue(unavailable);
    api.backofficeDeadEvents.mockRejectedValue(unavailable);
    api.backofficeJobs.mockRejectedValue(unavailable);
    api.backofficeMigrations.mockRejectedValue(unavailable);
    const { container } = render(<BackofficePanel />);
    await waitFor(() => expect(screen.getAllByText("Reference: req_503")).toHaveLength(4));
    await scan(container);
  });
});
