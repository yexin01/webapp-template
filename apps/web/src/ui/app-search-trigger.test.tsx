import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  appSearchInvoker,
  AppSearchTrigger,
  closeAppSearch,
  isSearchKey,
  openAppSearch,
  useAppSearchOpen,
} from "./app-search-trigger";
import { accessibilityFindings } from "./axe.testing";

/** What the platform says it is: the key differs on an Apple keyboard. */
function onPlatform(platform: string) {
  vi.spyOn(window.navigator, "platform", "get").mockReturnValue(platform);
}

/** The state of the search, as the dialog reads it. */
function Shown() {
  return <output>{useAppSearchOpen() ? "open" : "closed"}</output>;
}
const state = () => screen.getByRole("status").textContent;
const button = () => screen.getByRole("button", { name: "Search" });

function show(around: React.ReactNode = null) {
  return render(
    <>
      <AppSearchTrigger />
      <Shown />
      {around}
    </>,
  );
}

/** One press of a key, as the page hears it; answers whether its default action was taken away. */
function press(target: Element | Document, init: KeyboardEventInit): boolean {
  return !fireEvent.keyDown(target, { bubbles: true, cancelable: true, ...init });
}
const CTRL_K: KeyboardEventInit = { key: "k", code: "KeyK", ctrlKey: true };
const CMD_K: KeyboardEventInit = { key: "k", code: "KeyK", metaKey: true };

beforeEach(() => onPlatform("Win32"));
afterEach(() => {
  act(() => closeAppSearch());
  vi.restoreAllMocks();
});

describe("the header's search button", () => {
  it("is a button named Search that says it opens a dialog, and which key does the same", () => {
    show();
    expect(button()).toHaveAttribute("type", "button");
    expect(button()).toHaveAttribute("aria-haspopup", "dialog");
    expect(button()).toHaveAttribute("aria-keyshortcuts", "Control+K");
    // The key is shown to the eye; the name stays "Search".
    expect(button()).toHaveTextContent("Ctrl K");
  });

  it("names ⌘K on an Apple keyboard", () => {
    onPlatform("MacIntel");
    show();
    expect(button()).toHaveAttribute("aria-keyshortcuts", "Meta+K");
    expect(button()).toHaveTextContent("⌘K");
  });

  it("opens the search when it is pressed, with the mouse or with the keyboard", async () => {
    show();
    expect(state()).toBe("closed");
    await userEvent.click(button());
    expect(state()).toBe("open");
    act(() => closeAppSearch());
    button().focus();
    await userEvent.keyboard("{Enter}");
    expect(state()).toBe("open");
  });

  it("has no accessibility violation", async () => {
    const { container } = show();
    expect(await accessibilityFindings(container)).toEqual([]);
  });

  it("closes the search when it leaves the page (the user signed out)", () => {
    const { unmount } = render(<AppSearchTrigger />);
    render(<Shown />);
    act(() => openAppSearch());
    expect(state()).toBe("open");
    unmount();
    expect(state()).toBe("closed");
  });
});

