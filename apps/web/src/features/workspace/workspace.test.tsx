import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { type Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors"; // pack:stripe
import { CLERK_LOAD_BACKSTOP_MS } from "@/lib/use-resource";

import { Workspace } from "./workspace";

type User = "user_a" | "user_b";
type Project = Schemas["Project"];

const auth = vi.hoisted(() => ({ isLoaded: true, userId: "user_a" as string | null | undefined }));
// Clerk's getToken is one stable callback per Clerk instance, so it does not
// change when a multi-session browser switches to another account.
const getToken = vi.hoisted(() => async () => `token-for-${auth.userId}`);
const server = vi.hoisted(() => ({
  projects: { user_a: [], user_b: [] } as Record<string, Project[]>,
  // What the API says the caller may do; it is all that decides what the page offers.
  can: { create: true, delete: true },
  listCalls: [] as string[],
  // pack:first-steps:start
  // How the API answers about the first steps: "list" answers with what the projects say, "pending" never answers.
  stepsAnswer: "list" as "list" | "pending" | "fails",
  stepsCalls: 0,
  // Set by a test once the first project is there, as the API would see it.
  firstProjectMade: false,
  // pack:first-steps:end
  // pack:stripe:start
  plans: { user_a: "pro", user_b: "free" } as Record<string, "pro" | "free">,
  entitlementCalls: 0,
  // What the API says about an organization's plan (otherwise the user's own), and a lookup that fails.
  orgPlans: {} as Record<string, "pro" | "free">,
  entitlementFails: false,
  // An answer that has not arrived yet, by organization: the lookup waits for it.
  holdEntitlement: {} as Record<string, Promise<void>>,
  // The signal each plan lookup was given, in order.
  entitlementSignals: [] as (AbortSignal | undefined)[],
  // pack:stripe:end
}));
// What Clerk says about the active organization and the user's role there.
const clerk = vi.hoisted(() => ({
  organization: null as { id: string; name: string } | null,
  membership: null as { role: string } | null,
}));

vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: auth.isLoaded, userId: auth.userId, getToken }),
  useClerk: () => ({ status: "loading" }),
  useOrganization: () => ({ isLoaded: auth.isLoaded, ...clerk }),
}));
vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard" }));
// pack:llm:start
const access = vi.hoisted(() => ({ granted: false }));
vi.mock("@/lib/diagnostics-access", () => ({ useDiagnosticsAccess: () => access.granted }));
// pack:llm:end
// The real useApi, over a fake API that answers for whoever's token a request carries.
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/client")>();
  return {
    ...actual,
    createApiClient: (token: () => Promise<string | null>) => {
      const caller = async () => ((await token()) ?? "").replace("token-for-", "") as User;
      return {
        // pack:stripe:start
        entitlement: async (orgId: string | null, readOptions?: { signal?: AbortSignal }) => {
          server.entitlementCalls += 1;
          server.entitlementSignals.push(readOptions?.signal);
          const user = await caller();
          if (orgId !== null) await server.holdEntitlement[orgId];
          if (server.entitlementFails) throw new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", null);
          return { plan: (orgId !== null && server.orgPlans[orgId]) || server.plans[user] };
        },
        // pack:stripe:end
        listProjects: async () => {
          const user = await caller();
          server.listCalls.push(user);
          return { items: server.projects[user], next_cursor: null, can: server.can };
        },
        createProject: async (_orgId: string | null, name: string) => ({
          id: `${await caller()}-${name}`,
          name,
          created_at: "2026-10-01T00:00:00Z",
          organization_scoped: false,
        }),
        llmCheck: async () => ({}), // pack:llm
        // pack:first-steps:start
        firstSteps: async () => {
          server.stepsCalls += 1;
          const user = await caller();
          if (server.stepsAnswer === "pending") await new Promise<void>(() => undefined);
          if (server.stepsAnswer === "fails") throw new Error("The list of first steps is down.");
          const made = server.firstProjectMade || (server.projects[user] ?? []).length > 0;
          const step = (key: string, title: string, path: string, done: boolean) => ({
            key,
            title,
            description: title,
            path,
            done,
          });
          return {
            steps: [
              step("projects.create", "Create a project", "/dashboard", made),
              step("things.share", "Share a thing", "/things", false),
            ],
            complete: false,
            dismissed: false,
          };
        },
        // pack:first-steps:end
        rowFormats: async () => ({ formats: [] }), // pack:import-export
      };
    },
  };
});

