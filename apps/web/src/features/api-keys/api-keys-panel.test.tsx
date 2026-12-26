import { readFileSync } from "node:fs";
import path from "node:path";

import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Activity } from "react";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

import { ApiKeysPanel } from "./api-keys-panel";
import { KeyForm } from "./key-form";
import { NewKey } from "./new-key";

const api = vi.hoisted(() => ({
  listApiKeys: vi.fn(),
  createApiKey: vi.fn(),
  deleteApiKey: vi.fn(),
}));
const clerk = vi.hoisted(() => ({
  userId: "user_1",
  organization: null as { id: string; name: string } | null,
}));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/api-keys" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: clerk.userId }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: clerk.organization, membership: null }),
}));

/** Made for the run: no literal in this file has the shape of a key. */
const KEY = ["uak", "a".repeat(49)].join("_");

function key(over: Partial<Schemas["ApiKeyView"]> = {}): Schemas["ApiKeyView"] {
  return {
    id: "k1",
    name: "Nightly export",
    scopes: ["project:create", "project:read"],
    organization_scoped: false,
    start: "uak_abcd",
    last_four: "wxyz",
    created_at: "2026-10-01T12:00:00Z",
    expires_at: "2026-12-30T12:00:00Z",
    last_used_at: null,
    expired: false,
    mine: true,
    ...over,
  };
}

function page(
  items: Schemas["ApiKeyView"][],
  over: Partial<Schemas["ApiKeyPage"]> = {},
): Schemas["ApiKeyPage"] {
  return {
    items,
    next_cursor: null,
    can: { create: true, manage_all: false },
    scopes: ["project:create", "project:read"],
    enabled: true,
    ...over,
  };
}

const made = (name: string): Schemas["CreatedApiKey"] => ({
  key: KEY,
  api_key: key({ id: "k9", name, scopes: ["project:read"] }),
});