describe("the search key", () => {
  it("opens the search from anywhere on the page, and takes the key from the browser", () => {
    show();
    expect(press(document.body, CTRL_K)).toBe(true);
    expect(state()).toBe("open");
  });

  it("closes the search when it is pressed again", () => {
    show();
    press(document.body, CTRL_K);
    expect(press(document.body, CTRL_K)).toBe(true);
    expect(state()).toBe("closed");
  });

  it("is ⌘K on an Apple keyboard, where Ctrl+K deletes to the end of a line", () => {
    onPlatform("MacIntel");
    show(<input aria-label="Name" />);
    expect(press(screen.getByLabelText("Name"), CTRL_K)).toBe(false);
    expect(state()).toBe("closed");
    expect(press(screen.getByLabelText("Name"), CMD_K)).toBe(true);
    expect(state()).toBe("open");
  });

  it("is Ctrl+K elsewhere, and not the Windows or Super key", () => {
    show();
    expect(press(document.body, CMD_K)).toBe(false);
    expect(state()).toBe("closed");
  });

  it("opens while typing in a text field or a text area, which have no use for the key", () => {
    show(
      <>
        <input aria-label="Name" />
        <textarea aria-label="Notes" />
      </>,
    );
    press(screen.getByLabelText("Name"), CTRL_K);
    expect(state()).toBe("open");
    act(() => closeAppSearch());
    press(screen.getByLabelText("Notes"), CTRL_K);
    expect(state()).toBe("open");
  });

  it("is left to a field that uses the key itself", () => {
    show(
      <input
        aria-label="Command"
        onKeyDown={(event) => {
          if (event.key === "k" && event.ctrlKey) event.preventDefault();
        }}
      />,
    );
    press(screen.getByLabelText("Command"), CTRL_K);
    expect(state()).toBe("closed");
  });

  it.each([
    [
      "an editor",
      <div key="e" contentEditable suppressContentEditableWarning aria-label="Editor" role="textbox" />,
    ],
    [
      "something inside an editor",
      <div key="e" contentEditable suppressContentEditableWarning>
        <span aria-label="Editor">text</span>
      </div>,
    ],
  ])("is left to %s, where it makes a link", (_what, editor) => {
    show(editor);
    expect(press(screen.getByLabelText("Editor"), CTRL_K)).toBe(false);
    expect(state()).toBe("closed");
  });

  it("opens from a part of an editor that is not edited", () => {
    show(
      <div contentEditable suppressContentEditableWarning>
        <div contentEditable={false}>
          <button type="button">Insert</button>
        </div>
      </div>,
    );
    press(screen.getByRole("button", { name: "Insert" }), CTRL_K);
    expect(state()).toBe("open");
  });

  it.each([
    ["a dialog element that is open", <dialog key="d" open aria-label="Other" />],
    ["a dialog", <div key="d" role="dialog" aria-label="Other" />],
    ["an alert dialog", <div key="d" role="alertdialog" aria-label="Other" />],
    ["something modal", <div key="d" aria-modal="true" aria-label="Other" />],
  ])("does nothing while %s is on the page", (_what, other) => {
    show(other);
    expect(press(document.body, CTRL_K)).toBe(false);
    expect(state()).toBe("closed");
  });

  it.each([
    ["a dialog element that is closed", <dialog key="d" aria-label="Other" />],
    ["a dialog that is hidden", <div key="d" role="dialog" aria-label="Other" hidden />],
    [
      "a dialog inside something hidden",
      <div key="d" aria-hidden="true">
        <div role="dialog" aria-label="Other" />
      </div>,
    ],
  ])("opens while %s is on the page", (_what, other) => {
    show(other);
    press(document.body, CTRL_K);
    expect(state()).toBe("open");
  });

  it("does nothing once the button has left the page", () => {
    const { unmount } = render(<AppSearchTrigger />);
    render(<Shown />);
    unmount();
    expect(press(document.body, CTRL_K)).toBe(false);
    expect(state()).toBe("closed");
  });

  it.each<[string, KeyboardEventInit, boolean]>([
    ["Ctrl+K", { key: "k", code: "KeyK", ctrlKey: true }, true],
    ["Ctrl+K with Caps Lock", { key: "K", code: "KeyK", ctrlKey: true }, true],
    // A layout without Latin letters: the key where K is.
    ["Ctrl and the key where K is, on a Cyrillic layout", { key: "л", code: "KeyK", ctrlKey: true }, true],
    // A Latin layout that puts another letter there, and K elsewhere: the letter counts.
    ["Ctrl+T on Dvorak, the key where K is on QWERTY", { key: "t", code: "KeyK", ctrlKey: true }, false],
    ["Ctrl+K on Dvorak", { key: "k", code: "KeyV", ctrlKey: true }, true],
    ["K alone", { key: "k", code: "KeyK" }, false],
    ["Ctrl+Shift+K", { key: "K", code: "KeyK", ctrlKey: true, shiftKey: true }, false],
    ["Ctrl+Alt+K (AltGr)", { key: "k", code: "KeyK", ctrlKey: true, altKey: true }, false],
    ["Ctrl+⌘+K", { key: "k", code: "KeyK", ctrlKey: true, metaKey: true }, false],
    ["Ctrl+K held down", { key: "k", code: "KeyK", ctrlKey: true, repeat: true }, false],
    [
      "Ctrl+K while a character is being composed",
      { key: "k", code: "KeyK", ctrlKey: true, isComposing: true },
      false,
    ],
    ["Ctrl+J", { key: "j", code: "KeyJ", ctrlKey: true }, false],
  ])("%s is the key: %s", (_name, init, expected) => {
    expect(isSearchKey(new KeyboardEvent("keydown", init), false)).toBe(expected);
  });

  it.each<[string, KeyboardEventInit, boolean]>([
    ["⌘K", { key: "k", code: "KeyK", metaKey: true }, true],
    ["Ctrl+K", { key: "k", code: "KeyK", ctrlKey: true }, false],
    ["⌘⇧K", { key: "K", code: "KeyK", metaKey: true, shiftKey: true }, false],
    ["⌘⌥K", { key: "˚", code: "KeyK", metaKey: true, altKey: true }, false],
  ])("on an Apple keyboard, %s is the key: %s", (_name, init, expected) => {
    expect(isSearchKey(new KeyboardEvent("keydown", init), true)).toBe(expected);
  });
});

describe("where the keyboard goes back to", () => {
  it("is what had it when the search opened", () => {
    show(<input aria-label="Name" />);
    screen.getByLabelText("Name").focus();
    act(() => openAppSearch());
    expect(appSearchInvoker()).toBe(screen.getByLabelText("Name"));
  });

  it("is the header's button when nothing had it", () => {
    show();
    act(() => openAppSearch());
    expect(appSearchInvoker()).toBe(button());
  });

  it("is the header's button when what had it has left the page", () => {
    const { rerender } = render(
      <>
        <AppSearchTrigger />
        <input aria-label="Name" />
      </>,
    );
    screen.getByLabelText("Name").focus();
    act(() => openAppSearch());
    rerender(<AppSearchTrigger />);
    expect(appSearchInvoker()).toBe(button());
  });

  it("is nowhere when the button is not on the page either", () => {
    act(() => openAppSearch());
    expect(appSearchInvoker()).toBeNull();
  });

  it("is not changed by opening a search that is open", () => {
    show(<input aria-label="Name" />);
    act(() => openAppSearch());
    screen.getByLabelText("Name").focus();
    act(() => openAppSearch());
    expect(appSearchInvoker()).toBe(button());
  });
});
