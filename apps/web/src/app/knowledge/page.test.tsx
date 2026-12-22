import { render, screen, within } from "@testing-library/react";

import type { Schemas } from "@/lib/api/client";
import { accessibilityFindings } from "@/ui/axe.testing";

import KnowledgePage from "./page";

const api = vi.hoisted(() => ({
  listKnowledgeDocuments: vi.fn(),
  listFiles: vi.fn(),
  llmUsage: vi.fn(),
}));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/knowledge" }));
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
  api.listKnowledgeDocuments.mockResolvedValue({
    items: [],
    next_cursor: null,
    can: { add: true, delete: true },
    available: true,
    answers: true,
  } satisfies Schemas["DocumentPage"]);
  api.llmUsage.mockResolvedValue(USAGE);
});

it("shows the day's tokens below the documents, with no axe violation", async () => {
  const { container } = render(<KnowledgePage />);

  const usage = await screen.findByRole("region", { name: "Token usage" });
  expect(await within(usage).findByText("53 of 500,000 tokens used today")).toBeInTheDocument();
  const documents = screen.getByRole("region", { name: "Documents" });
  expect(documents.compareDocumentPosition(usage)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  expect(await accessibilityFindings(container)).toEqual([]);
});
