import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

import { WebhooksPanel } from "./webhooks-panel";

const api = vi.hoisted(() => ({
  listWebhookEndpoints: vi.fn(),
  createWebhookEndpoint: vi.fn(),
  setWebhookEndpoint: vi.fn(),
  deleteWebhookEndpoint: vi.fn(),
  openWebhookSecret: vi.fn(),
  startWebhookSecretRotation: vi.fn(),
  startWebhookTest: vi.fn(),
  listWebhookDeliveries: vi.fn(),
  startWebhookRedelivery: vi.fn(),
}));
const clerk = vi.hoisted(() => ({ organization: null as { id: string; name: string } | null }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/webhooks" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: clerk.organization, membership: null }),
}));

const URL_A = "https://example.com/hooks";
const CREATED = { name: "project.created", description: "A project was created." };
const SECRET = `whsec_${"c2VjcmV0".repeat(5)}`;

function endpoint(over: Partial<Schemas["WebhookEndpoint"]> = {}): Schemas["WebhookEndpoint"] {
  return {
    id: "e1",
    url: URL_A,
    events: ["project.created"],
    enabled: true,
    disabled_reason: null,
    disabled_at: null,
    secret_version: 1,
    previous_secret_valid_until: null,
    created_at: "2026-12-01T10:00:00Z",
    organization_scoped: false,
    revision: 1,
    paused_until: null,
    ...over,
  };
}

function listing(
  items: Schemas["WebhookEndpoint"][],
  over: Partial<Schemas["WebhookEndpointList"]> = {},
): Schemas["WebhookEndpointList"] {
  return { items, events: [CREATED], can: { manage: true }, sending: "on", ...over };
}

function delivery(over: Partial<Schemas["WebhookDelivery"]> = {}): Schemas["WebhookDelivery"] {
  return {
    id: "d1",
    webhook_id: "msg_d1",
    event: "project.created",
    status: "delivered",
    attempts: 1,
    response_status: 200,
    failure: null,
    duration_ms: 12,
    created_at: "2026-12-02T10:00:00Z",
    last_attempt_at: "2026-12-02T10:00:01Z",
    ...over,
  };
}

const page = (items: Schemas["WebhookDelivery"][]): Schemas["WebhookDeliveryPage"] => ({
  items,
  next_cursor: null,
  can: { manage: true },
});

beforeEach(() => {
  clerk.organization = null;
  for (const mock of Object.values(api)) mock.mockReset();
  api.listWebhookEndpoints.mockResolvedValue(listing([endpoint()]));
  api.listWebhookDeliveries.mockResolvedValue(page([delivery()]));
  vi.spyOn(window, "confirm").mockReturnValue(true);
});
afterEach(() => {
  vi.useRealTimers();
});

async function renderPanel() {
  render(<WebhooksPanel />);
  await screen.findByRole("heading", { name: URL_A });
}

const button = (name: string | RegExp) => screen.getByRole("button", { name });
/** The live region that announces results. */
const announced = () => screen.getAllByRole("status").find((element) => element.tagName === "P");

describe("the list of endpoints", () => {
  it("shows each endpoint's address, events and state, and why one is off", async () => {
    api.listWebhookEndpoints.mockResolvedValue(
      listing([
        endpoint(),
        endpoint({
          id: "e2",
          url: "https://example.org/gone",
          enabled: false,
          disabled_reason: "gone",
          disabled_at: "2026-12-03T10:00:00Z",
        }),
        endpoint({ id: "e3", url: "https://example.net/f", enabled: false, disabled_reason: "failing" }),
        endpoint({ id: "e4", url: "https://example.net/o", enabled: false, disabled_reason: "owner" }),
      ]),
    );
    await renderPanel();
    const [on, gone, failing, owner] = screen.getAllByRole("listitem");
    expect(on).toHaveTextContent("On");
    expect(on).toHaveTextContent("project.created");
    expect(gone).toHaveTextContent("answered 410 Gone");
    expect(failing).toHaveTextContent("kept failing");
    expect(owner).toHaveTextContent("Turned off here");
  });

  it("says why an endpoint is set aside, and until when", async () => {
    const until = new Date(Date.now() + 300_000).toISOString();
    api.listWebhookEndpoints.mockResolvedValue(
      listing([
        endpoint({ paused_until: until }),
        endpoint({ id: "e2", url: "https://example.org/b" }),
        // Off: nothing is sent to it after the wait either, so the wait is not spoken of.
        endpoint({
          id: "e3",
          url: "https://example.net/c",
          enabled: false,
          disabled_reason: "gone",
          paused_until: until,
        }),
      ]),
    );
    await renderPanel();
    const [paused, other, off] = screen.getAllByRole("listitem");
    expect(paused).toHaveTextContent(
      `It did not answer: nothing more is sent to it until ${new Date(until).toLocaleTimeString()}. A test or a redelivery is sent at once.`,
    );
    expect(other).not.toHaveTextContent("did not answer");
    expect(off).not.toHaveTextContent("did not answer");
  });

  it("says no more of a wait once its time has passed", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const until = new Date(Date.now() + 60_000).toISOString();
    api.listWebhookEndpoints.mockResolvedValue(listing([endpoint({ paused_until: until })]));
    await renderPanel();
    expect(screen.getByRole("listitem")).toHaveTextContent("did not answer");
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(screen.getByRole("listitem")).not.toHaveTextContent("did not answer");
    expect(api.listWebhookEndpoints).toHaveBeenCalledTimes(1);
  });

  it("is only for administrators of an organization, and says so", async () => {
    clerk.organization = { id: "org_1", name: "Acme" };
    api.listWebhookEndpoints.mockRejectedValue(new ApiError(403, "FORBIDDEN", "Not permitted.", "req1"));
    render(<WebhooksPanel />);
    expect(await screen.findByText("Only administrators manage webhooks")).toBeInTheDocument();
    expect(screen.queryByLabelText("Address to send to")).toBeNull();
    expect(api.listWebhookEndpoints).toHaveBeenCalledWith("org_1", { signal: expect.any(AbortSignal) });
  });

  it("reads again on Try again, and keeps the keyboard at the page's heading", async () => {
    api.listWebhookEndpoints.mockRejectedValueOnce(ApiError.network());
    render(<WebhooksPanel />);
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByLabelText("Address to send to")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Webhooks" })).toHaveFocus();
  });

  it("says that nothing is sent in mock mode, and hides what cannot be done when sending is off", async () => {
    api.listWebhookEndpoints.mockResolvedValue(listing([endpoint()], { sending: "mock" }));
    const { unmount } = render(<WebhooksPanel />);
    expect(await screen.findByText(/records deliveries and sends nothing/)).toBeInTheDocument();
    expect(button(`Show secret ${URL_A}`)).toBeInTheDocument();
    unmount();

    api.listWebhookEndpoints.mockResolvedValue(listing([endpoint()], { sending: "off" }));
    await renderPanel();
    expect(screen.getByText(/turned off on this server/)).toBeInTheDocument();
    for (const name of [`Show secret ${URL_A}`, `Rotate secret ${URL_A}`, `Send test ${URL_A}`]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
    expect(button(`Delete ${URL_A}`)).toBeInTheDocument();
  });

  it("offers a first endpoint to someone who has none", async () => {
    api.listWebhookEndpoints.mockResolvedValue(listing([]));
    render(<WebhooksPanel />);
    expect(await screen.findByText("No endpoints yet")).toBeInTheDocument();
  });
});