beforeEach(() => {
  clerk.userId = "user_1";
  clerk.organization = null;
  api.listApiKeys.mockReset().mockResolvedValue(page([key()]));
  api.createApiKey.mockReset().mockImplementation(async (_orgId: string | null, body) => made(body.name));
  api.deleteApiKey.mockReset().mockResolvedValue(undefined);
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

async function renderPanel() {
  const view = render(<ApiKeysPanel />);
  await screen.findByText("Nightly export");
  return view;
}

const status = () => screen.getAllByRole("status").find((element) => element.tagName === "P");

async function makeKey(name = "ci") {
  await userEvent.type(screen.getByLabelText("Name of the new key"), name);
  await userEvent.click(screen.getByRole("checkbox", { name: "project:read" }));
  await userEvent.click(screen.getByRole("button", { name: "Make key" }));
}

describe("API keys panel", () => {
  it("lists a key by what tells it apart, never by the key itself", async () => {
    await renderPanel();
    const [item] = screen.getAllByRole("listitem");
    expect(item).toHaveTextContent("uak_abcd…wxyz");
    expect(item).toHaveTextContent("Personal");
    expect(item).toHaveTextContent("Scopes: project:createproject:read");
    expect(item).toHaveTextContent("Last used never");
    expect(item).toHaveTextContent(new Date("2026-12-30T12:00:00Z").toLocaleDateString());
    expect(screen.queryByText("Expired")).not.toBeInTheDocument();
    expect(item).not.toHaveTextContent("yours"); // whose key it is goes without saying in one's own workspace
  });

  it("links the reference of what a key can call", async () => {
    await renderPanel();
    expect(screen.getByRole("link", { name: "API reference" })).toHaveAttribute(
      "href",
      "/api-keys/reference",
    );
  });

  it("says whose key it is in an organization, and marks an expired one", async () => {
    clerk.organization = { id: "org_1", name: "Acme" };
    api.listApiKeys.mockResolvedValue(
      page([
        key({ organization_scoped: true, mine: false, expired: true, last_used_at: "2026-10-02T12:00:00Z" }),
      ]),
    );
    await renderPanel();
    expect(screen.getByRole("heading", { name: "Keys of this organization" })).toBeInTheDocument();
    const [item] = screen.getAllByRole("listitem");
    expect(item).toHaveTextContent("Organization, a member's");
    const on = (value: string) => new Date(value).toLocaleDateString();
    expect(within(item!).getByText("Expired", { selector: "span" })).toBeInTheDocument();
    expect(item).toHaveTextContent(
      `Created ${on("2026-10-01T12:00:00Z")}. Last used ${on("2026-10-02T12:00:00Z")}. ` +
        `Expired ${on("2026-12-30T12:00:00Z")}.`,
    );
    expect(api.listApiKeys).toHaveBeenCalledWith("org_1", null, expect.anything());
  });

  it("offers as scopes what the server says the caller holds, with 90 days chosen", async () => {
    await renderPanel();
    const boxes = screen.getAllByRole("checkbox");
    expect(boxes.map((box) => box.parentElement?.textContent)).toEqual(["project:create", "project:read"]);
    expect(boxes.every((box) => !(box as HTMLInputElement).checked)).toBe(true);
    const lifetime = screen.getByLabelText("Expires after") as HTMLSelectElement;
    expect([...lifetime.options].map((option) => option.value)).toEqual(["30", "90", "365"]);
    expect(lifetime.value).toBe("90");
  });

  it("asks for a name and a scope before it sends anything", async () => {
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Make key" }));
    expect(screen.getByText("Enter a name, such as the program that will use the key.")).toBeInTheDocument();
    expect(screen.getByText("Choose at least one scope.")).toBeInTheDocument();
    expect(api.createApiKey).not.toHaveBeenCalled();
  });

  it("sends the name, the scopes and the lifetime chosen", async () => {
    await renderPanel();
    await userEvent.selectOptions(screen.getByLabelText("Expires after"), "365");
    await makeKey("  ci  ");
    expect(api.createApiKey).toHaveBeenCalledWith(null, {
      name: "ci",
      scopes: ["project:read"],
      expires_in_days: 365,
    });
  });

  it("shows a new key once, with a copy button and an example that does not hold it", async () => {
    const user = userEvent.setup();
    await renderPanel();
    await makeKey();
    expect(screen.getByRole("heading", { name: "Your new key ci" })).toHaveFocus();
    expect(screen.getByRole("textbox", { name: "Your new key ci" })).toHaveValue(KEY);
    expect(screen.getByText(/Whoever holds it can act for you/)).toHaveTextContent("it is not shown again");
    const example = document.querySelector("pre")?.textContent ?? "";
    expect(example).toContain(`${window.location.origin}/api/v1/api-keys/current`);
    expect(example).toContain("Bearer $API_KEY");
    expect(example).not.toContain(KEY);
    // Pasted as it stands into an interactive shell. zsh, the shell of macOS, reads a "#" after a command as words
    // of that command, and an apostrophe in such a "comment" leaves the whole example waiting for its closing quote.
    expect(example.split("\n")[0]).toBe("read -rs API_KEY");
    expect(example).not.toContain("#");
    expect(screen.getByText(/paste the key and press Enter/)).toBeInTheDocument();
    expect(status()).toHaveTextContent("Made “ci”. Copy the key now: it is not shown again.");
    expect(screen.getAllByRole("listitem")[0]).toHaveTextContent("ci");

    await user.click(screen.getByRole("button", { name: "Copy key" }));
    expect(await window.navigator.clipboard.readText()).toBe(KEY);
    expect(status()).toHaveTextContent("Copied the key.");

    await userEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByDisplayValue(KEY)).not.toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain(KEY);
    expect(screen.getByRole("heading", { name: "Your keys" })).toHaveFocus();
  });

  it("wraps the example rather than scrolling it, which the keyboard could not do", () => {
    // jsdom lays nothing out. At 320 px the block scrolled sideways and could not be focused (axe,
    // scrollable-region-focusable, in Chromium); the reference's blocks wrap.
    const css = readFileSync(path.join(import.meta.dirname, "api-keys.module.css"), "utf8");
    const rule = /\.example\s*\{([^}]*)\}/.exec(css)?.[1] ?? "";
    expect(rule).toContain("white-space: pre-wrap");
    expect(rule).toContain("overflow-wrap: anywhere");
    expect(rule).not.toContain("overflow-x");
  });

  it("says so when the key cannot be copied", async () => {
    // setup() gives the window a clipboard to refuse with.
    const user = userEvent.setup();
    await renderPanel();
    await makeKey();
    vi.spyOn(window.navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
    await user.click(screen.getByRole("button", { name: "Copy key" }));
    expect(status()).toHaveTextContent("Could not copy. Select the key and copy it by hand.");
  });

  it("drops the key when the page is left", async () => {
    await renderPanel();
    await makeKey();
    act(() => window.dispatchEvent(new Event("pagehide")));
    expect(screen.queryByDisplayValue(KEY)).not.toBeInTheDocument();
  });

  // With cacheComponents, Next.js keeps a page that was left hidden in an <Activity>: its state stays.
  it("drops the key when the page is hidden without being left", async () => {
    const panel = (mode: "visible" | "hidden") => (
      <Activity mode={mode}>
        <ApiKeysPanel />
      </Activity>
    );
    const view = render(panel("visible"));
    await screen.findByText("Nightly export");
    await makeKey();
    view.rerender(panel("hidden"));
    view.rerender(panel("visible"));
    expect(await screen.findByText("Nightly export")).toBeInTheDocument();
    expect(screen.queryByDisplayValue(KEY)).not.toBeInTheDocument();
  });

  it("drops a key made for one tenant when the tenant changes", async () => {
    const view = await renderPanel();
    await makeKey();
    clerk.organization = { id: "org_1", name: "Acme" };
    view.rerender(<ApiKeysPanel />);
    await waitFor(() => expect(api.listApiKeys).toHaveBeenCalledWith("org_1", null, expect.anything()));
    expect(screen.queryByDisplayValue(KEY)).not.toBeInTheDocument();
  });

  it("revokes after a confirmation that says what follows", async () => {
    await renderPanel();
    vi.spyOn(window, "confirm").mockReturnValue(false);
    await userEvent.click(screen.getByRole("button", { name: "Revoke Nightly export" }));
    expect(window.confirm).toHaveBeenCalledWith(
      "Revoke “Nightly export”? Programs that use it are refused at once. This cannot be undone.",
    );
    expect(api.deleteApiKey).not.toHaveBeenCalled();

    vi.spyOn(window, "confirm").mockReturnValue(true);
    await userEvent.click(screen.getByRole("button", { name: "Revoke Nightly export" }));
    expect(api.deleteApiKey).toHaveBeenCalledWith(null, "k1");
    expect(status()).toHaveTextContent("Revoked “Nightly export”.");
    expect(screen.queryByRole("listitem")).not.toBeInTheDocument();
    expect(screen.getByText("No keys yet")).toBeInTheDocument();
  });

  it("takes the new key off the screen when it is revoked", async () => {
    await renderPanel();
    await makeKey();
    await userEvent.click(screen.getByRole("button", { name: "Revoke ci" }));
    await waitFor(() => expect(screen.queryByDisplayValue(KEY)).not.toBeInTheDocument());
  });

  it("clears the form once the key is made", async () => {
    await renderPanel();
    await userEvent.selectOptions(screen.getByLabelText("Expires after"), "365");
    await makeKey();
    expect(screen.getByLabelText("Name of the new key")).toHaveValue("");
    expect(screen.getByRole("checkbox", { name: "project:read" })).not.toBeChecked();
    expect(screen.getByLabelText("Expires after")).toHaveValue("90");
  });

  it("takes a name of 120 characters as the server counts them, and not one more", async () => {
    await renderPanel();
    await userEvent.click(screen.getByRole("checkbox", { name: "project:read" }));
    const field = screen.getByLabelText("Name of the new key");
    await userEvent.click(field);
    await userEvent.paste("x".repeat(121));
    await userEvent.click(screen.getByRole("button", { name: "Make key" }));
    expect(screen.getByText("Use at most 120 characters.")).toBeInTheDocument();
    expect(api.createApiKey).not.toHaveBeenCalled();

    await userEvent.clear(field);
    await userEvent.paste("😀".repeat(120)); // 240 units of UTF-16
    await userEvent.click(screen.getByRole("button", { name: "Make key" }));
    expect(api.createApiKey).toHaveBeenCalledWith(null, expect.objectContaining({ name: "😀".repeat(120) }));
  });

  it("sends no scope whose box was unchecked again", async () => {
    await renderPanel();
    await userEvent.click(screen.getByRole("checkbox", { name: "project:read" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "project:read" }));
    await userEvent.type(screen.getByLabelText("Name of the new key"), "ci");
    await userEvent.click(screen.getByRole("button", { name: "Make key" }));
    expect(screen.getByText("Choose at least one scope.")).toBeInTheDocument();
    expect(api.createApiKey).not.toHaveBeenCalled();
  });

  it("revokes once, however long it takes", async () => {
    api.deleteApiKey.mockReturnValue(new Promise(() => undefined));
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Revoke Nightly export" }));
    expect(screen.getByRole("button", { name: /Nightly export/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Nightly export/ })).toHaveTextContent("Revoking…");
  });

  it("says that keys are turned off, and offers no form", async () => {
    api.listApiKeys.mockResolvedValue(
      page([key()], { enabled: false, can: { create: false, manage_all: false } }),
    );
    await renderPanel();
    expect(screen.getByText(/API keys are turned off on this server/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Make key" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Revoke Nightly export" })).toBeEnabled();
  });

  it("offers no form to a caller who may not make a key", async () => {
    api.listApiKeys.mockResolvedValue(page([], { can: { create: false, manage_all: false } }));
    render(<ApiKeysPanel />);
    expect(await screen.findByText("No keys yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Make key" })).not.toBeInTheDocument();
    expect(screen.queryByText(/Make one above/)).not.toBeInTheDocument();
  });

  it("shows the server's refusal of a name next to it, and keeps what was typed", async () => {
    api.createApiKey.mockRejectedValue(
      new ApiError(400, "INVALID_REQUEST", "Key name must be 1 to 120 characters.", "req1"),
    );
    await renderPanel();
    await makeKey("x");
    expect(screen.getByLabelText("Name of the new key")).toHaveAccessibleDescription(
      "Key name must be 1 to 120 characters.",
    );
    expect(screen.getByLabelText("Name of the new key")).toHaveValue("x");
  });

  it("shows a refusal that is not about the input with what can be done", async () => {
    api.createApiKey.mockRejectedValue(new ApiError(409, "CONFLICT", "At most 10 keys.", "req2"));
    await renderPanel();
    await makeKey();
    const refusal = await screen.findByText("At most 10 keys.");
    // Not the name's fault, so not under the name: the form is long, and there it stands out of sight of the button.
    const name = screen.getByLabelText("Name of the new key");
    expect(name).not.toHaveAttribute("aria-invalid");
    expect(name).not.toHaveAccessibleDescription();
    const button = screen.getByRole("button", { name: "Make key" });
    expect(refusal.closest("[role=alert]")).not.toBeNull();
    // Between the last choice of the form and the button that was pressed.
    expect(screen.getByLabelText("Expires after").compareDocumentPosition(refusal)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(refusal.compareDocumentPosition(button)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("loads the next page", async () => {
    api.listApiKeys.mockResolvedValueOnce(page([key()], { next_cursor: "c2" }));
    api.listApiKeys.mockResolvedValueOnce(page([key({ id: "k2", name: "Older" })]));
    await renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("Older")).toBeInTheDocument();
    expect(api.listApiKeys).toHaveBeenLastCalledWith(null, "c2", expect.anything());
    const items = screen.getAllByRole("listitem");
    expect(within(items[1]!).getByText("Older")).toBeInTheDocument();
  });

  it("shows a failed load with a way to try again", async () => {
    api.listApiKeys.mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Later.", "req3"));
    render(<ApiKeysPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Nightly export")).toBeInTheDocument();
  });
});

describe("the form of a new key", () => {
  it("sends no scope that is no longer offered", async () => {
    const submit = vi.fn(async () => undefined);
    const view = render(<KeyForm offered={["project:read", "project:delete"]} submit={submit} />);
    await userEvent.click(screen.getByRole("checkbox", { name: "project:delete" }));
    view.rerender(<KeyForm offered={["project:read"]} submit={submit} />); // a role that changed
    await userEvent.type(screen.getByLabelText("Name of the new key"), "ci");
    await userEvent.click(screen.getByRole("button", { name: "Make key" }));
    expect(screen.getByText("Choose at least one scope.")).toBeInTheDocument();
    expect(submit).not.toHaveBeenCalled();
  });
});

describe("a new key", () => {
  it("has each copy said, the second one too", async () => {
    const user = userEvent.setup();
    const announce = vi.fn();
    render(<NewKey made={made("ci")} announce={announce} onDone={() => undefined} />);
    await user.click(screen.getByRole("button", { name: "Copy key" }));
    await user.click(screen.getByRole("button", { name: "Copy key" }));
    // A live region says a text when it changes, so it is emptied first.
    expect(announce.mock.calls.flat()).toEqual(["", "Copied the key.", "", "Copied the key."]);
  });
});
