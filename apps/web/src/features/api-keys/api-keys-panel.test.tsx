import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

import { ApiKeysPanel } from "./api-keys-panel";

const api = vi.hoisted(() => ({
  listApiKeys: vi.fn(),
  createApiKey: vi.fn(),
  revokeApiKey: vi.fn(),
}));
const clerk = vi.hoisted(() => ({ organization: null as { id: string; name: string } | null }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/api-keys" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: clerk.organization, membership: null }),
}));

// Plainly fake: no key is made here.
const KEY = `yourapp_apikey_${"x".repeat(49)}`;

function key(over: Partial<Schemas["ApiKey"]> = {}): Schemas["ApiKey"] {
  return {
    id: "k1",
    name: "Nightly export",
    hint: "a7Qk",
    permissions: ["project:read"],
    organization_scoped: false,
    created_at: "2026-06-01T10:00:00Z",
    expires_at: "2126-06-01T10:00:00Z",
    last_used_at: null,
    ...over,
  };
}

function listing(
  items: Schemas["ApiKey"][],
  over: Partial<Schemas["ApiKeyList"]> = {},
): Schemas["ApiKeyList"] {
  return {
    items,
    can: { create: true, revoke: true },
    enabled: true,
    permissions: ["project:read"],
    ...over,
  };
}

const made = (name: string): Schemas["ApiKeyCreated"] => ({ ...key({ id: "k2", name }), key: KEY });

const rejected = (field: string, message: string) =>
  new ApiError(422, "VALIDATION_FAILED", "The request body or parameters are invalid.", "req_422", {
    fieldErrors: [{ location: "body", field, message, type: "value_error" }],
  });

