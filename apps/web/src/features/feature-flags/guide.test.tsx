// The tsx block of docs/features/feature-flags.md is next-week.testing.tsx, which is type-checked and linted with the
// app: this holds the page to that file and renders it. The page's other blocks are run by
// test_feature_flags_guide.py.
import { readFileSync } from "node:fs";
import path from "node:path";
import { act, render, screen } from "@testing-library/react";

import { NextWeek } from "./next-week.testing";

const api = vi.hoisted(() => ({ featureFlags: vi.fn() }));
const clerk = vi.hoisted(() => ({ userId: "user_guide" }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: clerk.userId }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: null }),
}));

const read = (file: string) => readFileSync(path.resolve(import.meta.dirname, file), "utf8");

describe("the guide's way to hide a part of a page", () => {
  it("shows the code that is rendered here", () => {
    const blocks = read("../../../../../docs/features/feature-flags.md").match(/^```tsx hide\n[^]*?^```$/gm);
    const code = read("next-week.testing.tsx").replace(/^(?:\/\/.*\n)+/, "");

    expect(blocks).toEqual([`\`\`\`tsx hide\n${code}\`\`\``]);
  });

  it.each([
    ["off", false, "This week", "Nothing new yet."],
    ["on", true, "This week and next", "Next week: a board for your projects."],
  ])("shows its part while the flag is %s", async (_state, on, title, part) => {
    clerk.userId = `user_guide_${String(on)}`; // a user of its own: what is read is kept for each
    api.featureFlags.mockReset().mockResolvedValue({ flags: { "projects.preview": on } });

    render(<NextWeek />);
    await act(async () => {});

    expect(screen.getByRole("heading")).toHaveTextContent(title);
    expect(screen.getByText(part)).toBeInTheDocument();
    expect(api.featureFlags).toHaveBeenCalledOnce();
  });
});
