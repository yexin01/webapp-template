import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { AppSearchTrigger, closeAppSearch, openAppSearch } from "@/ui/app-search-trigger";
import { accessibilityFindings } from "@/ui/axe.testing";

import { AppSearchDialog } from "./app-search-dialog";

/**
 * The search box as a dialog and as a combobox (FIND-06), after the WAI-ARIA Authoring Practices' patterns
 * Dialog (Modal) and Combobox: how it opens and closes, where the keyboard is and goes, and how the keys move
 * through the hits. What it asks and what it says is in app-search-asking.test.tsx.
 */
const api = vi.hoisted(() => ({ appSearch: vi.fn() }));
const world = vi.hoisted(() => ({
  userId: "user_1" as string | null,
  pathname: "/dashboard",
  // What the mocked useApi throws, for a box that fails while it renders.
  broken: undefined as unknown,
}));
const router = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("@/lib/api/use-api", () => ({
  useApi: () => {
    if (world.broken !== undefined) throw world.broken;
    return api;
  },
}));
vi.mock("next/navigation", () => ({ usePathname: () => world.pathname, useRouter: () => router }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: world.userId }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: null, membership: null }),
}));
vi.mock("@/lib/error-reporting", () => ({ reportError: vi.fn() }));

type Hit = Schemas["AppSearchHit"];
type Group = Schemas["AppSearchGroup"];

const hit = (id: string, title: string, path = "/dashboard"): Hit => ({
  id,
  title,
  snippet: "",
  path,
  updated_at: "2026-12-01T00:00:00Z",
});
const group = (kind: string, label: string, hits: Hit[]): Group => ({
  kind,
  label,
  hits,
  more: false,
  failed: false,
});
/** Two kinds, three hits: Roadmap and Road trip are projects, Road notes is a note. */
const FOUND: Schemas["AppSearchResponse"] = {
  groups: [
    group("projects", "Projects", [hit("p1", "Roadmap"), hit("p2", "Road trip")]),
    group("notes", "Notes", [hit("n1", "Road notes", "/notes")]),
  ],
};

/** A page as the root layout makes it: a way past the header, the header with the button, the content, the dialog. */
function Page({ extra = null }: { extra?: React.ReactNode }) {
  return (
    <>
      <a href="#main">Skip to content</a>
      <header>
        <AppSearchTrigger />
      </header>
      <main id="main" tabIndex={-1}>
        <input aria-label="Project name" />
        {extra}
      </main>
      <AppSearchDialog />
    </>
  );
}

const trigger = () => screen.getByRole("button", { name: "Search" });
const dialog = () => screen.getByRole("dialog", { name: "Search" });
const isOpen = () => screen.queryByRole("dialog") !== null;
const box = () => screen.getByRole("combobox", { name: "Search" });
const closeButton = () => within(dialog()).getByRole("button", { name: "Close" });
const options = () => screen.queryAllByRole("option");
/** The hit the arrow keys are on, by what the field says (aria-activedescendant); null when none is. */
function chosen(): string | null {
  const id = box().getAttribute("aria-activedescendant");
  if (id === null) return null;
  const option = document.getElementById(id);
  expect(option, "aria-activedescendant names an element of the list").not.toBeNull();
  expect(option).toHaveAttribute("aria-selected", "true");
  return option?.textContent ?? null;
}
/** One key in the field; answers whether the field kept the key for itself (its default action was left alone). */
const key = (name: string, init: KeyboardEventInit = {}) => fireEvent.keyDown(box(), { key: name, ...init });
const CTRL_K: KeyboardEventInit = { key: "k", code: "KeyK", ctrlKey: true };

/** Opens the search by its button, types, and waits for the hits. */
async function searched(text = "ro", page: React.ReactNode = <Page />) {
  const view = render(page);
  await userEvent.click(trigger());
  await userEvent.type(box(), text);
  await screen.findAllByRole("option");
  return view;
}

beforeEach(() => {
  world.userId = "user_1";
  world.pathname = "/dashboard";
  world.broken = undefined;
  router.push.mockReset();
  api.appSearch.mockReset().mockResolvedValue(FOUND);
  vi.spyOn(window.navigator, "platform", "get").mockReturnValue("Win32");
});
afterEach(() => {
  act(() => closeAppSearch());
  vi.restoreAllMocks();
});

