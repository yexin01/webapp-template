import { render, screen, within } from "@testing-library/react";

import { BrowserChecks } from "./browser-checks";

const auth = vi.hoisted(() => ({
  session: { isLoaded: true, isSignedIn: true, sessionId: "sess_1" as string | null },
  organization: null as { name: string } | null,
}));

vi.mock("@clerk/nextjs", () => ({
  useAuth: () => auth.session,
  useOrganization: () => ({ organization: auth.organization }),
}));
vi.mock("@/lib/analytics", () => ({ analyticsEnabled: () => false, sendTestEvent: vi.fn() })); // pack:posthog
vi.mock("@/lib/sentry-reporting", () => ({ errorReportingEnabled: () => false, sendTestError: vi.fn() })); // pack:sentry

beforeEach(() => {
  auth.session = { isLoaded: true, isSignedIn: true, sessionId: "sess_1" };
  auth.organization = null;
});

function clerkCard() {
  return within(screen.getByRole("heading", { name: "Clerk session", level: 3 }).closest("li")!);
}

/** A line of the card by all its words, also those a `bdi` holds. */
const line = (text: string) => (_: string, node: Element | null) =>
  node?.tagName === "LI" && node.textContent === text;

describe("browser checks: the Clerk session", () => {
  it("shows a signed-in session, its workspace, and how its tokens reach the API", () => {
    auth.organization = { name: "Acme" };
    render(<BrowserChecks environment="local" />);
    expect(clerkCard().getByText("Signed in; session active")).toBeInTheDocument();
    expect(clerkCard().getByText(line("Active workspace: Acme"))).toBeInTheDocument();
    expect(
      clerkCard().getByText("Tokens are sent to the API as a bearer header, never as cookies"),
    ).toBeInTheDocument();
  });

  it("shows the personal workspace, and no token line, for a visitor who is signed out", () => {
    auth.session = { isLoaded: true, isSignedIn: false, sessionId: null };
    render(<BrowserChecks environment="local" />);
    expect(clerkCard().getByText("Signed out")).toBeInTheDocument();
    expect(clerkCard().getByText("Active workspace: Personal")).toBeInTheDocument();
    expect(clerkCard().queryByText(/bearer header/)).toBeNull();
  });

  it("says that the session is loading until the Clerk SDK has loaded", () => {
    auth.session = { isLoaded: false, isSignedIn: false, sessionId: null };
    render(<BrowserChecks environment="local" />);
    expect(clerkCard().getByText("Loading session…")).toBeInTheDocument();
  });

  it("lists the Clerk card first, before each telemetry adapter's card", () => {
    render(<BrowserChecks environment="local" />);
    const section = screen.getByRole("region", { name: "Browser checks" });
    const cards = within(section).getAllByRole("heading", { level: 3 });
    expect(cards[0]).toHaveTextContent("Clerk session");
  });
});

describe("a workspace's name written right to left", () => {
  it("is kept apart from the English sentence it stands in", () => {
    auth.organization = { name: "חברה." };
    render(<BrowserChecks environment="local" />);
    expect(clerkCard().getByText(line("Active workspace: חברה.")).querySelector("bdi")).toHaveTextContent(
      "חברה.",
    );
  });
});
