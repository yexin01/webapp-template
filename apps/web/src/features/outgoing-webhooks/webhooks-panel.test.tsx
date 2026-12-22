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
  createWebhookTest: vi.fn(),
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

  it("is only for administrators of an organization, and says so", async () => {
    clerk.organization = { id: "org_1", name: "Acme" };
    api.listWebhookEndpoints.mockRejectedValue(new ApiError(403, "FORBIDDEN", "Not permitted.", "req1"));
    render(<WebhooksPanel />);
    expect(await screen.findByText("Only administrators manage webhooks")).toBeInTheDocument();
    expect(screen.queryByLabelText("Address to send to")).toBeNull();
    expect(api.listWebhookEndpoints).toHaveBeenCalledWith("org_1", { signal: expect.any(AbortSignal) });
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
  it("turns it off and on with its address and events kept", async () => {
    api.setWebhookEndpoint.mockResolvedValueOnce(endpoint({ enabled: false, disabled_reason: "owner" }));
    await renderPanel();
    await userEvent.click(button(`Turn off ${URL_A}`));
    expect(api.setWebhookEndpoint).toHaveBeenCalledWith(null, "e1", {
      url: URL_A,
      events: ["project.created"],
      enabled: false,
    });
    expect(await screen.findByRole("button", { name: `Turn on ${URL_A}` })).toBeInTheDocument();
    api.setWebhookEndpoint.mockResolvedValueOnce(endpoint());
    await userEvent.click(button(`Turn on ${URL_A}`));
    expect(api.setWebhookEndpoint).toHaveBeenLastCalledWith(null, "e1", {
      url: URL_A,
      events: ["project.created"],
      enabled: true,
    });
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
      enabled: true,
    });
    expect(await screen.findByRole("heading", { name: "https://example.com/v2" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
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
    api.createWebhookTest.mockResolvedValue(delivery({ event: "endpoint.test", status: "pending" }));
    await renderPanel();
    await userEvent.click(button(`Deliveries ${URL_A}`));
    await screen.findByRole("list", { name: `Deliveries to ${URL_A}` });
    await userEvent.click(button(`Send test ${URL_A}`));
    expect(api.createWebhookTest).toHaveBeenCalledWith(null, "e1");
    await waitFor(() => expect(api.listWebhookDeliveries).toHaveBeenCalledTimes(2));
    expect(announced()).toHaveTextContent("Test event queued");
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