describe("adding an endpoint", () => {
  it("asks for an address and an event before it sends anything", async () => {
    await renderPanel();
    await userEvent.click(button("Add endpoint"));
    expect(screen.getByText("Enter the address to send to.")).toBeInTheDocument();
    expect(screen.getByText("Choose at least one event.")).toBeInTheDocument();
    expect(api.createWebhookEndpoint).not.toHaveBeenCalled();
  });

  // A paste that the field cut would add an endpoint at another address than the one meant, and say nothing.
  it("refuses an address longer than the API takes, with all of it left in the field", async () => {
    await renderPanel();
    const address = screen.getByLabelText("Address to send to");
    const long = `https://example.com/${"a".repeat(2_100)}`;
    await userEvent.click(address);
    await userEvent.paste(long);
    await userEvent.click(screen.getByRole("checkbox", { name: /project\.created/ }));
    await userEvent.click(button("Add endpoint"));
    expect(address).toHaveValue(long);
    expect(address).toHaveAccessibleDescription("Use at most 2,048 characters.");
    expect(api.createWebhookEndpoint).not.toHaveBeenCalled();
  });

  it("creates it with the chosen events and shows it first", async () => {
    api.createWebhookEndpoint.mockResolvedValue(endpoint({ id: "e9", url: "https://example.com/new" }));
    await renderPanel();
    await userEvent.type(screen.getByLabelText("Address to send to"), "  https://example.com/new ");
    await userEvent.click(screen.getByRole("checkbox", { name: /project\.created/ }));
    await userEvent.click(button("Add endpoint"));
    expect(api.createWebhookEndpoint).toHaveBeenCalledWith(
      null,
      { url: "https://example.com/new", events: ["project.created"] },
      expect.any(String),
    );
    expect(await screen.findByRole("heading", { name: "https://example.com/new" })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 2 })[0]).toHaveTextContent("https://example.com/new");
    expect(screen.getByLabelText("Address to send to")).toHaveValue("");
    expect(announced()).toHaveTextContent("Added https://example.com/new");
  });

  it("puts what the server says about the address next to it, and keeps what was typed", async () => {
    api.createWebhookEndpoint.mockRejectedValue(
      new ApiError(400, "INVALID_REQUEST", "Only public addresses can be requested.", "req1"),
    );
    await renderPanel();
    const address = screen.getByLabelText("Address to send to");
    await userEvent.type(address, "https://10.0.0.1/");
    await userEvent.click(screen.getByRole("checkbox", { name: /project\.created/ }));
    await userEvent.click(button("Add endpoint"));
    expect(await screen.findByText("Only public addresses can be requested.")).toBeInTheDocument();
    expect(address).toHaveAttribute("aria-invalid", "true");
    expect(address).toHaveValue("https://10.0.0.1/");
  });

  it("sends the same Idempotency-Key when the same submission is sent again", async () => {
    api.createWebhookEndpoint
      .mockRejectedValueOnce(ApiError.timeout())
      .mockResolvedValueOnce(endpoint({ id: "e9", url: "https://example.com/new" }));
    await renderPanel();
    await userEvent.type(screen.getByLabelText("Address to send to"), "https://example.com/new");
    await userEvent.click(screen.getByRole("checkbox", { name: /project\.created/ }));
    await userEvent.click(button("Add endpoint"));
    await screen.findByRole("alert");
    await userEvent.click(button("Add endpoint"));
    await screen.findByRole("heading", { name: "https://example.com/new" });
    const [first, second] = api.createWebhookEndpoint.mock.calls.map((call) => call[2] as string);
    expect(second).toBe(first);
  });
});

