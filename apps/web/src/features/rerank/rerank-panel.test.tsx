import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { accessibilityFindings } from "@/ui/axe.testing";

import { RerankPanel } from "./rerank-panel";

const api = vi.hoisted(() => ({ rerank: vi.fn() }));
// What Clerk says: the panel takes the tenant from it and nothing else.
const clerk = vi.hoisted(() => ({ organization: null as { id: string; name: string } | null }));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("next/navigation", () => ({ usePathname: () => "/rerank" }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: clerk.organization, membership: null }),
}));
vi.mock("@/lib/error-reporting", () => ({ reportError: vi.fn() }));

type Answer = Schemas["RerankResponse"];

const PARCELS = "Parcels leave within a day.";
const REFUNDS = "A refund is paid within ten days.";
const SHOP = "The shop opens at nine.";

/** An answer that puts the passages in the order of `indexes`, each with a lower score than the one before. */
const answer = (indexes: number[], over: Partial<Answer> = {}): Answer => ({
  results: indexes.map((index, place) => ({ index, score: 1 - place / 4 })),
  provider: "cohere",
  model: "rerank-v5.0-pro",
  ...over,
});

beforeEach(() => {
  clerk.organization = null;
  api.rerank.mockReset().mockResolvedValue(answer([1, 0, 2]));
});

const question = () => screen.getByRole("textbox", { name: "Question" });
const passages = () => screen.getByRole("textbox", { name: "Passages, one per line" });
const rankButton = () => screen.getByRole("button", { name: "Rank the passages" });
const orderHeading = () => screen.getByRole("heading", { level: 2, name: /^Passages for/ });
/** The persistent live region that says how many passages were ranked. */
const announced = () => screen.getAllByRole("status").find((element) => element.tagName === "P");

async function rank(query: string, text: string = [PARCELS, REFUNDS, SHOP].join("\n")) {
  await userEvent.clear(question());
  if (query) await userEvent.type(question(), query);
  await userEvent.clear(passages());
  if (text) {
    await userEvent.click(passages());
    await userEvent.paste(text);
  }
  await userEvent.click(rankButton());
}

