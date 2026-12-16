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

const NAV_LINKS = ["Dashboard", "Pro feature", "Billing", "Integrations"];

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
    for (const name of ["Dashboard", "Pro feature", "Billing"]) {
      expect(screen.getByRole("link", { name })).toBeInTheDocument();
    }
    expect(screen.queryByRole("link", { name: "Integrations" })).toBeNull();
  });

  it("links Integrations when the API lets the user use the diagnostics", () => {
    access.granted = true;
    render(<SiteHeader />);
    expect(screen.getByRole("link", { name: "Integrations" })).toHaveAttribute("href", "/integrations");
  });

  it("marks the page below Billing as Billing's, and no other link", () => {
    access.granted = true;
    navigation.pathname = "/billing/success";
    render(<SiteHeader />);
    expect(screen.getByRole("link", { name: "Billing" })).toHaveAttribute("aria-current", "page");
    // Every link of the header, the brand included. The brand is not named here: `pnpm init-template` renames it
    // in the header only, and its check fails while the template's name is left in any file.
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(NAV_LINKS.length + 1);
    expect(links.filter((link) => link.hasAttribute("aria-current"))).toEqual([
      screen.getByRole("link", { name: "Billing" }),
    ]);
  });

  it("marks no navigation link on the home page", () => {
    access.granted = true;
    navigation.pathname = "/";
    render(<SiteHeader />);
    expect(currentNavLinks()).toEqual([]);
  });

  it.each([
    ["/dashboard", ["Dashboard"]],
    ["/dashboard/anything", ["Dashboard"]],
    ["/pro", ["Pro feature"]],
    ["/billing", ["Billing"]],
    ["/billing/success", ["Billing"]],
    ["/integrations", ["Integrations"]],
    // A path that only starts with the same letters is another page.
    ["/billing-history", []],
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
    ["/billing/success", false],
  ])("a link to / is current on %s: %s", (pathname, current) => {
    navigation.pathname = pathname;
    render(<NavLink href="/">Home</NavLink>);
    const link = screen.getByRole("link", { name: "Home" });
    if (current) expect(link).toHaveAttribute("aria-current", "page");
    else expect(link).not.toHaveAttribute("aria-current");
  });

  it("passes the other link props through", () => {
    navigation.pathname = "/billing";
    render(
      <NavLink href="/billing" className="plans">
        Billing
      </NavLink>,
    );
    const link = screen.getByRole("link", { name: "Billing" });
    expect(link).toHaveClass("plans");
    expect(link).toHaveAttribute("href", "/billing");
    expect(link).toHaveAttribute("aria-current", "page");
  });
});