describe("changing an endpoint", () => {
  it("turns it off and on, sending only the switch", async () => {
    api.setWebhookEndpoint.mockResolvedValueOnce(endpoint({ enabled: false, disabled_reason: "owner" }));
    await renderPanel();
    await userEvent.click(button(`Turn off ${URL_A}`));
    // A page that is out of date must not send back an address that someone else has replaced.
    expect(api.setWebhookEndpoint).toHaveBeenCalledWith(null, "e1", { enabled: false });
    expect(await screen.findByRole("button", { name: `Turn on ${URL_A}` })).toBeInTheDocument();
    api.setWebhookEndpoint.mockResolvedValueOnce(endpoint());
    await userEvent.click(button(`Turn on ${URL_A}`));
    expect(api.setWebhookEndpoint).toHaveBeenLastCalledWith(null, "e1", { enabled: true });
    expect(await screen.findByRole("button", { name: `Turn off ${URL_A}` })).toBeInTheDocument();
  });

  it("edits the address and events, and keeps an event that is no longer offered", async () => {
    api.listWebhookEndpoints.mockResolvedValue(
      listing([endpoint({ events: ["old.gone", "project.created"] })]),
    );
    api.setWebhookEndpoint.mockResolvedValue(endpoint({ url: "https://example.com/v2" }));
    await renderPanel();
    await userEvent.click(button(`Edit ${URL_A}`));
    const card = screen.getByRole("listitem");
    const address = within(card).getByLabelText("Address to send to");
    expect(address).toHaveValue(URL_A);
    expect(within(card).getByRole("checkbox", { name: /old\.gone/ })).toBeChecked();
    await userEvent.clear(address);
    await userEvent.type(address, "https://example.com/v2");
    await userEvent.click(within(card).getByRole("button", { name: "Save" }));
    expect(api.setWebhookEndpoint).toHaveBeenCalledWith(null, "e1", {
      url: "https://example.com/v2",
      events: ["old.gone", "project.created"],
      revision: 1,
    });
    expect(await screen.findByRole("heading", { name: "https://example.com/v2" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    // The form is gone, with the button that had the focus.
    await waitFor(() => expect(button("Edit https://example.com/v2")).toHaveFocus());
  });

  it("refuses to save over someone else's change, until the form is opened again", async () => {
    api.listWebhookEndpoints.mockResolvedValue(listing([endpoint({ revision: 3 })]));
    api.setWebhookEndpoint.mockRejectedValue(
      new ApiError(409, "CONFLICT", "This endpoint was changed meanwhile. Load it again before saving.", "r"),
    );
    await renderPanel();
    await userEvent.click(button(`Edit ${URL_A}`));
    api.listWebhookEndpoints.mockResolvedValue(listing([endpoint({ revision: 4 })]));
    await userEvent.click(button("Save"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Load it again before saving.");
    await waitFor(() => expect(api.listWebhookEndpoints).toHaveBeenCalledTimes(2));
    // The form still holds what it was opened with, and so the revision it was opened at.
    await userEvent.click(button("Save"));
    expect(api.setWebhookEndpoint).toHaveBeenLastCalledWith(
      null,
      "e1",
      expect.objectContaining({ revision: 3 }),
    );

    await userEvent.click(button("Cancel"));
    await waitFor(() => expect(button(`Edit ${URL_A}`)).toHaveFocus());
    await userEvent.click(button(`Edit ${URL_A}`));
    await userEvent.click(button("Save"));
    expect(api.setWebhookEndpoint).toHaveBeenLastCalledWith(
      null,
      "e1",
      expect.objectContaining({ revision: 4 }),
    );
  });

  it("offers to load it again after someone else's change, and fills the form with what it holds now", async () => {
    api.listWebhookEndpoints.mockResolvedValue(listing([endpoint({ revision: 3 })]));
    api.setWebhookEndpoint.mockRejectedValueOnce(
      new ApiError(409, "CONFLICT", "This endpoint was changed meanwhile. Load it again before saving.", "r"),
    );
    await renderPanel();
    await userEvent.click(button(`Edit ${URL_A}`));
    const item = screen.getByRole("listitem");
    const address = () => within(item).getByLabelText("Address to send to");
    await userEvent.type(address(), "/mine");
    const theirs = endpoint({ revision: 4, url: "https://example.com/theirs" });
    api.listWebhookEndpoints.mockResolvedValue(listing([theirs]));
    await userEvent.click(button("Save"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Load it again before saving.");
    expect(item).toHaveTextContent("What you typed is replaced by what the endpoint holds now.");

    await userEvent.click(button("Load it again"));
    await waitFor(() => expect(address()).toHaveValue(theirs.url));
    expect(address()).toHaveFocus();
    expect(screen.queryByRole("alert")).toBeNull();
    api.setWebhookEndpoint.mockResolvedValue(endpoint({ revision: 4, url: theirs.url }));
    await userEvent.click(button("Save"));
    expect(api.setWebhookEndpoint).toHaveBeenLastCalledWith(null, "e1", {
      url: theirs.url,
      events: ["project.created"],
      revision: 4,
    });
  });

  it("takes an endpoint off the list when loading it again finds it deleted", async () => {
    api.setWebhookEndpoint.mockRejectedValue(new ApiError(409, "CONFLICT", "Changed meanwhile.", "r"));
    await renderPanel();
    await userEvent.click(button(`Edit ${URL_A}`));
    await userEvent.click(button("Save"));
    await screen.findByRole("button", { name: "Load it again" });
    api.listWebhookEndpoints.mockResolvedValue(listing([]));
    await userEvent.click(button("Load it again"));
    await waitFor(() => expect(screen.queryByRole("listitem")).toBeNull());
    expect(announced()).toHaveTextContent(`${URL_A} was deleted`);
    expect(screen.getByRole("heading", { name: "Webhooks" })).toHaveFocus();
  });

  it("runs one action at a time, saving included", async () => {
    let finish: (value: Schemas["WebhookEndpoint"]) => void = () => {};
    const answer = () => new Promise<Schemas["WebhookEndpoint"]>((resolve) => (finish = resolve));
    api.setWebhookEndpoint.mockImplementation(answer);
    await renderPanel();
    await userEvent.click(button(`Edit ${URL_A}`));
    await userEvent.click(button("Save"));
    for (const name of [`Turn off ${URL_A}`, `Delete ${URL_A}`, `Send test ${URL_A}`, "Cancel"]) {
      expect(button(name)).toBeDisabled();
    }
    act(() => finish(endpoint()));

    await waitFor(() => expect(button(`Turn off ${URL_A}`)).toBeEnabled());
    await userEvent.click(button(`Edit ${URL_A}`));
    await userEvent.click(button(`Turn off ${URL_A}`));
    expect(button("Save")).toBeDisabled();
    act(() => finish(endpoint({ enabled: false, disabled_reason: "owner" })));
    await waitFor(() => expect(button("Save")).toBeEnabled());
  });

  it("deletes only after confirming, then moves focus to the heading", async () => {
    vi.spyOn(window, "confirm").mockReturnValueOnce(false);
    api.deleteWebhookEndpoint.mockResolvedValue(undefined);
    await renderPanel();
    await userEvent.click(button(`Delete ${URL_A}`));
    expect(api.deleteWebhookEndpoint).not.toHaveBeenCalled();

    await userEvent.click(button(`Delete ${URL_A}`));
    expect(api.deleteWebhookEndpoint).toHaveBeenCalledWith(null, "e1");
    await waitFor(() => expect(screen.queryByRole("heading", { name: URL_A })).toBeNull());
    expect(announced()).toHaveTextContent(`Deleted ${URL_A}`);
    await waitFor(() => expect(screen.getByRole("heading", { name: "Webhooks" })).toHaveFocus());
  });
});

describe("the secret", () => {
  it("is shown only when asked, and hidden again", async () => {
    api.openWebhookSecret.mockResolvedValue({
      secret: SECRET,
      version: 1,
      previous_secret_valid_until: null,
    });
    await renderPanel();
    expect(screen.queryByDisplayValue(SECRET)).toBeNull();
    await userEvent.click(button(`Show secret ${URL_A}`));
    expect(await screen.findByDisplayValue(SECRET)).toHaveAttribute("readonly");
    await userEvent.click(button(`Hide secret ${URL_A}`));
    expect(screen.queryByDisplayValue(SECRET)).toBeNull();
    expect(button(`Show secret ${URL_A}`)).toBeInTheDocument();
  });

  it("is hidden when the page is left", async () => {
    api.openWebhookSecret.mockResolvedValue({
      secret: SECRET,
      version: 1,
      previous_secret_valid_until: null,
    });
    await renderPanel();
    await userEvent.click(button(`Show secret ${URL_A}`));
    await screen.findByDisplayValue(SECRET);
    // A page kept for the back button (bfcache) keeps its state: pagehide is what says it was left.
    act(() => void window.dispatchEvent(new Event("pagehide")));
    expect(screen.queryByDisplayValue(SECRET)).toBeNull();
  });

  it("can be copied", async () => {
    const user = userEvent.setup();
    api.openWebhookSecret.mockResolvedValue({
      secret: SECRET,
      version: 1,
      previous_secret_valid_until: null,
    });
    await renderPanel();
    await user.click(button(`Show secret ${URL_A}`));
    await user.click(await screen.findByRole("button", { name: `Copy secret ${URL_A}` }));
    expect(await window.navigator.clipboard.readText()).toBe(SECRET);
    expect(announced()).toHaveTextContent("Copied");
  });

  it("is rotated after a confirmation, with the version the card shows", async () => {
    api.openWebhookSecret.mockResolvedValue({
      secret: SECRET,
      version: 1,
      previous_secret_valid_until: null,
    });
    api.startWebhookSecretRotation.mockResolvedValue(
      endpoint({ secret_version: 2, previous_secret_valid_until: "2026-12-23T10:00:00Z" }),
    );
    await renderPanel();
    await userEvent.click(button(`Show secret ${URL_A}`));
    await screen.findByDisplayValue(SECRET);
    await userEvent.click(button(`Rotate secret ${URL_A}`));
    expect(vi.mocked(window.confirm).mock.calls[0]?.[0]).toMatch(/24 hours/);
    expect(api.startWebhookSecretRotation).toHaveBeenCalledWith(null, "e1", 1);
    // The secret on screen was the old one.
    await waitFor(() => expect(screen.queryByDisplayValue(SECRET)).toBeNull());
    expect(screen.getByText(/secret before this one also signs until/)).toBeInTheDocument();
  });

  it("says what happens to the older secret that still signs when rotated again", async () => {
    api.listWebhookEndpoints.mockResolvedValue(
      listing([endpoint({ secret_version: 2, previous_secret_valid_until: "2026-12-23T10:00:00Z" })]),
    );
    vi.mocked(window.confirm).mockReturnValue(false);
    await renderPanel();
    await userEvent.click(button(`Rotate secret ${URL_A}`));
    const question = vi.mocked(window.confirm).mock.calls[0]?.[0];
    expect(question).toContain("24 hours");
    expect(question).toContain(
      `The one before the current secret, which would sign until ${new Date("2026-12-23T10:00:00Z").toLocaleString()}, stops signing at once`,
    );
    expect(api.startWebhookSecretRotation).not.toHaveBeenCalled();
  });

  it("is hidden when the tab is hidden", async () => {
    api.openWebhookSecret.mockResolvedValue({
      secret: SECRET,
      version: 1,
      previous_secret_valid_until: null,
    });
    await renderPanel();
    await userEvent.click(button(`Show secret ${URL_A}`));
    await screen.findByDisplayValue(SECRET);
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    act(() => void document.dispatchEvent(new Event("visibilitychange")));
    expect(screen.queryByDisplayValue(SECRET)).toBeNull();
    visibility.mockRestore();
  });

  it("is not shown when its answer arrives after the page was left", async () => {
    let answer: (value: Schemas["WebhookSecret"]) => void = () => {};
    api.openWebhookSecret.mockImplementation(() => new Promise((resolve) => (answer = resolve)));
    await renderPanel();
    await userEvent.click(button(`Show secret ${URL_A}`));
    act(() => void window.dispatchEvent(new Event("pagehide")));
    await act(async () => answer({ secret: SECRET, version: 1, previous_secret_valid_until: null }));
    expect(screen.queryByDisplayValue(SECRET)).toBeNull();
    expect(button(`Show secret ${URL_A}`)).toBeEnabled();
  });

  it("is taken off the screen once the list shows that somebody else rotated it", async () => {
    api.openWebhookSecret.mockResolvedValue({
      secret: SECRET,
      version: 1,
      previous_secret_valid_until: null,
    });
    api.startWebhookSecretRotation.mockRejectedValue(
      new ApiError(409, "CONFLICT", "The secret was rotated meanwhile.", "req1"),
    );
    await renderPanel();
    await userEvent.click(button(`Show secret ${URL_A}`));
    expect(await screen.findByDisplayValue(SECRET)).toBeInTheDocument();
    api.listWebhookEndpoints.mockResolvedValue(listing([endpoint({ secret_version: 2 })]));
    await userEvent.click(button(`Rotate secret ${URL_A}`));
    await waitFor(() => expect(screen.queryByDisplayValue(SECRET)).toBeNull());
    expect(button(`Show secret ${URL_A}`)).toBeInTheDocument();
  });

  it("is shown when it is newer than the list the card was read from", async () => {
    api.openWebhookSecret.mockResolvedValue({
      secret: SECRET,
      version: 2,
      previous_secret_valid_until: null,
    });
    await renderPanel();
    await userEvent.click(button(`Show secret ${URL_A}`));
    expect(await screen.findByDisplayValue(SECRET)).toBeInTheDocument();
  });

  it("is not rotated twice by two people: the second is told, and sees what is there now", async () => {
    api.startWebhookSecretRotation.mockRejectedValue(
      new ApiError(409, "CONFLICT", "The secret was rotated meanwhile.", "req1"),
    );
    await renderPanel();
    api.listWebhookEndpoints.mockResolvedValue(listing([endpoint({ secret_version: 2 })]));
    await userEvent.click(button(`Rotate secret ${URL_A}`));
    expect(await screen.findByRole("alert")).toHaveTextContent("The secret was rotated meanwhile.");
    await waitFor(() => expect(api.listWebhookEndpoints).toHaveBeenCalledTimes(2));
  });
});

describe("deliveries", () => {
  it("are listed when asked for, with how each ended", async () => {
    api.listWebhookDeliveries.mockResolvedValue(
      page([
        delivery(),
        delivery({ id: "d2", status: "failed", response_status: 500, failure: "status", attempts: 10 }),
        delivery({ id: "d3", status: "pending", response_status: null, failure: "timeout" }),
        delivery({ id: "d4", status: "mocked", response_status: null, attempts: 0 }),
      ]),
    );
    await renderPanel();
    expect(api.listWebhookDeliveries).not.toHaveBeenCalled();
    const toggle = button(`Deliveries ${URL_A}`);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const rows = within(await screen.findByRole("list", { name: `Deliveries to ${URL_A}` })).getAllByRole(
      "listitem",
    );
    expect(rows[0]).toHaveTextContent("Delivered");
    expect(rows[1]).toHaveTextContent("Failed");
    expect(rows[1]).toHaveTextContent("It answered 500.");
    expect(rows[1]).toHaveTextContent("10 attempts");
    expect(rows[2]).toHaveTextContent("Will be tried again");
    expect(rows[2]).toHaveTextContent("No answer within 10 seconds.");
    expect(rows[3]).toHaveTextContent("Not sent (mock mode)");
  });

  it("ask for no test where none can be sent", async () => {
    api.listWebhookEndpoints.mockResolvedValue(listing([endpoint()], { sending: "off" }));
    api.listWebhookDeliveries.mockResolvedValue(page([]));
    await renderPanel();
    await userEvent.click(button(`Deliveries ${URL_A}`));
    expect(await screen.findByText("Nothing was sent yet.")).toBeInTheDocument();
  });

  it("say when one was given up without ever being sent", async () => {
    const never = { response_status: null, failure: "paused" as const, attempts: 0 };
    api.listWebhookDeliveries.mockResolvedValue(page([delivery({ ...never, status: "failed" })]));
    await renderPanel();
    await userEvent.click(button(`Deliveries ${URL_A}`));
    const [given_up] = within(
      await screen.findByRole("list", { name: `Deliveries to ${URL_A}` }),
    ).getAllByRole("listitem");
    expect(given_up).toHaveTextContent("Failed");
    expect(given_up).toHaveTextContent(
      "It was never sent: the endpoint was slow or did not answer, and the delivery waited too long for its turn.",
    );
  });

  const firstOfTwo = { ...page([delivery()]), next_cursor: "c1" };
  const second = () => page([delivery({ id: "d2", event: "endpoint.test" })]);

  it("say when more of them could not be loaded, and load them on Try again", async () => {
    api.listWebhookDeliveries
      .mockResolvedValueOnce(firstOfTwo)
      .mockRejectedValueOnce(ApiError.network())
      .mockResolvedValueOnce(second());
    await renderPanel();
    await userEvent.click(button(`Deliveries ${URL_A}`));
    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));
    const alert = await screen.findByRole("alert");
    await waitFor(() => expect(button("Load more")).toHaveFocus());

    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("endpoint.test")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(api.listWebhookDeliveries).toHaveBeenLastCalledWith(null, "e1", "c1", expect.anything());
    // No page is left, and Load more is gone: the focus is on what it brought.
    await waitFor(() => expect(screen.getByText("endpoint.test").closest("li")).toHaveFocus());
  });

  it("start over when the server refuses where more of them begin", async () => {
    api.listWebhookDeliveries
      .mockResolvedValueOnce(firstOfTwo)
      .mockRejectedValueOnce(new ApiError(400, "INVALID_REQUEST", "That cursor is not valid.", "r"))
      .mockResolvedValueOnce(page([delivery()]));
    await renderPanel();
    await userEvent.click(button(`Deliveries ${URL_A}`));
    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));
    await userEvent.click(
      within(await screen.findByRole("alert")).getByRole("button", { name: "Try again" }),
    );
    await waitFor(() => expect(api.listWebhookDeliveries).toHaveBeenCalledTimes(3));
    expect(api.listWebhookDeliveries).toHaveBeenLastCalledWith(null, "e1", null, expect.anything());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("can be sent again, and the list shows what happened", async () => {
    api.startWebhookRedelivery.mockResolvedValue(delivery({ status: "pending", attempts: 0 }));
    await renderPanel();
    await userEvent.click(button(`Deliveries ${URL_A}`));
    await userEvent.click(await screen.findByRole("button", { name: /^Send again/ }));
    expect(api.startWebhookRedelivery).toHaveBeenCalledWith(null, "e1", "d1");
    await waitFor(() => expect(api.listWebhookDeliveries).toHaveBeenCalledTimes(2));
    expect(announced()).toHaveTextContent("Sending it again");
  });

  it("show the test just sent", async () => {
    api.startWebhookTest.mockResolvedValue(delivery({ event: "endpoint.test", status: "pending" }));
    await renderPanel();
    await userEvent.click(button(`Deliveries ${URL_A}`));
    await screen.findByRole("list", { name: `Deliveries to ${URL_A}` });
    await userEvent.click(button(`Send test ${URL_A}`));
    expect(api.startWebhookTest).toHaveBeenCalledWith(null, "e1");
    await waitFor(() => expect(api.listWebhookDeliveries).toHaveBeenCalledTimes(2));
    expect(announced()).toHaveTextContent("Test event queued");
  });

  it.each([
    ["their first page failed", [ApiError.network()]],
    [
      "where more of them begin was refused",
      [undefined, new ApiError(400, "INVALID_REQUEST", "That cursor is not valid.", "r")],
    ],
  ])("leave the focus on something that can be seen when tried again after %s", async (_, answers) => {
    for (const answer of answers) {
      if (answer) api.listWebhookDeliveries.mockRejectedValueOnce(answer);
      else api.listWebhookDeliveries.mockResolvedValueOnce(firstOfTwo);
    }
    await renderPanel();
    await userEvent.click(button(`Deliveries ${URL_A}`));
    if (answers.length > 1) await userEvent.click(await screen.findByRole("button", { name: "Load more" }));
    await userEvent.click(
      within(await screen.findByRole("alert")).getByRole("button", { name: "Try again" }),
    );
    const heading = screen.getByRole("heading", { name: `Deliveries to ${URL_A}` });
    expect(heading).toHaveFocus();
    expect(heading).not.toHaveClass("visually-hidden");
  });

  it.each([
    ["a test", `Send test ${URL_A}`],
    ["a redelivery", /^Send again/],
  ])("are followed by a new read of the endpoint after %s, which may end its wait", async (_, sending) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const waiting = listing([endpoint({ paused_until: new Date(Date.now() + 300_000).toISOString() })]);
    // The first read after it finds the attempt still under way; the second, after its deadline, the wait ended.
    api.listWebhookEndpoints.mockResolvedValueOnce(waiting).mockResolvedValueOnce(waiting);
    api.listWebhookEndpoints.mockResolvedValue(listing([endpoint()]));
    api.startWebhookTest.mockResolvedValue(delivery({ event: "endpoint.test", status: "pending" }));
    api.startWebhookRedelivery.mockResolvedValue(delivery({ status: "pending", attempts: 0 }));
    await renderPanel();
    await user.click(button(`Deliveries ${URL_A}`));
    await user.click(await screen.findByRole("button", { name: sending }));
    const [card] = screen.getAllByRole("listitem");
    await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(api.listWebhookEndpoints).toHaveBeenCalledTimes(2);
    expect(card).toHaveTextContent("did not answer");
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(api.listWebhookEndpoints).toHaveBeenCalledTimes(3);
    expect(card).not.toHaveTextContent("did not answer");
  });

  it("do not let a read asked for earlier undo what was changed since", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    let answer: (list: Schemas["WebhookEndpointList"]) => void = () => {};
    api.listWebhookEndpoints.mockResolvedValueOnce(listing([endpoint()]));
    api.listWebhookEndpoints.mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
    api.startWebhookTest.mockResolvedValue(delivery({ event: "endpoint.test", status: "pending" }));
    api.setWebhookEndpoint.mockResolvedValue(endpoint({ enabled: false, disabled_reason: "owner" }));
    await renderPanel();
    await user.click(button(`Send test ${URL_A}`));
    await act(() => vi.advanceTimersByTimeAsync(2_000));
    await user.click(button(`Turn off ${URL_A}`));
    await act(async () => answer(listing([endpoint()])));
    expect(button(`Turn on ${URL_A}`)).toBeInTheDocument();
  });

  it("show their failure to load with a way to try again", async () => {
    api.listWebhookDeliveries.mockRejectedValueOnce(ApiError.network());
    await renderPanel();
    await userEvent.click(button(`Deliveries ${URL_A}`));
    await userEvent.click(
      within(await screen.findByRole("alert")).getByRole("button", { name: "Try again" }),
    );
    expect(await screen.findByRole("list", { name: `Deliveries to ${URL_A}` })).toBeInTheDocument();
  });
});

describe("a delivery that still waits to be sent", () => {
  const WAITING = { status: "pending", response_status: null, attempts: 0, last_attempt_at: null } as const;
  const waiting = delivery({ ...WAITING, failure: null });
  const rows = () =>
    within(screen.getByRole("list", { name: `Deliveries to ${URL_A}` })).getAllByRole("listitem");
  const asked = () => api.listWebhookDeliveries.mock.calls.length;
  const after = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

  async function openDeliveries() {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await renderPanel();
    await user.click(button(`Deliveries ${URL_A}`));
    await screen.findByRole("list", { name: `Deliveries to ${URL_A}` });
    return user;
  }

  it("shows by itself how it ended, says so, and is asked about no more", async () => {
    api.listWebhookDeliveries.mockResolvedValueOnce(page([waiting]));
    await openDeliveries();
    expect(rows()[0]).toHaveTextContent("Waiting to be sent");
    await after(2_000);
    expect(rows()[0]).toHaveTextContent("Delivered");
    expect(announced()).toHaveTextContent(`The project.created delivery to ${URL_A}: Delivered.`);
    await after(600_000);
    expect(asked()).toBe(2);
  });

  it("is followed when it is the test just sent", async () => {
    api.startWebhookTest.mockResolvedValue(waiting);
    const earlier = delivery({ id: "d0" });
    api.listWebhookDeliveries
      .mockResolvedValueOnce(page([earlier]))
      .mockResolvedValueOnce(page([waiting, earlier]))
      .mockResolvedValueOnce(page([delivery(), earlier]));
    const user = await openDeliveries();
    await user.click(button(`Send test ${URL_A}`));
    await waitFor(() => expect(rows()[0]).toHaveTextContent("Waiting to be sent"));
    await after(2_000);
    expect(rows()[0]).toHaveTextContent("Delivered");
  });

  it("is followed again when it is sent again", async () => {
    api.startWebhookRedelivery.mockResolvedValue(waiting);
    api.listWebhookDeliveries
      .mockResolvedValueOnce(page([delivery({ status: "failed", failure: "status", response_status: 500 })]))
      .mockResolvedValueOnce(page([waiting]));
    const user = await openDeliveries();
    await user.click(screen.getByRole("button", { name: /^Send again/ }));
    await waitFor(() => expect(rows()[0]).toHaveTextContent("Waiting to be sent"));
    await after(2_000);
    expect(rows()[0]).toHaveTextContent("Delivered");
  });

  // One that failed is tried again minutes or hours later (HOOK-04): the page does not wait for that.
  it("is asked about no more once an attempt has failed", async () => {
    const tried = delivery({ ...WAITING, failure: "timeout", attempts: 1 });
    api.listWebhookDeliveries.mockResolvedValueOnce(page([waiting])).mockResolvedValue(page([tried]));
    await openDeliveries();
    await after(2_000);
    expect(rows()[0]).toHaveTextContent("Will be tried again");
    expect(announced()).toHaveTextContent("Will be tried again");
    await after(3_600_000);
    expect(asked()).toBe(2);
  });

  // An endpoint that is left alone keeps its deliveries waiting for as long as it fails.
  it("is given up after some minutes of waiting, until Refresh", async () => {
    api.listWebhookDeliveries.mockResolvedValue(page([waiting]));
    const user = await openDeliveries();
    // In steps, so that the page renders between two looks as it does in a browser.
    for (let step = 0; step < 20; step += 1) await after(30_000);
    const times = asked();
    expect(times).toBeGreaterThan(5);
    expect(times).toBeLessThan(20);
    for (let step = 0; step < 20; step += 1) await after(180_000);
    expect(asked()).toBe(times);

    await user.click(button("Refresh"));
    await waitFor(() => expect(asked()).toBe(times + 1));
    await after(2_000);
    expect(asked()).toBe(times + 2);
  });

  it("shows what the last look brings, however long its answer takes", async () => {
    // The list, then fifteen looks: the last of them, the one that reaches the limit, brings the result.
    api.listWebhookDeliveries.mockImplementation(() => {
      if (asked() === 1) return Promise.resolve(page([waiting])); // the list itself
      const found = asked() === 16 ? delivery() : waiting;
      return new Promise((resolve) => setTimeout(() => resolve(page([found])), 1_500));
    });
    await openDeliveries();
    // A second at a time, so that the page is drawn anew while a look is under way, as in a browser.
    for (let second = 0; second < 400; second += 1) await after(1_000);
    expect(asked()).toBe(16);
    expect(rows()[0]).toHaveTextContent("Delivered");
  });

  it("is not overwritten by a look that was asked for before it was sent again", async () => {
    const other = delivery({ id: "d2", event: "endpoint.test" });
    let answer: (list: Schemas["WebhookDeliveryPage"]) => void = () => {};
    api.startWebhookRedelivery.mockResolvedValue(delivery({ ...WAITING, id: "d2", failure: null }));
    api.listWebhookDeliveries
      .mockResolvedValueOnce(page([waiting, other]))
      .mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)))
      .mockResolvedValueOnce(page([waiting, delivery({ ...WAITING, id: "d2", failure: null })]))
      .mockResolvedValue(page([waiting, delivery({ ...WAITING, id: "d2", failure: null })]));
    const user = await openDeliveries();
    await after(2_000);
    await user.click(screen.getByRole("button", { name: /^Send again endpoint\.test/ }));
    await waitFor(() => expect(rows()[1]).toHaveTextContent("Waiting to be sent"));
    await act(async () => answer(page([waiting, other])));
    expect(rows()[1]).toHaveTextContent("Waiting to be sent");
  });
});

