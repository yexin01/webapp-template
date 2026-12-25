import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { routes } from "@/lib/app-routes.testing";
import { isPublicPage } from "@/lib/page-access";

import { accessibilityFindings } from "./axe.testing";
import { TOOLS, ToolsMenu } from "./tools-menu";

const navigation = vi.hoisted(() => ({ pathname: "/" }));
vi.mock("next/navigation", () => ({ usePathname: () => navigation.pathname }));

const TWO = [
  { href: "/first", label: "First" },
  { href: "/second", label: "Second" },
];

function show(tools = TWO) {
  return render(
    <>
      <ul>
        <ToolsMenu tools={tools} />
      </ul>
      <button type="button">After</button>
    </>,
  );
}
const button = () => screen.getByRole("button", { name: "Tools" });
const isOpen = () => button().getAttribute("aria-expanded") === "true";
const shownLinks = () => screen.queryAllByRole("link").map((link) => link.textContent);

beforeEach(() => {
  navigation.pathname = "/";
});

describe("tools menu", () => {
  it("is not there while the app has no tool with a page", () => {
    show([]);
    expect(screen.queryByRole("button", { name: "Tools" })).toBeNull();
  });

  it("shows and hides the links", async () => {
    show();
    expect([isOpen(), shownLinks()]).toEqual([false, []]);
    await userEvent.click(button());
    expect([isOpen(), shownLinks()]).toEqual([true, ["First", "Second"]]);
    expect(screen.getByRole("link", { name: "Second" })).toHaveAttribute("href", "/second");
    await userEvent.click(button());
    expect([isOpen(), shownLinks()]).toEqual([false, []]);
  });

  it("works with the keyboard alone, and Escape gives the focus back to the button", async () => {
    show();
    await userEvent.tab();
    expect(button()).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    await userEvent.tab();
    expect(screen.getByRole("link", { name: "First" })).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    expect(isOpen()).toBe(false);
    expect(button()).toHaveFocus();
  });

  // Safari gives a button that is clicked no focus: the keys that follow reach the page, not the menu.
  it("closes on Escape when the click that opened it moved no focus", async () => {
    show();
    fireEvent.click(button());
    expect([isOpen(), document.activeElement]).toEqual([true, document.body]);
    await userEvent.keyboard("{Escape}");
    expect(isOpen()).toBe(false);
    expect(button()).toHaveFocus();
  });

  it("closes when the focus moves on", async () => {
    show();
    await userEvent.click(button());
    await userEvent.tab();
    await userEvent.tab();
    expect(isOpen()).toBe(true);
    await userEvent.tab();
    expect(screen.getByRole("button", { name: "After" })).toHaveFocus();
    expect(isOpen()).toBe(false);
  });

  it("closes on a press outside it, not on one inside", async () => {
    show();
    await userEvent.click(button());
    await userEvent.pointer({
      keys: "[MouseLeft]",
      target: screen.getByRole("link", { name: "First" }).closest("ul")!,
    });
    expect(isOpen()).toBe(true);
    await userEvent.pointer({ keys: "[MouseLeft]", target: document.body });
    expect(isOpen()).toBe(false);
  });

  it("closes when a link is chosen", async () => {
    show();
    await userEvent.click(button());
    const link = screen.getByRole("link", { name: "First" });
    link.addEventListener("click", (event) => event.preventDefault());
    act(() => link.click());
    expect(isOpen()).toBe(false);
  });

  // The link is hidden with the list: without this, the focus of a keyboard user falls to the top of the page.
  it("gives the focus back to the button when a tool is chosen with the keyboard", async () => {
    show();
    await userEvent.tab();
    await userEvent.keyboard("{Enter}");
    await userEvent.tab();
    const link = screen.getByRole("link", { name: "First" });
    expect(link).toHaveFocus();
    link.addEventListener("click", (event) => event.preventDefault());
    await userEvent.keyboard("{Enter}");
    expect(isOpen()).toBe(false);
    expect(button()).toHaveFocus();
  });

  it("leaves the focus where a press of the mouse put it", async () => {
    show();
    await userEvent.click(button());
    const link = screen.getByRole("link", { name: "First" });
    link.addEventListener("click", (event) => event.preventDefault());
    await userEvent.click(link);
    expect(isOpen()).toBe(false);
    expect(button()).not.toHaveFocus();
  });

  it.each([
    ["/second", ["Second"]],
    ["/second/below", ["Second"]],
    ["/elsewhere", []],
  ])("on %s marks the button and the current tool %j", async (pathname, current) => {
    navigation.pathname = pathname;
    show();
    expect(button().getAttribute("aria-current")).toBe(current.length > 0 ? "true" : null);
    await userEvent.click(button());
    const marked = screen.getAllByRole("link").filter((link) => link.getAttribute("aria-current") === "page");
    expect(marked.map((link) => link.textContent)).toEqual(current);
  });

  it("has no accessibility violation, open or closed", async () => {
    const { container } = show();
    expect(await accessibilityFindings(container)).toEqual([]);
    await userEvent.click(button());
    expect(await accessibilityFindings(container)).toEqual([]);
  });
});

describe("the tools of this app", () => {
  it("each have a page that needs sign-in, and a name and an address of their own", () => {
    const pages = routes().map((route) => route.pattern);
    for (const { href, label } of TOOLS) {
      expect(pages, `${label}: no page at ${href}`).toContain(href);
      expect(isPublicPage(href), `${href} is public`).toBe(false);
    }
    expect(new Set(TOOLS.map((tool) => tool.href)).size).toBe(TOOLS.length);
    expect(new Set(TOOLS.map((tool) => tool.label)).size).toBe(TOOLS.length);
  });
});