describe("opening and closing", () => {
  it("is not on the page until it is opened, and asks nothing", () => {
    render(<Page />);
    expect(isOpen()).toBe(false);
    expect(api.appSearch).not.toHaveBeenCalled();
  });

  it("opens on the header's button as a modal dialog named Search, with the keyboard in its field", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    expect(dialog()).toHaveAttribute("aria-modal", "true");
    expect(box()).toHaveFocus();
    expect(box()).toHaveValue("");
    // The title is the field's label too: a press on it puts the keyboard in the field.
    expect(within(dialog()).getByRole("heading", { level: 2, name: "Search" })).toBeInTheDocument();
  });

  it("opens on the key from anywhere on the page, and closes on the key", () => {
    render(<Page />);
    fireEvent.keyDown(screen.getByLabelText("Project name"), CTRL_K);
    expect(box()).toHaveFocus();
    fireEvent.keyDown(box(), CTRL_K);
    expect(isOpen()).toBe(false);
  });

  it("does not open on the key while another dialog is open", () => {
    render(<Page extra={<div role="dialog" aria-label="Rename the project" />} />);
    fireEvent.keyDown(document.body, CTRL_K);
    expect(screen.queryByRole("dialog", { name: "Search" })).toBeNull();
  });

  it("is not shown to a visitor who is not signed in", () => {
    world.userId = null;
    render(<Page />);
    act(() => openAppSearch());
    expect(isOpen()).toBe(false);
  });

  it("closes on Escape, wherever the keyboard is in it", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    await userEvent.keyboard("{Escape}");
    expect(isOpen()).toBe(false);

    await userEvent.click(trigger());
    closeButton().focus();
    await userEvent.keyboard("{Escape}");
    expect(isOpen()).toBe(false);
  });

  it("leaves Escape to a character that is being composed", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    fireEvent.keyDown(box(), { key: "Escape", isComposing: true });
    expect(isOpen()).toBe(true);
  });

  // Safari ends the composition before it sends the key that ended it: that keydown says it is not composing, and
  // has the key code 229.
  it("leaves the Escape that cancelled a composition to the input method, as Safari sends it", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    await userEvent.type(box(), "ro");
    fireEvent.keyDown(box(), { key: "Escape", keyCode: 229 });
    expect(isOpen()).toBe(true);
    expect(box()).toHaveValue("ro");
  });

  it("closes on its Close button", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    await userEvent.click(closeButton());
    expect(isOpen()).toBe(false);
  });

  it("closes on a press on what dims the page, and not on a press inside the dialog", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    await userEvent.pointer({ keys: "[MouseLeft]", target: dialog() });
    await userEvent.pointer({
      keys: "[MouseLeft]",
      target: screen.getByText(/^Type at least two characters/),
    });
    expect(isOpen()).toBe(true);
    await userEvent.pointer({ keys: "[MouseLeft]", target: dialog().parentElement! });
    expect(isOpen()).toBe(false);
  });

  // jsdom lays nothing out, so it cannot show what lies under a finger: what holds a tap back from the page is
  // that the box is still there when the browser makes the click of that tap.
  it("closes at the click of a press beside the box, not as the press begins, so the tap presses nothing else", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    const beside = dialog().parentElement!;
    fireEvent.pointerDown(beside);
    expect(isOpen()).toBe(true);
    fireEvent.click(beside);
    expect(isOpen()).toBe(false);
  });

  it("stays open when a press that began in the box is let go beside it, as a selection dragged out of the field is", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    const beside = dialog().parentElement!;
    // The browser gives the click of such a drag to what holds both of its ends: what dims the page.
    fireEvent.pointerDown(box());
    fireEvent.click(beside);
    expect(isOpen()).toBe(true);
    // The next press that begins beside the box closes it all the same.
    fireEvent.pointerDown(beside);
    fireEvent.click(beside);
    expect(isOpen()).toBe(false);
  });

  it("closes when the page under it becomes another one (back or forward in the browser)", async () => {
    const { rerender } = render(<Page />);
    await userEvent.click(trigger());
    world.pathname = "/notes";
    rerender(<Page />);
    expect(isOpen()).toBe(false);
  });

  it("shows a message in the dialog when the box fails while it renders, and still closes", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined); // React logs what the boundary caught
    world.broken = new Error("boom");
    render(<Page />);
    await userEvent.click(trigger());
    expect(within(dialog()).getByRole("alert")).toHaveTextContent("Something went wrong");
    // There is no field: the keyboard is on Close, inside the dialog.
    expect(closeButton()).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    expect(isOpen()).toBe(false);
    expect(trigger()).toHaveFocus();
  });
});

