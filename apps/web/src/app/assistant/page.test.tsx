import { render, screen, within } from "@testing-library/react";

import type { Schemas } from "@/lib/api/client";
import { accessibilityFindings } from "@/ui/axe.testing";

import AssistantPage from "./page";

const api = vi.hoisted(() => ({
  listConversations: vi.fn(),
  listMessages: vi.fn(),
  llmUsage: vi.fn(),
}));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: null, membership: null }),
}));

const USAGE: Schemas["LLMUsage"] = {
  day: "2026-12-22",
  used: 53,
  limit: 500000,
  resets_at: "2026-12-23T00:00:00Z",
  features: [],
};

beforeEach(() => {
  api.listConversations.mockResolvedValue({
    items: [],
    next_cursor: null,
    can: { use: true },
    available: true,
  } satisfies Schemas["ConversationPage"]);
  api.listMessages.mockResolvedValue({ items: [], next_cursor: null, can: { use: true } });
  api.llmUsage.mockResolvedValue(USAGE);
});

it("shows the day's tokens below the conversation, with no axe violation", async () => {
  const { container } = render(<AssistantPage />);

  const usage = await screen.findByRole("region", { name: "Token usage" });
  expect(await within(usage).findByText("53 of 500,000 tokens used today")).toBeInTheDocument();
  const conversation = await screen.findByRole("region", { name: "Conversation" });
  expect(conversation.compareDocumentPosition(usage)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  expect(await accessibilityFindings(container)).toEqual([]);
});