beforeEach(() => {
  clerk.organization = null;
  for (const mock of Object.values(api)) mock.mockReset();
  api.listApiKeys.mockResolvedValue(listing([key()]));
  api.createApiKey.mockImplementation((_org: string | null, body: Schemas["ApiKeyCreate"]) =>
    Promise.resolve(made(body.name)),
  );
  api.revokeApiKey.mockResolvedValue(undefined);
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

async function renderPanel() {
  const view = render(<ApiKeysPanel />);
  await screen.findByRole("heading", { name: "Nightly export" });
  return view;
}

const button = (name: string | RegExp) => screen.getByRole("button", { name });
const nameBox = () => screen.getByRole("textbox", { name: "Name" });
/** The live region that announces results. */
const announced = () => screen.getAllByRole("status").find((element) => element.tagName === "P");

async function fillIn(name: string, permission = true) {
  const user = userEvent.setup();
  if (name) await user.type(nameBox(), name);
  if (permission) await user.click(screen.getByRole("checkbox", { name: "project:read" }));
  return user;
}

async function makeKey(name = "CI") {
  const user = await fillIn(name);
  await user.click(button("Make key"));
  await screen.findByDisplayValue(KEY);
  return user;
}

describe("the list of keys", () => {
  it("shows what each key reads, its hint and its dates", async () => {
    api.listApiKeys.mockResolvedValue(
      listing([
        key(),
        key({
          id: "k0",
          name: "Old",
          expires_at: "2026-01-01T10:00:00Z",
          last_used_at: "2025-12-30T10:00:00Z",
        }),
      ]),
    );
    await renderPanel();
    const [first, old] = screen.getAllByRole("listitem");
    expect(first).toHaveTextContent("Reads your personal workspace: project:read");
    expect(first).toHaveTextContent("a7Qk");
    expect(first).toHaveTextContent("Expires");
    expect(first).toHaveTextContent("Not used yet");
    expect(old).toHaveTextContent("Expired");
    expect(old).toHaveTextContent("Last used");
  });

  it("lists the keys of the organization that is chosen, and says they read it", async () => {
    clerk.organization = { id: "org_1", name: "Acme" };
    api.listApiKeys.mockResolvedValue(listing([key({ organization_scoped: true })]));
    await renderPanel();
    expect(api.listApiKeys).toHaveBeenCalledWith("org_1", expect.anything());
    expect(screen.getByRole("listitem")).toHaveTextContent("Reads this organization: project:read");
  });

  // KEY-11: the page that says how a program calls with one.
  it("links to the reference, which says how to call the API with a key", async () => {
    await renderPanel();
    expect(screen.getByRole("link", { name: "How to call the API with a key" })).toHaveAttribute(
      "href",
      "/api-keys/reference",
    );
  });

  it("says when there are none", async () => {
    api.listApiKeys.mockResolvedValue(listing([]));
    render(<ApiKeysPanel />);
    await screen.findByText("No keys yet");
  });

  it("says why it could not be read, and reads it again", async () => {
    api.listApiKeys.mockRejectedValueOnce(new ApiError(500, "INTERNAL_ERROR", "Internal error.", "req_500"));
    render(<ApiKeysPanel />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Try again" }));
    // The button goes with its message: the heading takes the keyboard, not the page's body (FE-09).
    expect(screen.getByRole("heading", { level: 1 })).toHaveFocus();
    await screen.findByRole("heading", { name: "Nightly export" });
  });

  it("while keys are off, says so, makes none and still revokes", async () => {
    api.listApiKeys.mockResolvedValue(listing([key()], { enabled: false }));
    await renderPanel();
    expect(screen.getByText(/turned off on this server/)).toBeVisible();
    expect(screen.queryByRole("textbox", { name: "Name" })).toBeNull();
    expect(button(/^Revoke/)).toBeEnabled();
  });

  it.each([
    ["no key can be made", { can: { create: false, revoke: true } }, /cannot make keys here/],
    ["there is nothing a key could read", { permissions: [] }, /nothing a key of yours could read/],
  ])("offers no form where %s", async (_case, over, said) => {
    api.listApiKeys.mockResolvedValue(listing([key()], over));
    await renderPanel();
    expect(screen.getByText(said)).toBeVisible();
    expect(screen.queryByRole("textbox", { name: "Name" })).toBeNull();
  });
});

describe("making a key", () => {
  it("asks for a name and what it may read before anything is sent", async () => {
    await renderPanel();
    const user = userEvent.setup();
    await user.click(button("Make key"));
    expect(nameBox()).toHaveAccessibleDescription("Give the key a name.");
    expect(screen.getByRole("group", { name: "What it may read" })).toHaveAccessibleDescription(
      "Choose what the key may read.",
    );
    await user.click(nameBox());
    await user.paste("n".repeat(101));
    await user.click(button("Make key"));
    expect(nameBox()).toHaveAccessibleDescription("Use at most 100 characters.");
    expect(api.createApiKey).not.toHaveBeenCalled();
  });

  it("sends the name, what it may read and how long it lasts", async () => {
    await renderPanel();
    const user = await fillIn("  CI  ");
    await user.selectOptions(screen.getByRole("combobox", { name: "Expires after" }), "7 days");
    await user.click(button("Make key"));
    await screen.findByDisplayValue(KEY);
    expect(api.createApiKey).toHaveBeenCalledWith(null, {
      name: "CI",
      permissions: ["project:read"],
      expires_in_days: 7,
    });
  });

  it("shows the key once, in a field that takes the focus, and lists it", async () => {
    await renderPanel();
    await makeKey();
    const field = screen.getByRole("textbox", { name: "Your new key" });
    expect(field).toHaveValue(KEY);
    expect(field).toHaveAttribute("readonly");
    await waitFor(() => expect(field).toHaveFocus());
    expect(document.body.textContent).not.toContain(KEY);
    expect(announced()).toHaveTextContent("Made the key CI");
    expect(screen.getByRole("heading", { name: "CI" })).toBeInTheDocument();
    expect(nameBox()).toHaveValue("");
  });

  it("copies the key, and Done takes it off the page", async () => {
    await renderPanel();
    const user = await makeKey();
    await user.click(button("Copy key"));
    await expect(navigator.clipboard.readText()).resolves.toBe(KEY);
    expect(screen.getByText("Copied.")).toHaveAttribute("role", "status");
    await user.click(button("Done"));
    expect(screen.queryByDisplayValue(KEY)).toBeNull();
    expect(screen.getByRole("heading", { level: 1 })).toHaveFocus();
  });

  it("says so when the key could not be copied", async () => {
    await renderPanel();
    const user = await makeKey();
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
    await user.click(button("Copy key"));
    expect(screen.getByText("Copying did not work. Select the text and copy it.")).toHaveAttribute(
      "role",
      "status",
    );
    expect(screen.getByDisplayValue(KEY)).toBeInTheDocument();
  });

  it("does not say that the next key was copied", async () => {
    await renderPanel();
    const user = await makeKey();
    await user.click(button("Copy key"));
    expect(screen.getByText("Copied.")).toBeInTheDocument();
    api.createApiKey.mockResolvedValue({ ...made("Another"), id: "k9" });
    await user.type(nameBox(), "Another");
    await user.click(screen.getByRole("checkbox", { name: "project:read" }));
    await user.click(button("Make key"));
    await waitFor(() => expect(announced()).toHaveTextContent("Made the key Another"));
    expect(screen.queryByText("Copied.")).toBeNull();
  });

  it("takes the key off the page when the page is left", async () => {
    await renderPanel();
    await makeKey();
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    expect(screen.queryByDisplayValue(KEY)).toBeNull();
  });

  it("does not show a key whose answer comes after the page was left, and says to revoke it", async () => {
    let answer: (value: Schemas["ApiKeyCreated"]) => void = () => undefined;
    api.createApiKey.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    await renderPanel();
    const user = await fillIn("CI");
    await user.click(button("Make key"));
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    await act(async () => answer(made("CI")));
    expect(screen.queryByDisplayValue(KEY)).toBeNull();
    expect(screen.getByRole("alert")).toHaveTextContent("The key CI was made while you were away");
    expect(screen.getByRole("heading", { name: "CI" })).toBeInTheDocument();
  });

  it.each([
    [
      "next to its field",
      rejected("expires_in_days", "Choose at most 365 days."),
      "Choose at most 365 days.",
    ],
    [
      "as the form's message",
      new ApiError(409, "CONFLICT", "You have 10 keys here already. Revoke one first.", "req_409"),
      "You have 10 keys here already. Revoke one first.",
    ],
    [
      "next to the name",
      new ApiError(400, "INVALID_REQUEST", "Use a name that shows.", "req_400"),
      "Use a name that shows.",
    ],
  ])("says why the server refused it, %s", async (_case, error, said) => {
    api.createApiKey.mockRejectedValue(error);
    await renderPanel();
    const user = await fillIn("CI");
    await user.click(button("Make key"));
    expect(await screen.findByText(said)).toBeVisible();
    expect(screen.queryByText(/its text is lost/)).toBeNull();
    expect(nameBox()).toHaveValue("CI");
    expect(api.listApiKeys).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["the connection was lost", ApiError.network()],
    ["the server failed", new ApiError(500, "INTERNAL_ERROR", "Internal error.", "req_500")],
  ])("when %s, reads the list again and says to revoke a key that shows", async (_case, error) => {
    api.createApiKey.mockRejectedValue(error);
    await renderPanel();
    api.listApiKeys.mockResolvedValue(listing([key({ id: "k2", name: "CI" }), key()]));
    const user = await fillIn("CI");
    await user.click(button("Make key"));
    expect(await screen.findByText(/If a new key is listed below, its text is lost/)).toBeVisible();
    await screen.findByRole("heading", { name: "CI" });
    expect(api.listApiKeys).toHaveBeenCalledTimes(2);
  });

  it("while keys were turned off meanwhile, says so and reads the list no more", async () => {
    api.createApiKey.mockRejectedValue(
      new ApiError(503, "NOT_CONFIGURED", "API keys are turned off in this environment.", "req_503"),
    );
    await renderPanel();
    const user = await fillIn("CI");
    await user.click(button("Make key"));
    expect(await screen.findByText("API keys are turned off in this environment.")).toBeVisible();
    expect(screen.queryByText(/its text is lost/)).toBeNull();
    expect(api.listApiKeys).toHaveBeenCalledTimes(1);
  });
});

describe("revoking a key", () => {
  it("asks first", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    await renderPanel();
    await userEvent.setup().click(button("Revoke Nightly export"));
    expect(window.confirm).toHaveBeenCalledWith(
      "Revoke the key “Nightly export”? A program that uses it stops working at once. This cannot be undone.",
    );
    expect(api.revokeApiKey).not.toHaveBeenCalled();
  });

  it.each([
    ["it", undefined],
    ["it, already gone", new ApiError(404, "NOT_FOUND", "Not found.", "req_404")],
  ])("takes %s off the list and keeps the focus on the page", async (_case, error) => {
    if (error) api.revokeApiKey.mockRejectedValue(error);
    await renderPanel();
    await userEvent.setup().click(button("Revoke Nightly export"));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Nightly export" })).toBeNull());
    expect(api.revokeApiKey).toHaveBeenCalledWith(null, "k1");
    expect(announced()).toHaveTextContent("Revoked Nightly export.");
    expect(screen.getByRole("heading", { level: 1 })).toHaveFocus();
    expect(screen.getByText("No keys yet")).toBeVisible();
  });

  it("says why it could not, and keeps the key listed", async () => {
    api.revokeApiKey.mockRejectedValue(new ApiError(429, "RATE_LIMITED", "Too many requests.", "req_429"));
    await renderPanel();
    await userEvent.setup().click(button("Revoke Nightly export"));
    const item = screen.getByRole("listitem");
    expect(await within(item).findByRole("alert")).toBeVisible();
    expect(screen.getByRole("heading", { name: "Nightly export" })).toBeInTheDocument();
  });

  it("takes a key off the page with it when it is the one shown", async () => {
    await renderPanel();
    const user = await makeKey();
    await user.click(button("Revoke CI"));
    await waitFor(() => expect(screen.queryByDisplayValue(KEY)).toBeNull());
  });
});