describe("the keyboard and the rest of the page", () => {
  it("makes the rest of the page inert while it is open, and gives it back when it closes", async () => {
    const { container } = render(
      <>
        <aside inert>Was inert before</aside>
        <Page />
      </>,
    );
    const rest = () =>
      [...container.children].filter((element) => !element.contains(screen.queryByRole("dialog")));
    const inert = () => [...container.children].filter((element) => element.hasAttribute("inert"));
    expect(inert().map((element) => element.tagName)).toEqual(["ASIDE"]);

    await userEvent.click(trigger());
    // The way past the header, the header, the content, and what was inert already: everything but the dialog.
    expect(rest().map((element) => element.tagName)).toEqual(["ASIDE", "A", "HEADER", "MAIN"]);
    expect(inert()).toEqual(rest());
    // Up to the body: what stands beside the element that holds the page is set aside too.
    expect(container).not.toHaveAttribute("inert");
    expect(dialog().closest("[inert]")).toBeNull();

    await userEvent.keyboard("{Escape}");
    expect(inert().map((element) => element.tagName)).toEqual(["ASIDE"]);
  });

  it("sets aside what stands beside the element that holds it, up to the body", async () => {
    const beside = document.createElement("div");
    document.body.append(beside);
    try {
      render(<Page />);
      await userEvent.click(trigger());
      expect(beside).toHaveAttribute("inert");
      expect(document.body).not.toHaveAttribute("inert");
      await userEvent.keyboard("{Escape}");
      expect(beside).not.toHaveAttribute("inert");
    } finally {
      beside.remove();
    }
  });

  it("keeps Tab and Shift+Tab inside the dialog", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    expect(box()).toHaveFocus();
    await userEvent.tab();
    expect(closeButton()).toHaveFocus();
    await userEvent.tab();
    expect(box()).toHaveFocus();
    await userEvent.tab({ shift: true });
    expect(closeButton()).toHaveFocus();
    await userEvent.tab({ shift: true });
    expect(box()).toHaveFocus();
  });

  it("never stops Tab at a hit: the arrow keys move through those", async () => {
    await searched();
    for (const option of options()) {
      expect(option.tagName).toBe("A");
      expect(option).toHaveAttribute("tabindex", "-1");
    }
    await userEvent.tab();
    expect(closeButton()).toHaveFocus();
    await userEvent.tab();
    expect(box()).toHaveFocus();
  });

  it("keeps the keys working after a press on the dialog's edge, which takes the keyboard", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    dialog().focus();
    expect(dialog()).toHaveFocus();
    await userEvent.tab();
    expect(closeButton()).toHaveFocus();
    dialog().focus();
    await userEvent.tab({ shift: true });
    expect(box()).toHaveFocus();
    dialog().focus();
    await userEvent.keyboard("{Escape}");
    expect(isOpen()).toBe(false);
  });

  it("brings the keyboard back into the dialog if it ever is outside it", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    act(() => (document.activeElement as HTMLElement).blur());
    expect(document.body).toHaveFocus();
    await userEvent.tab();
    expect(closeButton()).toHaveFocus();
  });

  it("gives the keyboard back to the header's button, which opened it", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    await userEvent.keyboard("{Escape}");
    expect(trigger()).toHaveFocus();
  });

  it("gives the keyboard back to what had it when the key opened it", async () => {
    render(<Page />);
    const name = screen.getByLabelText("Project name");
    name.focus();
    fireEvent.keyDown(name, CTRL_K);
    expect(box()).toHaveFocus();
    await userEvent.click(closeButton());
    expect(name).toHaveFocus();
  });

  it("gives the keyboard to the header's button when what had it has left the page", async () => {
    const { rerender } = render(<Page extra={<button type="button">Delete</button>} />);
    const gone = screen.getByRole("button", { name: "Delete" });
    gone.focus();
    fireEvent.keyDown(gone, CTRL_K);
    rerender(<Page />);
    await userEvent.keyboard("{Escape}");
    expect(trigger()).toHaveFocus();
  });

  it("takes the keyboard to the content of the page after a hit was opened", async () => {
    await searched();
    await userEvent.keyboard("{ArrowDown}{Enter}");
    expect(isOpen()).toBe(false);
    expect(screen.getByRole("main")).toHaveFocus();
  });

  it("gives the keyboard back to what opened it after a hit, on a page with no content to take it", async () => {
    render(
      <>
        <AppSearchTrigger />
        <AppSearchDialog />
      </>,
    );
    await userEvent.click(trigger());
    await userEvent.type(box(), "ro");
    await screen.findAllByRole("option");
    await userEvent.keyboard("{ArrowDown}{Enter}");
    expect(isOpen()).toBe(false);
    expect(trigger()).toHaveFocus();
  });
});

