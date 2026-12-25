import { act, render, screen } from "@testing-library/react";

import FeatureFlagsPage from "./page";

const api = vi.hoisted(() => ({ featureFlags: vi.fn() }));
const clerk = vi.hoisted(() => ({ userId: "user_on" }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: clerk.userId }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: null }),
}));

// What is read is kept for a user: each test has a user of its own.
it.each([
  ["user_on", true],
  ["user_off", false],
])("shows the line of the pack's own flag only while it is on (%s)", async (userId, on) => {
  clerk.userId = userId;
  api.featureFlags.mockResolvedValue({ flags: { "feature_flags.example": on } });

  render(<FeatureFlagsPage />);
  expect(await screen.findByRole("list")).toBeInTheDocument();
  await act(async () => {});

  expect(
    screen.queryByText("You see this line because the flag feature_flags.example is on for you here.") !==
      null,
  ).toBe(on);
});