// A screen reader reads a live region when its text changes: the same words twice need it emptied in between.
describe("what is announced twice", () => {
  const never = () => new Promise<never>(() => undefined);

  it("is taken back when a further test is sent", async () => {
    api.startWebhookTest
      .mockResolvedValueOnce(delivery({ event: "endpoint.test", status: "pending" }))
      .mockImplementation(never);
    await renderPanel();
    await userEvent.click(button(`Send test ${URL_A}`));
    await waitFor(() => expect(announced()).toHaveTextContent("Test event queued"));
    await userEvent.click(button(`Send test ${URL_A}`));
    expect(announced()).toBeEmptyDOMElement();
  });

  it("is taken back when the secret is copied again", async () => {
    const user = userEvent.setup();
    api.openWebhookSecret.mockResolvedValue({
      secret: SECRET,
      version: 1,
      previous_secret_valid_until: null,
    });
    await renderPanel();
    await user.click(button(`Show secret ${URL_A}`));
    const copy = await screen.findByRole("button", { name: `Copy secret ${URL_A}` });
    await user.click(copy);
    await waitFor(() => expect(announced()).toHaveTextContent("Copied"));
    vi.spyOn(window.navigator.clipboard, "writeText").mockImplementation(never);
    await user.click(copy);
    expect(announced()).toBeEmptyDOMElement();
  });

  it("is taken back when a delivery is sent again once more", async () => {
    api.startWebhookRedelivery
      .mockResolvedValueOnce(delivery({ status: "pending", attempts: 0 }))
      .mockImplementation(never);
    await renderPanel();
    await userEvent.click(button(`Deliveries ${URL_A}`));
    await userEvent.click(await screen.findByRole("button", { name: /^Send again/ }));
    await waitFor(() => expect(announced()).toHaveTextContent("Sending it again"));
    await userEvent.click(await screen.findByRole("button", { name: /^Send again/ }));
    expect(announced()).toBeEmptyDOMElement();
  });
});