describe("the combobox", () => {
  it("is a combobox with a list that is not shown before there is a hit", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    expect(box()).toHaveAttribute("aria-autocomplete", "list");
    expect(box()).toHaveAttribute("aria-expanded", "false");
    expect(box()).not.toHaveAttribute("aria-activedescendant");
    const list = document.getElementById(box().getAttribute("aria-controls") ?? "");
    expect(list).toHaveAttribute("role", "listbox");
    expect(list).not.toBeVisible();
    expect(box()).toHaveAccessibleDescription(/^Type at least two characters\./);
    // What the API reads at most; text somebody types can be in any script and direction.
    expect(box()).toHaveAttribute("maxlength", "1000");
    expect(box()).toHaveAttribute("dir", "auto");
    expect(box()).toHaveAttribute("autocomplete", "off");
  });

  it("lists the hits grouped by kind, with no hit chosen", async () => {
    await searched();
    expect(box()).toHaveAttribute("aria-expanded", "true");
    const list = screen.getByRole("listbox", { name: "Results" });
    expect(list.id).toBe(box().getAttribute("aria-controls"));
    const groups = within(list).getAllByRole("group");
    // Each group is named by the label of its kind.
    const [projects, notes] = [
      screen.getByRole("group", { name: "Projects" }),
      screen.getByRole("group", { name: "Notes" }),
    ];
    expect(groups).toEqual([projects, notes]);
    expect(
      within(projects)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["Roadmap", "Road trip"]);
    expect(
      within(notes)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["Road notes"]);
    expect(options().map((option) => option.getAttribute("aria-selected"))).toEqual([
      "false",
      "false",
      "false",
    ]);
    expect(chosen()).toBeNull();
    expect(box()).toHaveFocus();
  });

  it("moves through the hits with the arrow keys, across the groups, and the keyboard stays in the field", async () => {
    await searched();
    const down = () => key("ArrowDown");
    const up = () => key("ArrowUp");

    expect(down()).toBe(false); // the field does not also move its caret
    expect(chosen()).toBe("Roadmap");
    down();
    expect(chosen()).toBe("Road trip");
    down();
    expect(chosen()).toBe("Road notes"); // the first hit of the next kind
    down();
    expect(chosen()).toBe("Road notes"); // the last hit: it stays
    up();
    expect(chosen()).toBe("Road trip");
    up();
    up();
    expect(chosen()).toBeNull(); // from the first hit back to the field
    up();
    expect(chosen()).toBe("Road notes"); // from the field, up is the last hit
    expect(options().filter((option) => option.getAttribute("aria-selected") === "true")).toHaveLength(1);
    expect(box()).toHaveFocus();
  });

  it("goes to the first and the last hit with Home and End, once a hit is chosen", async () => {
    await searched();
    key("ArrowDown");
    expect(key("End")).toBe(false);
    expect(chosen()).toBe("Road notes");
    expect(key("Home")).toBe(false);
    expect(chosen()).toBe("Roadmap");
  });

  it("leaves Home and End to the field while no hit is chosen: they move the caret in what was typed", async () => {
    await searched();
    expect(key("Home")).toBe(true);
    expect(key("End")).toBe(true);
    expect(chosen()).toBeNull();
  });

  it("gives the keys back to the field on the left and right arrows, and when something is typed", async () => {
    await searched();
    key("ArrowDown");
    expect(key("ArrowLeft")).toBe(true); // the caret moves
    expect(chosen()).toBeNull();
    key("ArrowDown");
    expect(key("ArrowRight")).toBe(true);
    expect(chosen()).toBeNull();

    key("ArrowDown");
    expect(chosen()).toBe("Roadmap");
    await userEvent.type(box(), "a");
    expect(chosen()).toBeNull();
  });

  it.each<[string, KeyboardEventInit]>([
    ["Shift", { shiftKey: true }],
    ["Alt", { altKey: true }],
    ["Ctrl", { ctrlKey: true }],
    ["⌘", { metaKey: true }],
  ])("leaves the keys to the field when %s is held", async (_name, modifier) => {
    await searched();
    for (const name of ["ArrowDown", "ArrowUp", "Home", "End", "Enter"]) {
      expect(key(name, modifier)).toBe(true);
    }
    expect(chosen()).toBeNull();
    expect(router.push).not.toHaveBeenCalled();
    expect(isOpen()).toBe(true);
  });

  it("leaves the keys to a character that is being composed", async () => {
    await searched();
    key("ArrowDown");
    expect(key("ArrowDown", { isComposing: true })).toBe(true);
    expect(key("Enter", { isComposing: true })).toBe(true);
    // The same keys as Safari sends the one that ended a composition: not composing, and the key code 229.
    expect(key("ArrowDown", { keyCode: 229 })).toBe(true);
    expect(key("Enter", { keyCode: 229 })).toBe(true);
    expect(chosen()).toBe("Roadmap");
    expect(router.push).not.toHaveBeenCalled();
  });

  it("does nothing on the arrow keys while there is no hit", async () => {
    render(<Page />);
    await userEvent.click(trigger());
    for (const name of ["ArrowDown", "ArrowUp", "Home", "End", "Enter"]) expect(key(name)).toBe(true);
    expect(chosen()).toBeNull();
  });

  it("opens the chosen hit on Enter, and closes", async () => {
    await searched();
    key("ArrowDown");
    key("ArrowDown");
    key("ArrowDown");
    expect(key("Enter")).toBe(false);
    expect(router.push).toHaveBeenCalledExactlyOnceWith("/notes");
    expect(isOpen()).toBe(false);
  });

  it("does nothing on Enter while no hit is chosen", async () => {
    await searched();
    expect(key("Enter")).toBe(true);
    expect(router.push).not.toHaveBeenCalled();
    expect(isOpen()).toBe(true);
  });

  it("opens a hit that is pressed as the link it is, and closes", async () => {
    await searched();
    const link = screen.getByRole("option", { name: "Road notes" });
    expect(link).toHaveAttribute("href", "/notes");
    link.addEventListener("click", (event) => event.preventDefault()); // jsdom does not navigate
    await userEvent.click(link);
    expect(isOpen()).toBe(false);
    // The link went to its page itself.
    expect(router.push).not.toHaveBeenCalled();
    expect(screen.getByRole("main")).toHaveFocus();
  });

  it.each<[string, MouseEventInit]>([
    ["Ctrl", { ctrlKey: true }],
    ["⌘", { metaKey: true }],
    ["Shift", { shiftKey: true }],
    ["the middle button", { button: 1 }],
  ])(
    "stays open when a hit is pressed with %s, which opens it in another tab or window",
    async (_name, init) => {
      await searched();
      const link = screen.getByRole("option", { name: "Roadmap" });
      link.addEventListener("click", (event) => event.preventDefault());
      fireEvent.click(link, init);
      expect(isOpen()).toBe(true);
    },
  );

  it("has no accessibility violation: before a hit, with the hits, and with one chosen", async () => {
    const { baseElement } = render(<Page />);
    await userEvent.click(trigger());
    expect(await accessibilityFindings(baseElement)).toEqual([]);
    await userEvent.type(box(), "ro");
    await screen.findAllByRole("option");
    expect(await accessibilityFindings(baseElement)).toEqual([]);
    key("ArrowDown");
    expect(chosen()).toBe("Roadmap");
    expect(await accessibilityFindings(baseElement)).toEqual([]);
  });
});
