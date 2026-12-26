import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { forgetFlags } from "@/lib/flags";

import { FlagsPanel } from "./flags-panel";
import { describeRule, readIds, readPercentage } from "./words";

const api = vi.hoisted(() => ({
  flags: vi.fn(),
  listFlagOverrides: vi.fn(),
  setFlagOverride: vi.fn(),
  deleteFlagOverride: vi.fn(),
}));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/flags" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: null, membership: null }),
}));
vi.mock("@/lib/error-reporting", () => ({ reportError: vi.fn() }));

const ADA = "0b9c1a2e-1111-4a6b-9c3d-000000000001";
const ACME = "0b9c1a2e-2222-4a6b-9c3d-000000000002";

const rule = (over: Partial<Schemas["StoredFlagRule"]> = {}): Schemas["StoredFlagRule"] => ({
  everyone: null,
  percentage: null,
  users: [],
  organizations: [],
  changed_at: "2026-12-01T10:00:00Z",
  revision: "rev-1",
  ...over,
});

const flag = (key: string, over: Partial<Schemas["OperatedFlag"]> = {}): Schemas["OperatedFlag"] => ({
  key,
  declared: true,
  description: `What ${key} does.`,
  default: false,
  browser_visible: true,
  override: null,
  ...over,
});

const report = (...flags: Schemas["OperatedFlag"][]): Schemas["FlagReport"] => ({ flags });

const conflict = new ApiError(409, "CONFLICT", "The flag's rule was changed since you loaded it.", null);
const notFound = new ApiError(404, "NOT_FOUND", "Nothing here.", null);

beforeEach(() => {
  forgetFlags();
  api.flags.mockReset().mockResolvedValue({ flags: { "flags.preview": false } });
  api.listFlagOverrides.mockReset().mockResolvedValue(report(flag("flags.preview")));
  api.setFlagOverride.mockReset();
  api.deleteFlagOverride.mockReset().mockResolvedValue(undefined);
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

afterEach(() => vi.restoreAllMocks());

/** The card of one flag. */
const card = async (key: string) => {
  const heading = await screen.findByRole("heading", { level: 2, name: key });
  const item = heading.closest("li");
  if (!item) throw new Error(`no card for ${key}`);
  return within(item);
};

const change = async (key: string) =>
  userEvent.click((await card(key)).getByRole("button", { name: `Change the rule of ${key}` }));

describe("the page", () => {
  it("lists each flag with what it is and what its rule does", async () => {
    api.listFlagOverrides.mockResolvedValue(
      report(
        flag("tests.a", { browser_visible: false, default: true }),
        flag("tests.b", { override: rule({ percentage: 25, users: [ADA] }) }),
      ),
    );
    render(<FlagsPanel />);

    const a = await card("tests.a");
    expect(a.getByText("What tests.a does.")).toBeInTheDocument();
    expect(a.getByText("Default: on. Only the server sees its value.")).toBeInTheDocument();
    expect(a.getByText("No rule: it answers its default.")).toBeInTheDocument();
    expect(a.queryByRole("button", { name: /Delete the rule/ })).not.toBeInTheDocument();
    const b = await card("tests.b");
    expect(b.getByText("Default: off. Browsers may see its value.")).toBeInTheDocument();
    expect(b.getByText("On for 1 user named here, and for 25% of the rest.")).toBeInTheDocument();
  });

  it("says it is not for someone who is not an operator, with no way to try again", async () => {
    api.listFlagOverrides.mockRejectedValue(notFound);
    render(<FlagsPanel />);

    expect(
      await screen.findByText("Feature flags are not available for your account in this environment."),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Feature flags" })).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("offers to try again when the flags cannot be read", async () => {
    api.listFlagOverrides.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Try again later.", "req_1"),
    );
    render(<FlagsPanel />);

    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await card("flags.preview")).toBeDefined();
    expect(api.listFlagOverrides).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("heading", { level: 1, name: "Feature flags" })).toHaveFocus();
  });
});