beforeEach(() => {
  access.granted = false; // pack:llm
  auth.isLoaded = true;
  auth.userId = "user_a";
  clerk.organization = null;
  clerk.membership = null;
  server.can = { create: true, delete: true };
  server.listCalls = [];
  // pack:first-steps:start
  server.stepsAnswer = "list";
  server.stepsCalls = 0;
  server.firstProjectMade = false;
  // pack:first-steps:end
  // pack:stripe:start
  server.entitlementCalls = 0;
  server.orgPlans = {};
  server.entitlementFails = false;
  server.holdEntitlement = {};
  server.entitlementSignals = [];
  // pack:stripe:end
  server.projects = {
    user_a: [
      {
        id: "a-1",
        name: "A's secret project",
        created_at: "2026-10-01T00:00:00Z",
        organization_scoped: false,
      },
    ],
    user_b: [],
  };
});

describe("workspace", () => {
  // pack:first-steps:start
  const firstSteps = () => screen.queryByRole("region", { name: "Get started" });

  it("shows the steps still to take, and asks again once the first project is there", async () => {
    auth.userId = "user_b";
    render(<Workspace />);
    expect(await screen.findByRole("region", { name: "Get started" })).toHaveTextContent("0 of 2 done");
    expect(await screen.findByText("No projects yet")).toBeInTheDocument();
    server.firstProjectMade = true;

    await userEvent.type(screen.getByLabelText("New project name"), "First one");
    await userEvent.click(screen.getByRole("button", { name: "Create" }));

    await waitFor(() => expect(firstSteps()).toHaveTextContent("1 of 2 done"));
    expect(server.stepsCalls).toBe(2);
  });

  it.each(["pending", "fails"] as const)(
    "works whole, with no card, while the first steps request is %s",
    async (answer) => {
      server.stepsAnswer = answer;
      render(<Workspace />);
      expect(await screen.findByText("A's secret project")).toBeInTheDocument();
      await userEvent.type(screen.getByLabelText("New project name"), "Another");
      await userEvent.click(screen.getByRole("button", { name: "Create" }));
      expect(await screen.findByText("Another")).toBeInTheDocument();
      expect(firstSteps()).toBeNull();
      expect(screen.queryByRole("alert")).toBeNull();
    },
  );
  // pack:first-steps:end

  // pack:llm:start
  it("shows the LLM connectivity check only to a user the API lets use the operator tools", async () => {
    const { unmount } = render(<Workspace />);
    expect(await screen.findByText("A's secret project")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "LLM connectivity" })).toBeNull();
    unmount();

    access.granted = true;
    render(<Workspace />);
    expect(await screen.findByRole("heading", { name: "LLM connectivity" })).toBeInTheDocument();
  });
  // pack:llm:end

  it("keeps an organization's name written right to left apart from the page's own direction", async () => {
    clerk.organization = { id: "org_1", name: "חברה." };
    render(<Workspace />);
    const heading = await screen.findByRole("heading", { level: 1, name: "חברה." });
    expect(heading.querySelector("bdi")).toHaveTextContent("חברה.");
  });

  it.each([
    ["an administrator the API does not let delete", "org:admin", { create: true, delete: false }, false],
    ["a member the API lets delete", "org:member", { create: true, delete: true }, true],
  ])("shows Delete for %s as the API says, whatever Clerk's role is", async (_case, role, can, shown) => {
    clerk.organization = { id: "org_1", name: "Acme" };
    clerk.membership = { role };
    server.can = can;
    render(<Workspace />);
    expect(await screen.findByRole("heading", { name: "Acme" })).toBeInTheDocument();
    expect(await screen.findByText("A's secret project")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete A's secret project" }) !== null).toBe(shown);
  });

  it("shows nothing of the previous user's after a Clerk account switch", async () => {
    const { rerender } = render(<Workspace />);
    expect(await screen.findByText("A's secret project")).toBeInTheDocument();
    expect(await screen.findByText("Pro")).toBeInTheDocument(); // pack:stripe
    // User A also creates a project, which the panel keeps in local state.
    await userEvent.type(screen.getByLabelText("New project name"), "A's new project");
    await userEvent.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByText("A's new project")).toBeInTheDocument();

    // Another account in the same browser; nothing remounts the page.
    auth.userId = "user_b";
    rerender(<Workspace />);
    expect(screen.queryByText("A's secret project")).toBeNull();
    expect(screen.queryByText("A's new project")).toBeNull();
    expect(screen.queryByText("Pro")).toBeNull(); // pack:stripe

    expect(await screen.findByText("No projects yet")).toBeInTheDocument();
    expect(await screen.findByText("Free")).toBeInTheDocument(); // pack:stripe
    await waitFor(() => expect(server.listCalls).toEqual(["user_a", "user_b"]));
    expect(screen.queryByText("A's secret project")).toBeNull();
    expect(screen.queryByText("A's new project")).toBeNull();
  });

  // pack:stripe:start
  it("shows nothing of the previous organization's plan after an organization switch", async () => {
    clerk.organization = { id: "org_a", name: "Acme" };
    server.orgPlans = { org_a: "pro", org_b: "free" };
    const { rerender } = render(<Workspace />);
    expect(await screen.findByRole("heading", { name: "Acme" })).toBeInTheDocument();
    expect(await screen.findByText("Pro")).toBeInTheDocument();

    let answer: () => void = () => undefined;
    server.holdEntitlement = { org_b: new Promise<void>((resolve) => (answer = resolve)) };
    clerk.organization = { id: "org_b", name: "Beta" };
    rerender(<Workspace />);
    expect(await screen.findByRole("heading", { name: "Beta" })).toBeInTheDocument();
    // Beta's plan has not arrived: Acme's is not shown in its place.
    expect(screen.queryByText("Pro")).toBeNull();
    expect(screen.queryByText("Free")).toBeNull();

    answer();
    expect(await screen.findByText("Free")).toBeInTheDocument();
    expect(screen.queryByText("Pro")).toBeNull();
  });

  it("aborts the previous organization's plan lookup after a switch, and shows no error for it", async () => {
    clerk.organization = { id: "org_a", name: "Acme" };
    server.orgPlans = { org_a: "pro", org_b: "free" };
    // Acme's answer never comes: the lookup is still under way at the switch.
    server.holdEntitlement = { org_a: new Promise<void>(() => undefined) };
    const { rerender } = render(<Workspace />);
    expect(await screen.findByRole("heading", { name: "Acme" })).toBeInTheDocument();
    expect(server.entitlementSignals.map((signal) => signal?.aborted)).toEqual([false]);

    clerk.organization = { id: "org_b", name: "Beta" };
    rerender(<Workspace />);
    expect(await screen.findByText("Free")).toBeInTheDocument();
    expect(server.entitlementSignals.map((signal) => signal?.aborted)).toEqual([true, false]);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows a plan lookup that failed as Free, never as Pro, and still shows the projects", async () => {
    server.entitlementFails = true;
    render(<Workspace />);
    expect(await screen.findByText("Free")).toBeInTheDocument();
    expect(screen.queryByText("Pro")).toBeNull();
    expect(await screen.findByText("A's secret project")).toBeInTheDocument();
  });
  // pack:stripe:end

  it("offers a reload instead of loading forever when Clerk never loads (§16.4)", () => {
    vi.useFakeTimers();
    try {
      auth.isLoaded = false;
      auth.userId = undefined;
      const reloadPage = vi.fn();
      vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, reload: reloadPage });
      render(<Workspace />);
      // Both states stand in for the page, so each carries its one h1 (FE-01).
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Loading workspace…");

      act(() => vi.advanceTimersByTime(CLERK_LOAD_BACKSTOP_MS));
      expect(screen.getByRole("alert")).toHaveTextContent("Sign-in unavailable");
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Sign-in unavailable");
      act(() => screen.getByRole("button", { name: "Try again" }).click());
      expect(reloadPage).toHaveBeenCalledOnce();
      expect(server.entitlementCalls).toBe(0); // pack:stripe
      expect(server.stepsCalls).toBe(0); // pack:first-steps
    } finally {
      vi.useRealTimers();
      vi.restoreAllMocks();
    }
  });

  it("requests each resource once on a fresh page load", async () => {
    // clerk-js is still loading: no user yet.
    auth.isLoaded = false;
    auth.userId = undefined;
    const { rerender } = render(<Workspace />);
    auth.isLoaded = true;
    auth.userId = "user_a";
    rerender(<Workspace />);
    expect(await screen.findByText("A's secret project")).toBeInTheDocument();
    expect(await screen.findByText("Pro")).toBeInTheDocument(); // pack:stripe
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(server.listCalls).toEqual(["user_a"]);
    expect(server.entitlementCalls).toBe(1); // pack:stripe
    expect(server.stepsCalls).toBe(1); // pack:first-steps
  });
});