/** A promise the test settles when it chooses: an answer that has not arrived yet. */
function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  let reject: (reason: unknown) => void = () => undefined;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("rerank panel", () => {
  it("shows the form, says what the page is for, and nothing else before the first ranking", () => {
    render(<RerankPanel />);
    expect(screen.getByRole("heading", { level: 1, name: "Reranking" })).toBeInTheDocument();
    expect(screen.getByText(/A page to try the reranker on/)).toHaveTextContent(
      "Nothing is saved. The question and the passages are sent to the reranking provider.",
    );
    expect(question()).toHaveValue("");
    expect(passages()).toHaveValue("");
    expect(screen.queryByRole("heading", { level: 2 })).toBeNull();
    expect(api.rerank).not.toHaveBeenCalled();
  });

  it("lists the passages best first, each with its score, its place and which it was of those entered, and moves focus to the heading", async () => {
    render(<RerankPanel />);
    await rank("when is a refund paid");

    expect(api.rerank).toHaveBeenCalledExactlyOnceWith(null, {
      query: "when is a refund paid",
      documents: [PARCELS, REFUNDS, SHOP],
    });
    expect(orderHeading()).toHaveTextContent("Passages for “when is a refund paid”, best first");
    expect(orderHeading()).toHaveFocus();
    const [first, second, third] = screen.getAllByRole("listitem");
    expect(first).toHaveTextContent(REFUNDS);
    expect(first).toHaveTextContent("Place 1 · score 1 · passage 2 of those entered");
    expect(second).toHaveTextContent(PARCELS);
    expect(second).toHaveTextContent("Place 2 · score 0.75 · passage 1 of those entered");
    expect(third).toHaveTextContent(SHOP);
    expect(screen.getByText(/^Ranked by cohere \(rerank-v5\.0-pro\)\./)).toHaveTextContent(
      "A score is the provider's own: it orders these passages, and compares with nothing else.",
    );
    expect(announced()).toHaveTextContent("3 passages ranked for “when is a refund paid”.");
    expect(question()).toHaveValue("when is a refund paid");
  });

  it("sends each line that holds something as a passage, without the spaces around it", async () => {
    render(<RerankPanel />);
    await rank("  refund   paid ", `  ${PARCELS}  \r\n\n   \n${REFUNDS}\n`);
    expect(api.rerank).toHaveBeenCalledExactlyOnceWith(null, {
      query: "refund paid",
      documents: [PARCELS, REFUNDS],
    });
  });

  it("says one passage, not one passages", async () => {
    api.rerank.mockResolvedValue(answer([0]));
    render(<RerankPanel />);
    await rank("refund", REFUNDS);
    expect(announced()).toHaveTextContent("1 passage ranked for “refund”.");
  });

  it("ranks in the organization that is active", async () => {
    clerk.organization = { id: "org_acme", name: "Acme" };
    render(<RerankPanel />);
    await rank("refund");
    expect(api.rerank).toHaveBeenCalledExactlyOnceWith("org_acme", {
      query: "refund",
      documents: [PARCELS, REFUNDS, SHOP],
    });
  });

  it("says when the order is the mock's, and what the mock does", async () => {
    api.rerank.mockResolvedValue(answer([1, 0, 2], { provider: "mock", model: "shared-words" }));
    render(<RerankPanel />);
    await rank("refund");
    expect(screen.getByText(/^Ranked by mock \(shared-words\)\./)).toBeInTheDocument();
    expect(screen.getByText(/^This is the mock/)).toHaveTextContent(
      "RERANK_MODE, RERANK_PROVIDER and RERANK_API_KEY",
    );
  });

  it("names a provider that names no model, and says nothing of a mock", async () => {
    api.rerank.mockResolvedValue(answer([1, 0, 2], { provider: "compatible", model: "" }));
    render(<RerankPanel />);
    await rank("refund");
    expect(screen.getByText(/^Ranked by compatible\./)).toBeInTheDocument();
    expect(screen.queryByText(/This is the mock/)).toBeNull();
  });

  it.each([
    [0.123456, "0.123"],
    [0.000012345, "0.0000123"],
    [-4.5678, "-4.57"],
    [0, "0"],
  ])("shows the score %s in three significant digits", async (score, written) => {
    api.rerank.mockResolvedValue({ results: [{ index: 0, score }], provider: "jina", model: "m" });
    render(<RerankPanel />);
    await rank("refund", REFUNDS);
    expect(screen.getByRole("listitem")).toHaveTextContent(
      `Place 1 · score ${written} · passage 1 of those entered`,
    );
  });

  it("shows a ranking under way and takes no second one", async () => {
    const pending = deferred<Answer>();
    api.rerank.mockReturnValue(pending.promise);
    render(<RerankPanel />);
    await rank("refund");
    expect(screen.getByRole("button", { name: "Ranking…" })).toBeDisabled();
    expect(screen.getAllByRole("status")[1]).toHaveTextContent("Ranking…");
    await userEvent.type(question(), "{Enter}");
    expect(api.rerank).toHaveBeenCalledOnce();
    pending.resolve(answer([1, 0, 2]));
    await screen.findByRole("heading", { level: 2 });
    expect(rankButton()).toBeEnabled();
    // The person went back to the question while the call ran: the focus stays there.
    expect(question()).toHaveFocus();
  });

  it.each([
    ["no question", "", PARCELS, "Question", "Enter a question."],
    ["a question of spaces", "   ", PARCELS, "Question", "Enter a question."],
    ["more than 1000 characters", "x".repeat(1001), PARCELS, "Question", "Use at most 1000 characters."],
    ["no passage", "refund", "", "Passages, one per line", "Enter at least one passage."],
    ["only empty lines", "refund", " \n\n  \n", "Passages, one per line", "Enter at least one passage."],
    [
      "more than 100 passages",
      "refund",
      Array.from({ length: 101 }, (_, n) => `Passage ${n}`).join("\n"),
      "Passages, one per line",
      "Use at most 100 passages: there are 101.",
    ],
  ])("asks nothing of the server for %s", async (_name, query, text, field, message) => {
    render(<RerankPanel />);
    await userEvent.click(question());
    if (query) await userEvent.paste(query);
    await userEvent.click(passages());
    if (text) await userEvent.paste(text);
    await userEvent.click(rankButton());
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(screen.getByRole("textbox", { name: field })).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("textbox", { name: field })).toHaveAccessibleDescription(message);
    expect(api.rerank).not.toHaveBeenCalled();
  });

  it("counts the characters of a question as the server does, one for an emoji and one for a run of spaces", async () => {
    render(<RerankPanel />);
    await userEvent.click(question());
    await userEvent.paste(`${"🔎".repeat(500)}${" ".repeat(50)}${"x".repeat(499)}`);
    await userEvent.click(passages());
    await userEvent.paste(PARCELS);
    await userEvent.click(rankButton());
    expect(api.rerank).toHaveBeenCalledOnce();
  });

  it("shows what was entered as text, never as markup", async () => {
    api.rerank.mockResolvedValue(answer([0, 1]));
    const { container } = render(<RerankPanel />);
    await rank("<b>refund</b>", "<img src=x onerror=alert(1)>\n<script>alert(2)</script>");
    const [first, second] = screen.getAllByRole("listitem");
    expect(first).toHaveTextContent("<img src=x onerror=alert(1)>");
    expect(second).toHaveTextContent("<script>alert(2)</script>");
    expect(orderHeading()).toHaveTextContent("<b>refund</b>");
    expect(container.querySelector("img, script, iframe, b")).toBeNull();
  });

  it("keeps the last order, and what is now entered, when a call fails", async () => {
    render(<RerankPanel />);
    await rank("refund");
    api.rerank.mockRejectedValueOnce(
      new ApiError(503, "DEPENDENCY_UNAVAILABLE", "The reranker is temporarily unavailable.", "req1"),
    );
    await rank("opening hours");

    expect(screen.getByRole("alert")).toHaveTextContent("The reranker is temporarily unavailable.");
    expect(orderHeading()).toHaveTextContent("Passages for “refund”, best first");
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
    expect(question()).toHaveValue("opening hours");

    api.rerank.mockResolvedValueOnce(answer([2, 0, 1]));
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(orderHeading()).toHaveTextContent("Passages for “opening hours”, best first");
    expect(within(screen.getAllByRole("listitem")[0]!).getByText(SHOP)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(api.rerank).toHaveBeenLastCalledWith(null, {
      query: "opening hours",
      documents: [PARCELS, REFUNDS, SHOP],
    });
  });

  it("announces only what the latest submit ranked", async () => {
    render(<RerankPanel />);
    await rank("refund");
    expect(announced()).toHaveTextContent("3 passages ranked for “refund”.");

    // Refused by the page.
    await rank("");
    expect(announced()).toBeEmptyDOMElement();

    // Failed: the earlier order is still on screen, and not said again.
    api.rerank.mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", "req1"));
    await rank("opening hours");
    expect(orderHeading()).toHaveTextContent("Passages for “refund”");
    expect(announced()).toBeEmptyDOMElement();

    // The same order again is said again.
    await rank("refund");
    expect(announced()).toHaveTextContent("3 passages ranked for “refund”.");
  });

  it.each([
    [
      new ApiError(400, "INVALID_REQUEST", "The reranker refused the request. Try a shorter query.", null),
      "Question",
    ],
    [
      new ApiError(422, "VALIDATION_FAILED", "The request is invalid.", null, {
        fieldErrors: [
          {
            location: "body",
            field: "query",
            message: "A query has 1 to 1000 characters.",
            type: "value_error",
          },
        ],
      }),
      "Question",
    ],
    [
      new ApiError(422, "VALIDATION_FAILED", "The request is invalid.", null, {
        fieldErrors: [
          { location: "body", field: "documents", message: "Give 1 to 100 documents.", type: "value_error" },
        ],
      }),
      "Passages, one per line",
    ],
  ])("puts what the server says about a field next to it: %s", async (error, field) => {
    api.rerank.mockRejectedValue(error);
    render(<RerankPanel />);
    await rank("refund");
    const message = error.fieldErrors[0]?.message ?? error.message;
    const box = screen.getByRole("textbox", { name: field });
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(box).toHaveAttribute("aria-invalid", "true");
    expect(box).toHaveAccessibleDescription(message);
    expect(question()).toHaveValue("refund");
  });

  it("shows what the server says about anything else in the form's own message", async () => {
    api.rerank.mockRejectedValue(
      new ApiError(422, "VALIDATION_FAILED", "The request is invalid.", null, {
        fieldErrors: [
          {
            location: "body",
            field: "documents.1",
            message: "Remove the NUL character.",
            type: "value_error",
          },
        ],
      }),
    );
    render(<RerankPanel />);
    await rank("refund");
    expect(screen.getByRole("alert")).toHaveTextContent("Remove the NUL character.");
  });

  it("says that reranking is not set up here, with nothing to try again", async () => {
    api.rerank.mockRejectedValue(
      new ApiError(503, "NOT_CONFIGURED", "This feature is not configured in this environment.", "req1"),
    );
    render(<RerankPanel />);
    await rank("refund");
    expect(screen.getByRole("alert")).toHaveTextContent("Reranking is not set up in this deployment");
    expect(screen.getByRole("alert")).toHaveTextContent("RERANK_MODE");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it.each([
    [new ApiError(429, "RATE_LIMITED", "Too many requests.", null, { retryAfterSeconds: 30 }), "Slow down"],
    [
      new ApiError(
        429,
        "BUDGET_EXCEEDED",
        "Your reranking calls for today are used up. Try again later.",
        null,
        {
          retryAfterSeconds: 7200,
        },
      ),
      "Limit reached",
    ],
  ])("tells the limits apart: %s", async (error, title) => {
    api.rerank.mockRejectedValue(error);
    render(<RerankPanel />);
    await rank("refund");
    expect(screen.getByRole("alert")).toHaveTextContent(title);
  });

  it("forgets what was entered and ranked when the active organization changes", async () => {
    const view = render(<RerankPanel />);
    await rank("refund");
    clerk.organization = { id: "org_acme", name: "Acme" };
    view.rerender(<RerankPanel />);
    expect(question()).toHaveValue("");
    expect(passages()).toHaveValue("");
    expect(screen.queryByRole("listitem")).toBeNull();
  });

  it("has no accessibility violation before a ranking, with an order, with a refused entry and with an error", async () => {
    const { container } = render(<RerankPanel />);
    expect(await accessibilityFindings(container)).toEqual([]);
    await rank("refund");
    expect(await accessibilityFindings(container)).toEqual([]);
    await rank("refund", "");
    expect(await accessibilityFindings(container)).toEqual([]);
    api.rerank.mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", "req1"));
    await rank("refund");
    expect(await accessibilityFindings(container)).toEqual([]);
  });
});

describe("typing on while a ranking is under way", () => {
  it("leaves the keyboard in the question", async () => {
    const answered = deferred<Answer>();
    api.rerank.mockReturnValue(answered.promise);
    render(<RerankPanel />);
    await userEvent.click(passages());
    await userEvent.paste([PARCELS, REFUNDS, SHOP].join("\n"));
    await userEvent.type(question(), "refund{Enter}");

    await userEvent.type(question(), " paid");
    await act(async () => answered.resolve(answer([1, 0, 2])));

    expect(orderHeading()).toBeInTheDocument();
    expect(question()).toHaveFocus();
    expect(question()).toHaveValue("refund paid");
  });
});

describe("words written right to left (Hebrew, Arabic)", () => {
  it("have their own direction: the question, the passages entered and the passages ranked", async () => {
    api.rerank.mockResolvedValue(answer([0]));
    render(<RerankPanel />);
    expect(question()).toHaveAttribute("dir", "auto");
    expect(passages()).toHaveAttribute("dir", "auto");
    await rank("החזר?", "החזר משולם תוך עשרה ימים.");
    const ranked = within(await screen.findByRole("listitem")).getByText("החזר משולם תוך עשרה ימים.");
    expect(ranked).toHaveAttribute("dir", "auto");
    expect(orderHeading().querySelector("bdi")).toHaveTextContent("החזר?");
  });
});