describe("the pack's own flag", () => {
  it("shows a note while it is on for the reader, and follows a change made here", async () => {
    api.setFlagOverride.mockImplementation(async () => {
      api.flags.mockResolvedValue({ flags: { "flags.preview": true } });
      return flag("flags.preview", { override: rule({ everyone: true }) });
    });
    render(<FlagsPanel />);
    expect(await screen.findByText(/is off for you in this workspace/)).toBeInTheDocument();
    expect(screen.queryByText(/You see this note/)).not.toBeInTheDocument();

    await change("flags.preview");
    await userEvent.click(screen.getByRole("radio", { name: "On" }));
    await userEvent.click(screen.getByRole("button", { name: "Save the rule" }));

    expect(await screen.findByText(/You see this note because/)).toBeInTheDocument();
  });

  it("takes the note away once the rule that showed it is deleted here", async () => {
    api.flags.mockResolvedValue({ flags: { "flags.preview": true } });
    api.listFlagOverrides.mockResolvedValue(
      report(flag("flags.preview", { override: rule({ everyone: true }) })),
    );
    api.deleteFlagOverride.mockImplementation(async () => {
      api.flags.mockResolvedValue({ flags: { "flags.preview": false } });
    });
    render(<FlagsPanel />);
    expect(await screen.findByText(/You see this note because/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Delete the rule of flags.preview" }));

    expect(await screen.findByText(/is off for you in this workspace/)).toBeInTheDocument();
  });
});

describe("changing a rule", () => {
  it("saves the whole rule with the revision the form was filled from, and returns the focus", async () => {
    const stored = rule({ percentage: 10, organizations: [ACME] });
    api.listFlagOverrides.mockResolvedValue(report(flag("tests.a", { override: stored })));
    api.setFlagOverride.mockResolvedValue(
      flag("tests.a", { override: rule({ percentage: 50, users: [ADA], organizations: [ACME] }) }),
    );
    render(<FlagsPanel />);
    await change("tests.a");

    expect(screen.getByRole("textbox", { name: "Percentage, 0 to 100 (empty: none)" })).toHaveValue("10");
    expect(screen.getByRole("textbox", { name: /Organizations that get it/ })).toHaveValue(ACME);
    const percentage = screen.getByRole("textbox", { name: "Percentage, 0 to 100 (empty: none)" });
    await userEvent.clear(percentage);
    await userEvent.type(percentage, "50");
    await userEvent.type(
      screen.getByRole("textbox", { name: /Users who get it/ }),
      `${ADA.toUpperCase()}, ${ADA}`,
    );
    await userEvent.click(screen.getByRole("button", { name: "Save the rule" }));

    expect(api.setFlagOverride).toHaveBeenCalledExactlyOnceWith("tests.a", {
      everyone: null,
      percentage: 50,
      users: [ADA],
      organizations: [ACME],
      replaces: "rev-1",
    });
    expect(await screen.findByText("Saved the rule of tests.a.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save the rule" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Change the rule of tests.a" })).toHaveFocus();
    expect(
      (await card("tests.a")).getByText(
        "On for 1 user and 1 organization named here, and for 50% of the rest.",
      ),
    ).toBeInTheDocument();
  });

  it("turns a flag off for everyone, naming no rule to replace", async () => {
    api.setFlagOverride.mockResolvedValue(flag("flags.preview", { override: rule({ everyone: false }) }));
    render(<FlagsPanel />);
    await change("flags.preview");
    await userEvent.click(screen.getByRole("radio", { name: "Off, whatever the rest says" }));
    await userEvent.click(screen.getByRole("button", { name: "Save the rule" }));

    expect(api.setFlagOverride).toHaveBeenCalledExactlyOnceWith("flags.preview", {
      everyone: false,
      percentage: null,
      users: [],
      organizations: [],
      replaces: null,
    });
    expect((await card("flags.preview")).getByText("Off for everyone.")).toBeInTheDocument();
  });

  it("keeps a share of nought as nought, which is not the same as no share", async () => {
    // With no share, everyone the rule does not name gets the default, which may be "on".
    const stored = rule({ percentage: 0, users: [ADA] });
    api.listFlagOverrides.mockResolvedValue(report(flag("tests.a", { default: true, override: stored })));
    api.setFlagOverride.mockResolvedValue(flag("tests.a", { default: true, override: stored }));
    render(<FlagsPanel />);
    await change("tests.a");
    expect(screen.getByRole("textbox", { name: "Percentage, 0 to 100 (empty: none)" })).toHaveValue("0");
    await userEvent.click(screen.getByRole("button", { name: "Save the rule" }));

    expect(api.setFlagOverride).toHaveBeenCalledExactlyOnceWith(
      "tests.a",
      expect.objectContaining({ percentage: 0 }),
    );
  });

  it("says so when a save leaves the flag with no rule", async () => {
    api.listFlagOverrides.mockResolvedValue(report(flag("tests.a", { override: rule({ everyone: true }) })));
    api.setFlagOverride.mockResolvedValue(flag("tests.a"));
    render(<FlagsPanel />);
    await change("tests.a");
    await userEvent.click(screen.getByRole("radio", { name: "Leave it to the rest of the rule" }));
    await userEvent.click(screen.getByRole("button", { name: "Save the rule" }));

    expect(await screen.findByText("tests.a now has no rule.")).toBeInTheDocument();
  });

  it.each([
    ["Percentage, 0 to 100 (empty: none)", "101", "Enter a whole number from 0 to 100, or leave it empty."],
    ["Percentage, 0 to 100 (empty: none)", "2.5", "Enter a whole number from 0 to 100, or leave it empty."],
    ["Users who get it (user IDs, one a line)", "ada@example.com", "“ada@example.com” is not an ID."],
    [
      "Organizations that get it (organization IDs, one a line)",
      "org_acme",
      // The sign-in service's ID is the one at hand, and looks like an ID: say which one is meant.
      "“org_acme” is not an ID. A rule takes this app’s own ID, such as 123e4567-e89b-12d3-a456-426614174000, not the sign-in service’s.",
    ],
  ])("refuses %s of %j before anything is sent", async (label, typed, message) => {
    render(<FlagsPanel />);
    await change("flags.preview");
    const field = screen.getByRole("textbox", { name: label });
    await userEvent.type(field, typed);
    await userEvent.click(screen.getByRole("button", { name: "Save the rule" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(field).toHaveAttribute("aria-invalid", "true");
    expect(field).toHaveAccessibleDescription(message);
    expect(api.setFlagOverride).not.toHaveBeenCalled();
  });

  it("puts what the server says of a field next to it", async () => {
    api.setFlagOverride.mockRejectedValue(
      new ApiError(422, "VALIDATION_FAILED", "The request is invalid.", null, {
        fieldErrors: [{ location: "body", field: "percentage", message: "Too much.", type: "value_error" }],
      }),
    );
    render(<FlagsPanel />);
    await change("flags.preview");
    await userEvent.click(screen.getByRole("button", { name: "Save the rule" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Too much.");
  });

  it("shows a failure that is not about what was entered, and keeps the form", async () => {
    api.setFlagOverride.mockRejectedValue(new ApiError(429, "RATE_LIMITED", "Wait a moment.", null));
    render(<FlagsPanel />);
    await change("flags.preview");
    await userEvent.click(screen.getByRole("radio", { name: "On" }));
    await userEvent.click(screen.getByRole("button", { name: "Save the rule" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Too many requests.");
    expect(screen.getByRole("radio", { name: "On" })).toBeChecked();
  });

  it("closes without saving on Cancel, and returns the focus", async () => {
    render(<FlagsPanel />);
    await change("flags.preview");
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("button", { name: "Save the rule" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Change the rule of flags.preview" })).toHaveFocus();
    expect(api.setFlagOverride).not.toHaveBeenCalled();
  });

  it("saves from the revision the form was filled with, also after the list behind it was read again", async () => {
    // Somebody else changes tests.a while its form is open; a refused deletion elsewhere reads the list again.
    api.listFlagOverrides
      .mockResolvedValueOnce(
        report(
          flag("tests.a", { override: rule({ percentage: 10 }) }),
          flag("tests.b", { override: rule({ everyone: true }) }),
        ),
      )
      .mockResolvedValue(
        report(
          flag("tests.a", { override: rule({ everyone: false, revision: "rev-2" }) }),
          flag("tests.b", { override: rule({ everyone: false, revision: "rev-2" }) }),
        ),
      );
    api.deleteFlagOverride.mockRejectedValueOnce(conflict);
    api.setFlagOverride.mockRejectedValueOnce(conflict);
    render(<FlagsPanel />);
    await change("tests.a");
    await userEvent.click(
      (await card("tests.b")).getByRole("button", { name: "Delete the rule of tests.b" }),
    );
    expect(await (await card("tests.a")).findByText("Off for everyone.")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Save the rule" }));

    // The rule the form holds is the one of rev-1: naming rev-2 would undo the other operator's change.
    expect(api.setFlagOverride).toHaveBeenCalledExactlyOnceWith(
      "tests.a",
      expect.objectContaining({ everyone: null, percentage: 10, replaces: "rev-1" }),
    );
    expect(await screen.findByRole("button", { name: "Load it again" })).toBeInTheDocument();
  });

  it("offers the rule as it is now when somebody else changed it, and saves from that", async () => {
    api.listFlagOverrides.mockResolvedValue(report(flag("tests.a", { override: rule({ percentage: 50 }) })));
    api.setFlagOverride.mockRejectedValueOnce(conflict);
    render(<FlagsPanel />);
    await change("tests.a");
    await userEvent.type(screen.getByRole("textbox", { name: /Users who get it/ }), ADA);
    await userEvent.click(screen.getByRole("button", { name: "Save the rule" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("changed since you loaded it");
    api.listFlagOverrides.mockResolvedValue(
      report(flag("tests.a", { override: rule({ everyone: false, revision: "rev-2" }) })),
    );
    await userEvent.click(screen.getByRole("button", { name: "Load it again" }));

    await waitFor(() =>
      expect(screen.getByRole("radio", { name: "Off, whatever the rest says" })).toBeChecked(),
    );
    expect(screen.getByRole("textbox", { name: /Users who get it/ })).toHaveValue("");
    api.setFlagOverride.mockResolvedValue(flag("tests.a", { override: rule({ everyone: false }) }));
    await userEvent.click(screen.getByRole("button", { name: "Save the rule" }));
    expect(api.setFlagOverride.mock.calls.at(-1)?.[1].replaces).toBe("rev-2");
  });
});

describe("deleting a rule", () => {
  it("asks first, and then shows the flag without a rule", async () => {
    api.listFlagOverrides.mockResolvedValue(report(flag("tests.a", { override: rule({ everyone: true }) })));
    vi.spyOn(window, "confirm").mockReturnValueOnce(false);
    render(<FlagsPanel />);
    const remove = (await card("tests.a")).getByRole("button", { name: "Delete the rule of tests.a" });

    await userEvent.click(remove);
    expect(api.deleteFlagOverride).not.toHaveBeenCalled();
    await userEvent.click(remove);

    expect(api.deleteFlagOverride).toHaveBeenCalledExactlyOnceWith("tests.a", "rev-1");
    expect((await card("tests.a")).getByText("No rule: it answers its default.")).toBeInTheDocument();
    expect(screen.getByText("Deleted the rule of tests.a.")).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Change the rule of tests.a" })).toHaveFocus(),
    );
  });

  it.each([
    ["deletes it", undefined],
    ["finds it gone already", notFound],
  ])("takes the rule of a flag declared no more off the list when it %s", async (_case, failure) => {
    api.listFlagOverrides.mockResolvedValue(
      report(
        flag("tests.old", {
          declared: false,
          description: null,
          default: null,
          override: rule({ everyone: true }),
        }),
      ),
    );
    if (failure) api.deleteFlagOverride.mockRejectedValue(failure);
    render(<FlagsPanel />);
    const old = await card("tests.old");
    expect(old.getByText(/No module declares this flag any more/)).toBeInTheDocument();
    expect(old.queryByRole("button", { name: /Change the rule/ })).not.toBeInTheDocument();

    await userEvent.click(old.getByRole("button", { name: "Delete the rule of tests.old" }));

    await waitFor(() => expect(screen.queryByText("tests.old")).not.toBeInTheDocument());
    expect(screen.getByRole("heading", { level: 1, name: "Feature flags" })).toHaveFocus();
  });

  it("deletes nothing when somebody else changed the rule, and shows the rule as it is now", async () => {
    api.listFlagOverrides
      .mockResolvedValueOnce(report(flag("tests.a", { override: rule({ percentage: 10 }) })))
      .mockResolvedValue(report(flag("tests.a", { override: rule({ everyone: false, revision: "rev-2" }) })));
    api.deleteFlagOverride.mockRejectedValueOnce(
      new ApiError(409, "CONFLICT", "The flag's rule was changed since you loaded it.", null),
    );
    render(<FlagsPanel />);
    const remove = (await card("tests.a")).getByRole("button", { name: "Delete the rule of tests.a" });

    await userEvent.click(remove);

    const shown = await card("tests.a");
    expect(await shown.findByText("Off for everyone.")).toBeInTheDocument();
    expect(shown.getByText(/so nothing was deleted/)).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("so nothing was deleted");
    await waitFor(() => expect(remove).toHaveFocus());

    // Asked again of the rule now shown, it is that one's revision that goes.
    await userEvent.click(remove);

    expect(api.deleteFlagOverride).toHaveBeenLastCalledWith("tests.a", "rev-2");
    expect(await shown.findByText("No rule: it answers its default.")).toBeInTheDocument();
    expect(shown.queryByText(/so nothing was deleted/)).not.toBeInTheDocument();
  });

  it("keeps the rule and says why when the delete fails", async () => {
    api.listFlagOverrides.mockResolvedValue(report(flag("tests.a", { override: rule({ everyone: true }) })));
    api.deleteFlagOverride.mockRejectedValue(new ApiError(429, "RATE_LIMITED", "Wait a moment.", null));
    render(<FlagsPanel />);

    await userEvent.click(
      (await card("tests.a")).getByRole("button", { name: "Delete the rule of tests.a" }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("Too many requests.");
    expect((await card("tests.a")).getByText("On for everyone.")).toBeInTheDocument();
  });
});

describe("the words", () => {
  it("says what each part of a rule does", () => {
    expect(describeRule(rule({ percentage: 0 }))).toBe(
      "On for 0% of organizations, and of users on their own.",
    );
    expect(describeRule(rule({ users: [ADA, ACME] }))).toBe(
      "On for 2 users named here; everyone else gets the default.",
    );
    expect(describeRule(rule({ everyone: false, users: [ADA] }))).toBe("Off for everyone.");
  });

  it("reads a percentage and a list of IDs", () => {
    expect(readPercentage(" 7 ")).toEqual({ value: 7 });
    expect(readPercentage("")).toEqual({ value: null });
    expect(readPercentage("-1")).toHaveProperty("error");
    expect(readIds("")).toEqual({ value: [] });
    const many = Array.from(
      { length: 1_001 },
      (_, n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
    );
    expect(readIds(many.slice(0, 1_000).join("\n"))).toEqual({ value: many.slice(0, 1_000) });
    expect(readIds(many.join("\n"))).toEqual({ error: "Name at most 1,000." });
    expect(readIds("x".repeat(60))).toEqual({ error: `“${"x".repeat(40)}…” is not an ID.` });
  });
});
