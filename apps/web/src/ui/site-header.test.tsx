import { render, screen, within } from "@testing-library/react";

import { NavLink } from "./nav-link";
import { SiteHeader } from "./site-header";

const access = vi.hoisted(() => ({ granted: false }));
const navigation = vi.hoisted(() => ({ pathname: "/" }));
vi.mock("@/lib/diagnostics-access", () => ({ useDiagnosticsAccess: () => access.granted }));
vi.mock("@/lib/use-resource", () => ({ reloadPage: vi.fn(), useClerkUnavailable: () => false }));
vi.mock("next/navigation", () => ({ usePathname: () => navigation.pathname }));
vi.mock("@clerk/nextjs", () => ({
  Show: ({ when, children }: { when: string; children: React.ReactNode }) =>
    when === "signed-in" ? <>{children}</> : null,
  OrganizationSwitcher: () => null,
  SignInButton: () => null,
  SignUpButton: () => null,
  UserButton: () => null,
}));

beforeEach(() => {
  access.granted = false;
  navigation.pathname = "/";
});

const NAV_LINKS = [
  "Dashboard",
  "Pro feature", // pack:stripe
  "Billing", // pack:stripe
  "Integrations",
  "Operations", // pack:backoffice
];

/** The navigation links (not the brand link) that say they point at the page being shown. */
function currentNavLinks(): string[] {
  const links = within(screen.getByRole("list")).getAllByRole("link");
  expect(links.map((link) => link.textContent)).toEqual(NAV_LINKS);
  return links
    .filter((link) => link.getAttribute("aria-current") === "page")
    .map((link) => link.textContent ?? "");
}

describe("site header", () => {
  it("links the customer pages to every signed-in user, without the operator tools", () => {
    access.granted = false;
    render(<SiteHeader />);
    for (const name of [
      "Dashboard",
      "Pro feature", // pack:stripe
      "Billing", // pack:stripe
    ]) {
      expect(screen.getByRole("link", { name })).toBeInTheDocument();
    }
    expect(screen.queryByRole("link", { name: "Integrations" })).toBeNull();
  });

  it("links Integrations when the API lets the user use the diagnostics", () => {
    access.granted = true;
    render(<SiteHeader />);
    expect(screen.getByRole("link", { name: "Integrations" })).toHaveAttribute("href", "/integrations");
  });

  // pack:backoffice:start
  it("links the operators' console to those the API lets use the diagnostics, and to no one else", () => {
    access.granted = false;
    const { unmount } = render(<SiteHeader />);
    expect(screen.queryByRole("link", { name: "Operations" })).toBeNull();
    unmount();
    access.granted = true;
    render(<SiteHeader />);
    expect(screen.getByRole("link", { name: "Operations" })).toHaveAttribute("href", "/backoffice");
  });
  // pack:backoffice:end

  it("marks the page below Dashboard as Dashboard's, and no other link", () => {
    access.granted = true;
    navigation.pathname = "/dashboard/anything";
    render(<SiteHeader />);
    expect(screen.getByRole("link", { name: "Dashboard" })).toHaveAttribute("aria-current", "page");
    // Every link of the header, the brand included. The brand is not named here: `pnpm init-template` renames it
    // in the header only, and its check fails while the template's name is left in any file.
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(NAV_LINKS.length + 1);
    expect(links.filter((link) => link.hasAttribute("aria-current"))).toEqual([
      screen.getByRole("link", { name: "Dashboard" }),
    ]);
  });

  it("shows a signed-in user what the app adds to the account controls", () => {
    render(<SiteHeader signedIn={<NavLink href="/inbox">Inbox</NavLink>} />);
    expect(screen.getByRole("link", { name: "Inbox" })).toBeInTheDocument();
    expect(within(screen.getByRole("list")).queryByRole("link", { name: "Inbox" })).toBeNull();
  });

  // pack:app-search:start
  it("offers a signed-in user the search over the app's rows, beside the account controls", () => {
    render(<SiteHeader />);
    const search = screen.getByRole("button", { name: "Search" });
    expect(search).toHaveAttribute("aria-haspopup", "dialog");
    // Not one of the navigation's links: it opens a dialog on the page that is shown.
    expect(within(screen.getByRole("list")).queryByRole("button", { name: "Search" })).toBeNull();
  });

  // pack:app-search:end
  it("marks no navigation link on the home page", () => {
    access.granted = true;
    navigation.pathname = "/";
    render(<SiteHeader />);
    expect(currentNavLinks()).toEqual([]);
  });

  it.each([
    ["/dashboard", ["Dashboard"]],
    ["/dashboard/anything", ["Dashboard"]],
    ["/pro", ["Pro feature"]], // pack:stripe
    ["/billing", ["Billing"]], // pack:stripe
    ["/billing/success", ["Billing"]], // pack:stripe
    ["/integrations", ["Integrations"]],
    // A path that only starts with the same letters is another page.
    ["/billing-history", []], // pack:stripe
    ["/dashboards", []],
    ["/sign-in", []],
    ["/", []],
  ])("on %s the current navigation links are %j", (pathname, expected) => {
    access.granted = true;
    navigation.pathname = pathname;
    render(<SiteHeader />);
    expect(currentNavLinks()).toEqual(expected);
  });
});

describe("nav link", () => {
  it.each([
    ["/", true],
    ["/dashboard", false],
    ["/dashboard/anything", false],
  ])("a link to / is current on %s: %s", (pathname, current) => {
    navigation.pathname = pathname;
    render(<NavLink href="/">Home</NavLink>);
    const link = screen.getByRole("link", { name: "Home" });
    if (current) expect(link).toHaveAttribute("aria-current", "page");
    else expect(link).not.toHaveAttribute("aria-current");
  });

  it("passes the other link props through", () => {
    navigation.pathname = "/integrations";
    render(
      <NavLink href="/integrations" className="tools">
        Integrations
      </NavLink>,
    );
    const link = screen.getByRole("link", { name: "Integrations" });
    expect(link).toHaveClass("tools");
    expect(link).toHaveAttribute("href", "/integrations");
    expect(link).toHaveAttribute("aria-current", "page");
  });
});
