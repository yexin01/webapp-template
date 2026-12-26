import { readFileSync } from "node:fs";
import path from "node:path";

import { act, configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { AssistantEvent } from "@/lib/api/assistant-stream";
import type { Schemas } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

import { AssistantPanel } from "./assistant-panel";
import { POLL_MS } from "./use-thread";

// How long a wait may take before it fails: the default second is short for this panel on a busy machine.
configure({ asyncUtilTimeout: 4000 });

const api = vi.hoisted(() => ({
  listConversations: vi.fn(),
  getConversation: vi.fn(),
  createConversation: vi.fn(),
  deleteConversation: vi.fn(),
  listMessages: vi.fn(),
  sendMessage: vi.fn(),
}));
vi.mock("@/lib/api/use-api", () => ({ useApi: () => api }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user_1" }),
  useClerk: () => ({ status: "ready" }),
  useOrganization: () => ({ isLoaded: true, organization: null, membership: null }),
}));

const NOW = "2026-12-22T10:00:00Z";

const conversation = (id: string, title: string): Schemas["Conversation"] => ({
  id,
  title,
  created_at: NOW,
  updated_at: NOW,
});

const said = (
  id: string,
  role: "user" | "assistant",
  text: string,
  more: Partial<Schemas["Message"]> = {},
): Schemas["Message"] => ({
  id,
  role,
  parts: text ? [{ type: "text", text }] : [],
  status: "complete",
  error_code: null,
  usage: { input_tokens: 1, output_tokens: 1, cached_input_tokens: 0 },
  created_at: NOW,
  completed_at: NOW,
  ...more,
});

const conversations = (
  items: Schemas["Conversation"][],
  more: Partial<Schemas["ConversationPage"]> = {},
): Schemas["ConversationPage"] => ({
  items,
  next_cursor: null,
  can: { use: true },
  available: true,
  ...more,
});

/** A page of messages: newest first, as the API lists them. */
const messages = (items: Schemas["Message"][], nextCursor: string | null = null): Schemas["MessagePage"] => ({
  items,
  next_cursor: nextCursor,
  can: { use: true },
});

/** One call of sendMessage, driven by the test: the events of its answer and how the stream ends. */
type Run = {
  conversationId: string;
  message: Schemas["MessageSend"];
  signal: AbortSignal;
  emit: (...events: AssistantEvent[]) => Promise<void>;
  /** The stream ends without "completed" or "failed". */
  cut: () => Promise<void>;
  refuse: (error: unknown) => Promise<void>;
};
let runs: Run[] = [];

function driveSends() {
  runs = [];
  api.sendMessage.mockImplementation(
    (
      _org: string | null,
      conversationId: string,
      message: Schemas["MessageSend"],
      { signal, onEvent }: { signal: AbortSignal; onEvent: (event: AssistantEvent) => void },
    ) =>
      new Promise((resolve, reject) => {
        signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
        runs.push({
          conversationId,
          message,
          signal,
          emit: (...events) =>
            act(async () => {
              for (const event of events) {
                onEvent(event);
                if (event.type === "completed" || event.type === "failed") resolve(event);
              }
            }),
          cut: () => act(async () => resolve(null)),
          refuse: (error) => act(async () => reject(error)),
        });
      }),
  );
}

const started = (run: Run, answerId = "a1"): AssistantEvent => ({
  type: "started",
  conversation_id: run.conversationId,
  user_message_id: run.message.id,
  message_id: answerId,
});
const textEvent = (value: string): AssistantEvent => ({ type: "text", text: value });
const completed = (id: string, text: string): AssistantEvent => ({
  type: "completed",
  message: said(id, "assistant", text),
});

beforeEach(() => {
  api.listConversations.mockReset().mockResolvedValue(conversations([]));
  api.getConversation.mockReset().mockResolvedValue(conversation("c1", "Hello there"));
  api.createConversation.mockReset().mockResolvedValue(conversation("c1", ""));
  api.deleteConversation.mockReset().mockResolvedValue(undefined);
  api.listMessages.mockReset().mockResolvedValue(messages([]));
  api.sendMessage.mockReset();
  driveSends();
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

afterEach(() => vi.useRealTimers());

const box = () => screen.getByLabelText<HTMLTextAreaElement>("Message");
const thread = () => screen.getByRole("region", { name: "Conversation" });
/** What a screen reader is told of the latest answer. */
const announced = () => screen.getByRole("status", { name: "Latest answer" }).textContent;

/** The panel with its conversation list and the open thread loaded. */
async function renderPanel() {
  const view = render(<AssistantPanel />);
  await screen.findByRole("region", { name: "Conversation" });
  return view;
}

/** Types a message, presses Enter and waits for the call that sends it. */
async function ask(text: string, user = userEvent.setup()) {
  const before = runs.length;
  await user.type(box(), text);
  await user.keyboard("{Enter}");
  await waitFor(() => expect(runs).toHaveLength(before + 1));
  return runs.at(-1)!;
}

/** Fake timers that userEvent and waitFor move on with. */
function fakeTimers() {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  return userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
}
const poll = () => act(() => vi.advanceTimersByTimeAsync(POLL_MS));

describe("the conversations", () => {
  it("opens the newest one, with its messages oldest first", async () => {
    api.listConversations.mockResolvedValue(
      conversations([conversation("c2", "Second"), conversation("c1", "First")]),
    );
    api.listMessages.mockResolvedValue(
      messages([said("a1", "assistant", "An answer."), said("u1", "user", "A question.")]),
    );
    await renderPanel();

    expect(await within(thread()).findByText("An answer.")).toBeInTheDocument();
    expect(api.listMessages).toHaveBeenCalledWith(null, "c2", null, expect.anything());
    const shown = within(thread())
      .getAllByRole("listitem")
      .map((item) => item.textContent);
    expect(shown[0]).toContain("A question.");
    expect(shown[1]).toContain("An answer.");
    expect(screen.getByRole("button", { name: "Second" })).toHaveAttribute("aria-current", "true");
  });

  it("opens another, and starts a new one", async () => {
    api.listConversations.mockResolvedValue(
      conversations([conversation("c2", "Second"), conversation("c1", "First")]),
    );
    api.listMessages.mockImplementation(async (_org: unknown, id: string) =>
      messages([said(`${id}-u`, "user", `Question of ${id}`)]),
    );
    const user = userEvent.setup();
    await renderPanel();
    await screen.findByText("Question of c2");

    await user.click(screen.getByRole("button", { name: "First" }));
    expect(await screen.findByText("Question of c1")).toBeInTheDocument();
    expect(screen.queryByText("Question of c2")).toBeNull();

    await user.click(screen.getByRole("button", { name: "New conversation" }));
    expect(await screen.findByText("No messages yet")).toBeInTheDocument();
    // Nothing is made on the server until something is asked.
    expect(api.createConversation).not.toHaveBeenCalled();
  });

  it("deletes one after a question, and leaves a new one open if it was the open one", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "First")]));
    api.listMessages.mockResolvedValue(messages([said("u1", "user", "A question.")]));
    const user = userEvent.setup();
    await renderPanel();
    await screen.findByText("A question.");

    vi.mocked(window.confirm).mockReturnValueOnce(false);
    await user.click(screen.getByRole("button", { name: "Delete First" }));
    expect(api.deleteConversation).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Delete First" }));
    await waitFor(() => expect(screen.queryByText("A question.")).toBeNull());
    expect(api.deleteConversation).toHaveBeenCalledWith(null, "c1");
    expect(screen.getByText("No conversations yet.")).toBeInTheDocument();
    expect(screen.getByText("No messages yet")).toBeInTheDocument();
  });

  it("says what to set when there is no model, and takes no message", async () => {
    api.listConversations.mockResolvedValue(conversations([], { available: false }));
    await renderPanel();
    // The words the other pages use for it, for whoever reads them: what is wrong, then who sets what.
    const words =
      "No language model is set up, so nothing can be asked. Whoever runs this app sets LLM_MODE to mock, or to " +
      "sandbox or live with LLM_PROVIDER, LLM_API_KEY and LLM_MODEL.";
    expect(
      await screen.findByText((_, node) => node?.tagName === "P" && node.textContent === words),
    ).toBeInTheDocument();
    expect(box()).toBeDisabled();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("shows why the list could not be read, and reads it again", async () => {
    api.listConversations.mockRejectedValueOnce(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", null));
    const user = userEvent.setup();
    render(<AssistantPanel />);
    await user.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("No conversations yet.")).toBeInTheDocument();
  });
});

describe("a message and its answer", () => {
  it("makes the conversation, shows the answer as it is written and names the conversation", async () => {
    await renderPanel();
    const run = await ask("Hello there");

    expect(api.createConversation).toHaveBeenCalledWith(null, expect.any(String));
    expect(run.conversationId).toBe("c1");
    expect(run.message).toEqual({ id: expect.stringMatching(/^[0-9a-f-]{36}$/), text: "Hello there" });
    // It shows from the first moment that it is working, and can be stopped.
    expect(within(thread()).getByText("Hello there")).toBeInTheDocument();
    expect(within(thread()).getByText("Working…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    expect(box()).toHaveValue("");

    await run.emit(started(run), textEvent("Good "), textEvent("morning"));
    expect(await within(thread()).findByText("Good morning")).toBeInTheDocument();
    expect(within(thread()).getByText("Writing…")).toBeInTheDocument();
    // Not read out letter by letter: what a screen reader was told is that an answer is coming.
    expect(announced()).toBe("The assistant is answering.");
    expect(await screen.findByRole("button", { name: "Hello there" })).toHaveAttribute(
      "aria-current",
      "true",
    );

    await run.emit(textEvent(", friend."), completed("a1", "Good morning, friend."));
    expect(within(thread()).getByText("Good morning, friend.")).toBeInTheDocument();
    expect(announced()).toBe("The assistant answered: Good morning, friend.");
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
    expect(api.createConversation).toHaveBeenCalledOnce();
  });

  it("sends with Enter; Shift+Enter breaks the line; an input method keeps its Enter", async () => {
    const user = userEvent.setup();
    await renderPanel();
    await user.type(box(), "one{Shift>}{Enter}{/Shift}two");
    expect(box()).toHaveValue("one\ntwo");
    fireEvent.keyDown(box(), { key: "Enter", isComposing: true });
    fireEvent.keyDown(box(), { key: "Enter", keyCode: 229 });
    expect(api.createConversation).not.toHaveBeenCalled();

    await user.keyboard("{Enter}");
    await waitFor(() => expect(runs).toHaveLength(1));
    expect(runs[0]!.message.text).toBe("one\ntwo");
  });

  it("refuses an empty message and one that is too long, in the box", async () => {
    const user = userEvent.setup();
    await renderPanel();
    await user.type(box(), "   ");
    await user.click(screen.getByRole("button", { name: "Send" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Write a message first.");

    fireEvent.change(box(), { target: { value: "a".repeat(20_001) } });
    await user.click(screen.getByRole("button", { name: "Send" }));
    expect(screen.getByRole("alert")).toHaveTextContent("at most 20,000 characters");
    expect(api.createConversation).not.toHaveBeenCalled();
  });

  it("shows what each tool did as a line that opens, with its addresses as links", async () => {
    await renderPanel();
    const run = await ask("Look it up");
    await run.emit(started(run), {
      type: "tool_started",
      call_id: "t1",
      name: "any_tool",
      label: "Search the web",
      arguments: '{"query":"cats"}',
    });
    const line = within(thread()).getByText("Search the web").closest("details")!;
    expect(line).toHaveTextContent("working…");
    expect(line).toHaveTextContent('{"query":"cats"}');
    expect(line).not.toHaveAttribute("open");

    await run.emit({
      type: "tool_finished",
      call_id: "t1",
      ok: true,
      sources: ["https://example.com/cats", "javascript:alert(1)"],
      documents: [],
    });
    expect(line).toHaveTextContent("done");
    const links = within(line).getAllByRole("link", { hidden: true });
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAttribute("href", "https://example.com/cats");
    expect(links[0]).toHaveAttribute("rel", expect.stringContaining("noreferrer"));
    // What is not an http(s) address stays text.
    expect(line).toHaveTextContent("javascript:alert(1)");

    await run.emit({ type: "tool_started", call_id: "t2", name: "x", label: "Read a page", arguments: "{}" });
    await run.emit({ type: "tool_finished", call_id: "t2", ok: false, sources: [], documents: [] });
    expect(within(thread()).getByText("Read a page").closest("details")).toHaveTextContent("failed");
  });

  it("keeps a javascript: link of an answer as text", async () => {
    await renderPanel();
    const run = await ask("Give me a link");
    await run.emit(
      started(run),
      completed("a1", "[click me](javascript:alert(1)) and [docs](https://a.example/x)"),
    );
    const answer = within(thread()).getAllByRole("listitem").at(-1)!;
    expect(answer).toHaveTextContent("[click me](javascript:alert(1))");
    const [link, ...others] = within(answer).getAllByRole("link");
    expect(others).toHaveLength(0);
    // The address is shown beside a text that hides it, and is followed only on a click.
    expect(link).toHaveAttribute("href", "https://a.example/x");
    expect(answer).toHaveTextContent("docs, opens in a new tab (https://a.example/x)");
    expect(link).toHaveAttribute("rel", "noopener noreferrer nofollow");
    expect(link).toHaveAttribute("target", "_blank");
  });

  it("shows the whole host beside a link's text, however long it is", async () => {
    const host = `your-bank.example.${"a".repeat(130)}.attacker.example`;
    await renderPanel();
    const run = await ask("Where is my bank?");
    await run.emit(
      started(run),
      completed("a1", `Sign in at [your bank](https://${host}/${"p".repeat(300)}).`),
    );
    const answer = within(thread()).getAllByRole("listitem").at(-1)!;
    expect(answer).toHaveTextContent(`your bank, opens in a new tab (https://${host}/…)`);
    // What a screen reader is told names the host too.
    expect(announced()).toContain(`https://${host}/`);
  });

  it("shows a very long answer whole, and follows it only while the reader is at its end", async () => {
    await renderPanel();
    const run = await ask("Tell me everything");
    const view = thread();
    // jsdom has no layout: the box is 100 high and what is in it 1000.
    let height = 1000;
    Object.defineProperty(view, "scrollHeight", { configurable: true, get: () => height });
    Object.defineProperty(view, "clientHeight", { configurable: true, value: 100 });

    await run.emit(started(run), textEvent("First part. "));
    await within(view).findByText(/First part/);
    await waitFor(() => expect(view.scrollTop).toBe(1000));

    // The reader goes up: the answer goes on, and the view stays where it is.
    view.scrollTop = 200;
    fireEvent.scroll(view);
    height = 2000;
    const long = "word ".repeat(60_000);
    await run.emit(textEvent(long));
    await waitFor(() => expect(view.textContent!.length).toBeGreaterThan(long.length));
    expect(view.scrollTop).toBe(200);

    // Back at the end, it follows again.
    view.scrollTop = 1900;
    fireEvent.scroll(view);
    height = 3000;
    await run.emit(textEvent(" The end."));
    await within(view).findByText(/The end\./);
    await waitFor(() => expect(view.scrollTop).toBe(3000));
  });
});

describe("an answer that does not end well", () => {
  it("stops before the first word, and asks what was kept", async () => {
    const user = fakeTimers();
    await renderPanel();
    const run = await ask("Never mind", user);
    api.listMessages.mockResolvedValue(
      messages([
        said("a1", "assistant", "", { status: "cancelled" }),
        said(run.message.id, "user", "Never mind"),
      ]),
    );

    await user.click(screen.getByRole("button", { name: "Stop" }));
    expect(run.signal.aborted).toBe(true);
    expect(within(thread()).getByText("Stopped.")).toBeInTheDocument();
    expect(announced()).toBe("Stopped.");
    expect(box()).toHaveFocus();

    await poll();
    await poll();
    await poll();
    // The API had kept the message: what it stored is shown, once, and it is asked no more.
    expect(within(thread()).getAllByRole("listitem")).toHaveLength(2);
    expect(api.listMessages).toHaveBeenCalledTimes(2);
  });

  it("says who has to fix a refusal of the provider, and offers no Try again", async () => {
    await renderPanel();
    const run = await ask("Hello");
    await run.refuse(new ApiError(503, "NOT_CONFIGURED", "The language model refused the request.", "req_1"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The language model refused the request. Whoever runs this app sets LLM_MODE to mock",
    );
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(box()).toHaveValue("Hello");
  });

  it("offers no Try again for an answer the provider refused to give, now or when it is read later", async () => {
    await renderPanel();
    const run = await ask("Hello");
    await run.emit(started(run), { type: "failed", code: "NOT_CONFIGURED", message: "Refused." });
    expect(within(thread()).getByText("Refused.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("says of a stored answer that was refused who has to act", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "Titled")]));
    api.listMessages.mockResolvedValue(
      messages([
        said("a1", "assistant", "", { status: "failed", error_code: "NOT_CONFIGURED" }),
        said("u1", "user", "Hello"),
      ]),
    );
    await renderPanel();
    expect(
      await within(thread()).findByText(
        "No language model is configured, or the provider refused the request. Whoever runs this app has to set " +
          "that right.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("shows an answer whose stream ends with nothing as interrupted", async () => {
    await renderPanel();
    const run = await ask("Hello");
    await run.cut();
    expect(within(thread()).getByText("The answer was interrupted.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("keeps what was said when a stop comes while it is written", async () => {
    const user = userEvent.setup();
    await renderPanel();
    const run = await ask("Count", user);
    await run.emit(started(run), textEvent("One, two,"));
    await within(thread()).findByText("One, two,");
    const stop = screen.getByRole("button", { name: "Stop" });
    await user.click(stop);
    expect(within(thread()).getByText("One, two,")).toBeInTheDocument();
    expect(within(thread()).getByText("Stopped. What was said is kept.")).toBeInTheDocument();
    // Send is another button: one button under both names would be a submit button while Stop is still pressed.
    expect(screen.getByRole("button", { name: "Send" })).not.toBe(stop);
  });

  it("is asked again with a new ID and the same words", async () => {
    const user = userEvent.setup();
    await renderPanel();
    const run = await ask("Try this", user);
    await run.emit(started(run), { type: "failed", code: "time_up", message: "It took too long." });
    expect(within(thread()).getByText("It took too long.")).toBeInTheDocument();
    expect(announced()).toBe("It took too long.");
    api.listMessages.mockResolvedValue(
      messages([
        said("a1", "assistant", "", { status: "failed", error_code: "time_up" }),
        said(run.message.id, "user", "Try this"),
      ]),
    );

    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(runs).toHaveLength(2));
    expect(runs[1]!.message.text).toBe("Try this");
    expect(runs[1]!.message.id).not.toBe(run.message.id);
  });

  it("is sent again with the same ID while the API may not have it", async () => {
    const user = userEvent.setup();
    await renderPanel();
    const run = await ask("Are you there", user);
    await run.refuse(ApiError.network());
    // Not stored: it leaves the thread, and the words are back in the box.
    await waitFor(() => expect(box()).toHaveValue("Are you there"));
    expect(within(thread()).queryByText("Are you there")).toBeNull();

    await user.click(box());
    await user.keyboard("{Enter}");
    await waitFor(() => expect(runs).toHaveLength(2));
    expect(runs[1]!.message.id).toBe(run.message.id);
  });

  it("is not sent again when the connection was lost after the API kept the message", async () => {
    await renderPanel();
    const run = await ask("Keep this");
    api.listMessages.mockResolvedValue(
      messages([
        said("a1", "assistant", "", { status: "running", completed_at: null }),
        said(run.message.id, "user", "Keep this"),
      ]),
    );
    await run.refuse(ApiError.network());
    await waitFor(() => expect(api.listMessages).toHaveBeenCalled());
    expect(box()).toHaveValue("");
    expect(within(thread()).getByText(/An answer is being written/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("shows why the API refused a message, and keeps the words", async () => {
    await renderPanel();
    const run = await ask("Too soon");
    await run.refuse(new ApiError(429, "RATE_LIMITED", "Too many messages. Wait a moment.", "req9"));
    expect(await screen.findByRole("alert")).toHaveTextContent(/wait/i);
    expect(box()).toHaveValue("Too soon");
    expect(announced()).toBe("");
  });

  it("can be tried again from the message that says why, with what is in the box then", async () => {
    const user = userEvent.setup();
    await renderPanel();
    const run = await ask("First try", user);
    await run.refuse(ApiError.network());
    await screen.findByRole("alert");
    await user.type(box(), ", edited");

    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(runs).toHaveLength(2));
    expect(runs[1]!.message.text).toBe("First try, edited");
    // The conversation made for the first try is the one that is used.
    expect(runs[1]!.conversationId).toBe("c1");
    expect(api.createConversation).toHaveBeenCalledOnce();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("stops before the conversation exists: nothing is sent, and the next message uses it", async () => {
    let made: (conversation: Schemas["Conversation"]) => void = () => undefined;
    api.createConversation.mockReturnValueOnce(new Promise((resolve) => (made = resolve)));
    const user = userEvent.setup();
    await renderPanel();
    await user.type(box(), "Too quick{Enter}");
    await user.click(screen.getByRole("button", { name: "Stop" }));
    await act(async () => made(conversation("c1", "")));
    expect(api.sendMessage).not.toHaveBeenCalled();
    expect(box()).toHaveValue("Too quick");
    expect(within(thread()).queryByText("Too quick")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(runs).toHaveLength(1));
    expect(runs[0]!.conversationId).toBe("c1");
    expect(api.createConversation).toHaveBeenCalledOnce();
  });

  it("in a conversation deleted elsewhere keeps the words, and starts a new one with them", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("gone", "Old one")]));
    api.listMessages.mockResolvedValueOnce(messages([said("u0", "user", "Before")]));
    const user = userEvent.setup();
    await renderPanel();
    await screen.findByText("Before");

    const run = await ask("Still here?", user);
    api.listMessages.mockRejectedValue(new ApiError(404, "NOT_FOUND", "Not found.", null));
    await run.refuse(new ApiError(404, "NOT_FOUND", "Not found.", null));

    expect(await screen.findByText(/This conversation was deleted/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Old one" })).toBeNull();
    expect(box()).toHaveValue("Still here?");
    api.createConversation.mockResolvedValue(conversation("c2", ""));
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(runs).toHaveLength(2));
    expect(runs[1]!.conversationId).toBe("c2");
  });

  it("stops when the page is left", async () => {
    const view = await renderPanel();
    const run = await ask("Long task");
    view.unmount();
    expect(run.signal.aborted).toBe(true);
  });
});

describe("an answer written elsewhere: the page opened again, or another tab", () => {
  const written = messages([
    said("a1", "assistant", "", { status: "running", completed_at: null }),
    said("u1", "user", "Still going?"),
  ]);
  const ended = messages([said("a1", "assistant", "Done now."), said("u1", "user", "Still going?")]);

  beforeEach(() => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "Still going?")]));
  });

  it("is not asked about while the tab is hidden, and at once when the reader comes back", async () => {
    fakeTimers();
    let state: DocumentVisibilityState = "visible";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => state);
    const turn = (next: DocumentVisibilityState) =>
      act(async () => {
        state = next;
        document.dispatchEvent(new Event("visibilitychange"));
      });
    api.listMessages.mockResolvedValue(written);
    await renderPanel();
    await within(thread()).findByText(/An answer is being written/);

    await turn("hidden");
    await poll();
    await poll();
    expect(api.listMessages).toHaveBeenCalledTimes(1);

    await turn("visible");
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(api.listMessages).toHaveBeenCalledTimes(2);
    await poll();
    expect(api.listMessages).toHaveBeenCalledTimes(3);
  });

  it("keeps to the usual schedule for a wait that begins after the reader came back", async () => {
    fakeTimers();
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    api.listMessages.mockResolvedValueOnce(messages([said("u0", "user", "Earlier")]));
    await renderPanel();
    await screen.findByText("Earlier");
    // Away and back while nothing was waited for.
    await act(async () => void document.dispatchEvent(new Event("visibilitychange")));

    const run = await ask("From this tab", user);
    api.listMessages.mockResolvedValueOnce(written).mockResolvedValue(ended);
    await run.refuse(new ApiError(409, "CONFLICT", "An answer is still being written.", null));
    await within(thread()).findByText(/An answer is being written/);
    // Twice so far: the load, and the read the refusal asked for. The next is POLL_MS away, not at once.
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS / 2));

    expect(api.listMessages).toHaveBeenCalledTimes(2);
    await poll();
    expect(api.listMessages).toHaveBeenCalledTimes(3);
  });

  it("is waited for: the conversation is read again until the run has ended", async () => {
    fakeTimers();
    api.listMessages.mockResolvedValueOnce(written).mockResolvedValueOnce(written).mockResolvedValue(ended);
    await renderPanel();
    expect(await within(thread()).findByText(/An answer is being written/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();

    await poll();
    expect(api.listMessages).toHaveBeenCalledTimes(2);
    await poll();
    expect(await within(thread()).findByText("Done now.")).toBeInTheDocument();
    expect(announced()).toBe("The assistant answered: Done now.");
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
    await poll();
    await poll();
    expect(api.listMessages).toHaveBeenCalledTimes(3);
  });

  it("stops asking after a failure until Try again", async () => {
    const user = fakeTimers();
    api.listMessages
      .mockResolvedValueOnce(written)
      .mockRejectedValueOnce(ApiError.network())
      .mockResolvedValue(ended);
    await renderPanel();
    await within(thread()).findByText(/An answer is being written/);
    await poll();
    await poll();
    await poll();
    expect(api.listMessages).toHaveBeenCalledTimes(2);

    await user.click(screen.getByRole("button", { name: "Try again" }));
    await poll();
    expect(await within(thread()).findByText("Done now.")).toBeInTheDocument();
  });

  it("refuses a second message: the words stay, and the other answer is shown", async () => {
    fakeTimers();
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    api.listMessages.mockResolvedValueOnce(messages([said("u0", "user", "Earlier")]));
    await renderPanel();
    await screen.findByText("Earlier");

    const run = await ask("From this tab", user);
    api.listMessages.mockResolvedValueOnce(written).mockResolvedValue(ended);
    await run.refuse(new ApiError(409, "CONFLICT", "An answer is still being written.", null));
    expect(await screen.findByRole("alert")).toHaveTextContent("still being written");
    expect(box()).toHaveValue("From this tab");
    expect(within(thread()).getByText(/An answer is being written/)).toBeInTheDocument();

    await poll();
    expect(await within(thread()).findByText("Done now.")).toBeInTheDocument();
  });
});

describe("an answer the API removes while this page waits for it", () => {
  it("leaves the thread with its question, and the composer is free", async () => {
    fakeTimers();
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "Titled")]));
    api.listMessages
      .mockResolvedValueOnce(
        messages([
          said("a1", "assistant", "", { status: "running", completed_at: null }),
          said("u1", "user", "Refused elsewhere"),
        ]),
      )
      .mockResolvedValue(messages([]));
    await renderPanel();
    await screen.findByText("Refused elsewhere");

    await poll();
    expect(screen.queryByText("Refused elsewhere")).toBeNull();
    expect(screen.queryByText(/An answer is being written/)).toBeNull();
    expect(sendButton()).toBeEnabled();
    await poll();
    await poll();
    expect(api.listMessages).toHaveBeenCalledTimes(2);
  });
});

describe("where a conversation starts", () => {
  const FROM_A_MODEL = "The answers come from an AI model and can be wrong: check what matters.";

  it("says, before anything is asked, that the answers come from an AI model and can be wrong", async () => {
    await renderPanel();
    expect(await screen.findByText("No messages yet")).toBeInTheDocument();
    expect(within(thread()).getByText(FROM_A_MODEL)).toBeInTheDocument();
  });

  it("says it above the first question, once the start of the conversation is shown", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "Long one")]));
    api.listMessages
      .mockResolvedValueOnce(messages([said("u2", "user", "Newer")], "c-older"))
      .mockResolvedValueOnce(messages([said("u1", "user", "Older")]));
    const user = userEvent.setup();
    await renderPanel();
    await screen.findByText("Newer");
    expect(within(thread()).queryByText(FROM_A_MODEL)).toBeNull();

    await user.click(screen.getByRole("button", { name: "Show earlier messages" }));

    const line = await within(thread()).findByText(FROM_A_MODEL);
    const [first] = within(thread()).getAllByRole("listitem");
    expect(first).toHaveTextContent("Older");
    expect(line.compareDocumentPosition(first!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

describe("earlier messages", () => {
  it("are loaded above the ones shown", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "Long one")]));
    api.listMessages
      .mockResolvedValueOnce(messages([said("u2", "user", "Newer")], "c-older"))
      .mockRejectedValueOnce(ApiError.network())
      .mockResolvedValueOnce(messages([said("u1", "user", "Older")]));
    const user = userEvent.setup();
    await renderPanel();
    await user.click(await screen.findByRole("button", { name: "Show earlier messages" }));
    await user.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Older")).toBeInTheDocument();
    expect(api.listMessages).toHaveBeenLastCalledWith(null, "c1", "c-older", {
      signal: expect.any(AbortSignal),
    });
    const shown = within(thread())
      .getAllByRole("listitem")
      .map((item) => item.textContent);
    expect(shown[0]).toContain("Older");
    expect(shown[1]).toContain("Newer");
    expect(screen.queryByRole("button", { name: "Show earlier messages" })).toBeNull();
  });

  /** Opens a conversation and asks for its earlier messages, which the test gives when it chooses. */
  async function askForEarlier(id: string) {
    api.listConversations.mockResolvedValue(conversations([conversation(id, "Long one")]));
    const older = later<Schemas["MessagePage"]>();
    let signal: AbortSignal | undefined;
    api.listMessages
      .mockResolvedValueOnce(messages([said("u2", "user", "Newer")], "c-older"))
      .mockImplementationOnce((_org, _id, _cursor, options: { signal: AbortSignal }) => {
        signal = options.signal;
        return older.promise;
      });
    const user = userEvent.setup();
    const view = await renderPanel();
    await user.click(await screen.findByRole("button", { name: "Show earlier messages" }));
    return { older, signal: () => signal!, user, view };
  }

  it("are given up when the page is left", async () => {
    const { signal, view } = await askForEarlier("c1");
    expect(signal().aborted).toBe(false);
    view.unmount();
    expect(signal().aborted).toBe(true);
  });

  it("are given up when the conversation turns out to be deleted, and never come back", async () => {
    const { older, signal, user } = await askForEarlier("gone");
    const deleted = new ApiError(404, "NOT_FOUND", "Not found.", null);
    api.listMessages.mockRejectedValue(deleted);
    const run = await ask("Still here?", user);
    await run.refuse(deleted);
    await screen.findByText(/This conversation was deleted/);

    expect(signal().aborted).toBe(true);
    await act(async () => older.resolve(messages([said("u1", "user", "Older")])));
    expect(screen.queryByText("Older")).toBeNull();
    expect(screen.queryByText("Newer")).toBeNull();
  });
});

describe("a part of an answer this build does not know", () => {
  it("is skipped, and the rest of the message shows", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "Newer API")]));
    const parts = [
      { type: "text", text: "Before." },
      { type: "chart", rows: [] },
      { type: "text", text: "After." },
    ];
    api.listMessages.mockResolvedValue(
      messages([said("a1", "assistant", "", { parts: parts as unknown as Schemas["Message"]["parts"] })]),
    );
    await renderPanel();
    expect(await within(thread()).findByText("Before.")).toBeInTheDocument();
    expect(within(thread()).getByText("After.")).toBeInTheDocument();
    expect(within(thread()).queryByText("Addresses it returned")).toBeNull();
    expect(thread().querySelector("details")).toBeNull();
  });
});

describe("the documents an answer came from", () => {
  const LABEL = "Find documents";
  const call = { call_id: "t1", name: "find_documents", label: LABEL, arguments: "{}" };
  const toolStarted: AssistantEvent = { type: "tool_started", ...call };
  const finished = (documents: string[]): AssistantEvent => ({
    type: "tool_finished",
    call_id: "t1",
    ok: true,
    sources: [],
    documents,
  });
  const part = (documents: string[], id = "t1"): Schemas["ToolPart"] => ({
    type: "tool",
    ...call,
    call_id: id,
    ok: true,
    sources: [],
    documents,
  });
  const stored = (parts: unknown[]) => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "Leave")]));
    const answer = said("a1", "assistant", "", { parts: parts as Schemas["Message"]["parts"] });
    api.listMessages.mockResolvedValue(messages([answer]));
  };
  /** The line under a tool that names documents, by all its words, those a `bdi` holds included. */
  const named = () =>
    within(thread()).queryByText(
      (_, node) => node?.tagName === "P" && node.textContent.startsWith("Documents: "),
    );
  const toolLine = () => within(thread()).getByText(LABEL).closest("details")!;
  const titlesIn = (element: Element) => Array.from(element.querySelectorAll("bdi"), (b) => b.textContent);
  const listed = () =>
    within(toolLine())
      .queryAllByRole("listitem", { hidden: true })
      .map((item) => item.textContent);

  it("are named under the tool's line while the answer is written, without opening it", async () => {
    await renderPanel();
    const run = await ask("How much leave?");
    await run.emit(started(run), toolStarted);
    expect(named()).toBeNull();
    await run.emit(finished(["holiday-policy.txt", "handbook.pdf"]));

    expect(named()).toHaveTextContent("Documents: holiday-policy.txt, handbook.pdf");
    expect(named()).toBeVisible();
    expect(toolLine()).not.toHaveAttribute("open");
    expect(toolLine()).not.toContainElement(named());
    expect(titlesIn(named()!)).toEqual(["holiday-policy.txt", "handbook.pdf"]);
  });

  it("are three at most under the line, which counts the rest, and all of them in the opened part", async () => {
    const titles = Array.from({ length: 7 }, (_, n) => `File ${n + 1}.txt`);
    const user = userEvent.setup();
    await renderPanel();
    const run = await ask("How much leave?", user);
    await run.emit(started(run), toolStarted, finished(titles));

    expect(named()!.textContent).toBe("Documents: File 1.txt, File 2.txt, File 3.txt, and 4 more");
    await user.click(within(thread()).getByText(LABEL));
    expect(within(toolLine()).getByText("Documents")).toBeVisible();
    expect(listed()).toEqual(titles);
  });

  it("are there when the conversation is opened later", async () => {
    stored([part(["holiday-policy.txt"]), { type: "text", text: "Twenty eight days." }]);
    await renderPanel();

    expect(await within(thread()).findByText("Twenty eight days.")).toBeInTheDocument();
    expect(named()!.textContent).toBe("Documents: holiday-policy.txt");
    expect(listed()).toEqual(["holiday-policy.txt"]);
    expect(toolLine()).not.toHaveAttribute("open");
  });

  it("are not spoken of for a result that had none, or by an API one deployment older", async () => {
    const older: Record<string, unknown> = { ...part([], "t2") };
    delete older.documents;
    stored([part([]), older, { type: "text", text: "Nothing." }]);
    await renderPanel();

    expect(await within(thread()).findByText("Nothing.")).toBeInTheDocument();
    expect(thread().querySelectorAll("details")).toHaveLength(2);
    expect(named()).toBeNull();
    expect(within(thread()).queryByText("Documents")).toBeNull();
  });

  it("are not spoken of when an older API ends a tool while the answer is written", async () => {
    await renderPanel();
    const run = await ask("How much leave?");
    const older = { type: "tool_finished", call_id: "t1", ok: true, sources: [] };
    await run.emit(started(run), toolStarted, older as unknown as AssistantEvent);

    expect(toolLine()).toHaveTextContent("done");
    expect(named()).toBeNull();
    expect(within(thread()).queryByText("Documents")).toBeNull();
  });

  it("are text in their own direction: never a link, never Markdown", async () => {
    const titles = ["[click](https://evil.example/x)", "**bold** https://evil.example/y", "דוח שנתי.pdf"];
    stored([part(titles)]);
    await renderPanel();
    await within(thread()).findByText(LABEL);

    const answer = within(thread()).getByText(LABEL).closest("li")!;
    expect(within(answer).queryAllByRole("link", { hidden: true })).toHaveLength(0);
    expect(answer.querySelector("strong")).toBeNull();
    expect(titlesIn(named()!)).toEqual(titles);
    expect(listed()).toEqual(titles);
    for (const shown of within(thread()).getAllByText("דוח שנתי.pdf")) expect(shown.tagName).toBe("BDI");
    // The list takes its direction from its items, as every list on the page does.
    expect(within(toolLine()).getByRole("list", { hidden: true })).toHaveAttribute("dir", "auto");
  });

  it("give the opened list the direction of its first title with letters", async () => {
    const titles = ["2026-12", "דוח שנתי.pdf", "handbook.pdf"];
    stored([part(titles)]);
    await renderPanel();
    await within(thread()).findByText(LABEL);

    const items = within(toolLine()).getAllByRole("listitem", { hidden: true });
    // A browser does not count the text of an item that has a direction of its own, and a `bdi` has one.
    expect(items[1]!.querySelector("bdi, [dir]")).toBeNull();
    expect(titlesIn(items[2]!)).toEqual(["handbook.pdf"]);
    expect(listed()).toEqual(titles);
  });

  it("wrap, so that a long title never makes the page scroll sideways", () => {
    const css = readFileSync(path.join(import.meta.dirname, "assistant.module.css"), "utf8");
    expect(/\.documents\s*\{([^}]*)\}/.exec(css)![1]).toMatch(/overflow-wrap:\s*anywhere;/);
  });
});

/** A promise a test settles when it chooses. */
function later<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((keep, refuse) => {
    resolve = keep;
    reject = refuse;
  });
  return { promise, resolve, reject };
}

const items = () => within(thread()).queryAllByRole("listitem");
const sendButton = () => screen.getByRole("button", { name: "Send" });
const tryAgain = () => screen.getByRole("button", { name: "Try again" });
const refusal = () => new ApiError(429, "RATE_LIMITED", "Too many messages. Wait a moment.", null);

describe("a message the API may or may not have", () => {
  const open = () => api.listConversations.mockResolvedValue(conversations([conversation("c1", "Titled")]));

  it("leaves the composer free when the conversation cannot be made after a Stop", async () => {
    const made = later<Schemas["Conversation"]>();
    api.createConversation.mockReturnValueOnce(made.promise);
    const user = userEvent.setup();
    await renderPanel();
    await user.type(box(), "Hello{Enter}");
    await user.click(screen.getByRole("button", { name: "Stop" }));
    await act(async () => made.reject(ApiError.timeout()));

    expect(items()).toHaveLength(0);
    expect(box()).toHaveValue("Hello");
    expect(sendButton()).toBeEnabled();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(announced()).toBe("Stopped.");
  });

  it("keeps the words and stops asking when a Stop comes while a refused message is looked up", async () => {
    const user = fakeTimers();
    open();
    await renderPanel();
    const run = await ask("Too many", user);
    const look = later<Schemas["MessagePage"]>();
    api.listMessages.mockReturnValueOnce(look.promise);
    await run.refuse(refusal());
    await user.click(screen.getByRole("button", { name: "Stop" }));
    await act(async () => look.resolve(messages([])));

    expect(items()).toHaveLength(0);
    expect(box()).toHaveValue("Too many");
    expect(sendButton()).toBeEnabled();
    const reads = api.listMessages.mock.calls.length;
    await poll();
    await poll();
    await poll();
    expect(api.listMessages).toHaveBeenCalledTimes(reads);
  });

  it("is sent anew once a read has shown that the API kept it", async () => {
    const user = fakeTimers();
    open();
    await renderPanel();
    const run = await ask("continue", user);
    api.listMessages.mockResolvedValue(
      messages([
        said("a1", "assistant", "", { status: "cancelled" }),
        said(run.message.id, "user", "continue"),
      ]),
    );
    await user.click(screen.getByRole("button", { name: "Stop" }));
    await poll();
    await poll();

    const again = await ask("continue", user);
    expect(again.message.id).not.toBe(run.message.id);
    // The first stays where it was, with its answer; the second is below it.
    expect(items().map((item) => item.textContent)).toEqual([
      expect.stringContaining("continue"),
      expect.stringContaining("Stopped."),
      expect.stringContaining("continue"),
      expect.stringContaining("Working…"),
    ]);
  });

  it("gives the words back when the API says it has them already, and moves nothing", async () => {
    const user = fakeTimers();
    open();
    await renderPanel();
    const run = await ask("continue", user);
    api.listMessages.mockResolvedValue(
      messages([
        said("a1", "assistant", "", { status: "cancelled" }),
        said(run.message.id, "user", "continue"),
      ]),
    );
    await user.click(screen.getByRole("button", { name: "Stop" }));

    // Before any read: nothing says yet that the API kept the first one, so the same ID goes.
    const again = await ask("continue", user);
    expect(again.message.id).toBe(run.message.id);
    await again.refuse(new ApiError(409, "CONFLICT", "This message was already sent.", null));

    expect(box()).toHaveValue("continue");
    expect(screen.getByRole("alert")).toHaveTextContent("already sent");
    expect(items().map((item) => item.textContent)).toEqual([
      expect.stringContaining("continue"),
      expect.stringContaining("Stopped."),
    ]);
    await user.click(box());
    await user.keyboard("{Enter}");
    await waitFor(() => expect(runs).toHaveLength(3));
    const third = runs[2]!;
    expect(third.message.id).not.toBe(run.message.id);
    expect(third.message.text).toBe("continue");
  });

  it("keeps the words of a message asked again that the API never got", async () => {
    open();
    const user = userEvent.setup();
    await renderPanel();
    const run = await ask("A long careful question", user);
    await run.cut();
    await user.click(tryAgain());
    await waitFor(() => expect(runs).toHaveLength(2));
    expect(runs[1]!.message.id).toBe(run.message.id);
    await runs[1]!.refuse(ApiError.network());

    await waitFor(() => expect(box()).toHaveValue("A long careful question"));
    expect(items()).toHaveLength(0);
  });

  it("keeps the words of a message stopped before the API got it, when it is asked again and refused", async () => {
    open();
    const user = userEvent.setup();
    await renderPanel();
    const run = await ask("Another long question", user);
    await user.click(screen.getByRole("button", { name: "Stop" }));
    expect(run.signal.aborted).toBe(true);
    await user.click(tryAgain());
    await waitFor(() => expect(runs).toHaveLength(2));
    await runs[1]!.refuse(new ApiError(503, "DEPENDENCY_UNAVAILABLE", "Down.", null));

    await waitFor(() => expect(box()).toHaveValue("Another long question"));
    expect(items()).toHaveLength(0);
  });

  it("keeps both when something was typed while a refused message was on its way", async () => {
    open();
    const user = userEvent.setup();
    await renderPanel();
    const run = await ask("First", user);
    await user.type(box(), "Second");
    await run.refuse(refusal());

    await waitFor(() => expect(box()).toHaveValue("First\n\nSecond"));
  });

  it("gives the words back when the conversation of a message asked again has been deleted", async () => {
    open();
    api.listMessages.mockResolvedValueOnce(
      messages([said("a1", "assistant", "", { status: "failed" }), said("u1", "user", "Again please")]),
    );
    const user = userEvent.setup();
    await renderPanel();
    await screen.findByText("Again please");
    api.listMessages.mockRejectedValue(new ApiError(404, "NOT_FOUND", "Not found.", null));
    await user.click(tryAgain());
    await waitFor(() => expect(runs).toHaveLength(1));
    await runs[0]!.refuse(new ApiError(404, "NOT_FOUND", "Not found.", null));

    expect(await screen.findByText(/This conversation was deleted/)).toBeInTheDocument();
    expect(box()).toHaveValue("Again please");
  });

  it("is not sent once the conversation has been left while the API was asked about it", async () => {
    const user = fakeTimers();
    api.listConversations.mockResolvedValue(
      conversations([conversation("c1", "One"), conversation("c2", "Two")]),
    );
    await renderPanel();
    await ask("Only once", user);
    await user.click(screen.getByRole("button", { name: "Stop" }));
    const look = later<Schemas["MessagePage"]>();
    api.listMessages.mockReturnValueOnce(look.promise);
    await user.click(tryAgain());
    await user.click(screen.getByRole("button", { name: "Two" }));
    await act(async () => look.resolve(messages([])));

    expect(runs).toHaveLength(1);
  });
});

describe("a message sent again from a conversation deleted elsewhere", () => {
  it("gives its words back once, before what was typed since", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "Titled")]));
    const user = userEvent.setup();
    await renderPanel();
    await ask("Aaa", user);
    await user.click(screen.getByRole("button", { name: "Stop" }));
    const again = await ask("Aaa", user);
    await user.type(box(), "typed since");
    const gone = new ApiError(404, "NOT_FOUND", "No such conversation.", null);
    api.listMessages.mockRejectedValue(gone);
    await again.refuse(gone);

    await screen.findByText(/This conversation was deleted/);
    expect(box()).toHaveValue("Aaa\n\ntyped since");
  });
});

describe("the name of a conversation", () => {
  it("is read again after its first message, when it had none", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "")]));
    const user = userEvent.setup();
    await renderPanel();
    const run = await ask("Name me", user);
    await run.emit(started(run));
    expect(api.getConversation).toHaveBeenCalledWith(null, "c1", expect.anything());
    expect(await screen.findByRole("button", { name: "Hello there" })).toBeInTheDocument();
  });

  it("is not read again when it has one", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "Titled")]));
    const user = userEvent.setup();
    await renderPanel();
    const run = await ask("More", user);
    await run.emit(started(run));
    expect(api.getConversation).not.toHaveBeenCalled();
  });

  it("is not that of the button that makes a new one", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "")]));
    await renderPanel();
    expect(screen.getByRole("button", { name: "Untitled conversation" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New conversation" })).toBeInTheDocument();
  });
});

describe("where the keyboard is after a control has gone", () => {
  const failed = () =>
    messages([said("a1", "assistant", "", { status: "failed" }), said("u1", "user", "Q")], "older");

  beforeEach(() => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "One")]));
  });

  it("goes to the first message that came after Show earlier messages", async () => {
    api.listMessages
      .mockResolvedValueOnce(messages([said("u2", "user", "Newer")], "older"))
      .mockResolvedValueOnce(messages([said("u1", "user", "Older")], "older still"));
    const user = userEvent.setup();
    await renderPanel();
    const earlier = await screen.findByRole("button", { name: "Show earlier messages" });
    earlier.focus();
    await user.keyboard("{Enter}");
    await screen.findByText("Older");

    expect(items()[0]).toHaveTextContent("Older");
    expect(items()[0]).toHaveFocus();
  });

  it("goes back to Show earlier messages when they cannot be read", async () => {
    const page = later<Schemas["MessagePage"]>();
    api.listMessages.mockResolvedValueOnce(failed()).mockReturnValueOnce(page.promise);
    const user = userEvent.setup();
    await renderPanel();
    const earlier = await screen.findByRole("button", { name: "Show earlier messages" });
    earlier.focus();
    await user.keyboard("{Enter}");
    // A browser takes the focus off a button that is disabled; jsdom does not, so this does.
    act(() => {
      const elsewhere = document.body.appendChild(document.createElement("button"));
      elsewhere.focus();
      elsewhere.remove();
    });
    expect(document.body).toHaveFocus();
    await act(async () => page.reject(ApiError.network()));

    expect(earlier).toHaveFocus();
  });

  it("goes to the message box after Try again of the earlier messages", async () => {
    api.listMessages
      .mockResolvedValueOnce(failed())
      .mockRejectedValueOnce(ApiError.network())
      .mockResolvedValueOnce(messages([said("u0", "user", "Old")]));
    const user = userEvent.setup();
    await renderPanel();
    await user.click(await screen.findByRole("button", { name: "Show earlier messages" }));
    const alert = await screen.findByRole("alert");
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    await screen.findByText("Old");

    expect(box()).toHaveFocus();
  });

  it("goes to the message box after Try again under an answer", async () => {
    api.listMessages.mockResolvedValueOnce(failed());
    const user = userEvent.setup();
    await renderPanel();
    await screen.findByText("Q");
    tryAgain().focus();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(runs).toHaveLength(1));

    expect(box()).toHaveFocus();
  });

  it("goes to the message box after Try again of an answer written elsewhere", async () => {
    const user = fakeTimers();
    api.listMessages
      .mockResolvedValueOnce(
        messages([said("a1", "assistant", "", { status: "running" }), said("u1", "user", "Q")]),
      )
      .mockRejectedValueOnce(ApiError.network())
      .mockResolvedValue(messages([said("a1", "assistant", "Done."), said("u1", "user", "Q")]));
    await renderPanel();
    await within(thread()).findByText(/An answer is being written/);
    await poll();
    await user.click(tryAgain());

    expect(box()).toHaveFocus();
  });

  it("goes to the message box once a conversation that did not load has loaded", async () => {
    api.listMessages
      .mockRejectedValueOnce(ApiError.network())
      .mockResolvedValueOnce(messages([said("u1", "user", "Q")]));
    const user = userEvent.setup();
    render(<AssistantPanel />);
    await user.click(await screen.findByRole("button", { name: "Try again" }));
    await screen.findByText("Q");

    expect(box()).toHaveFocus();
  });

  it("goes to the new Try again when the conversation does not load again", async () => {
    api.listMessages.mockRejectedValue(ApiError.network());
    const user = userEvent.setup();
    render(<AssistantPanel />);
    await user.click(await screen.findByRole("button", { name: "Try again" }));

    await waitFor(() => expect(api.listMessages).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(tryAgain()).toHaveFocus());
  });
});

describe("where the keyboard is when the box is off, for want of a model", () => {
  const newest = () => messages([said("u2", "user", "Newer")], "older");
  const open = () =>
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "One")], { available: false }));
  const retryEarlier = async (user: ReturnType<typeof userEvent.setup>) => {
    await renderPanel();
    await user.click(await screen.findByRole("button", { name: "Show earlier messages" }));
    const alert = await screen.findByRole("alert");
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
  };

  it("goes to the first message that came when Try again reads the earlier ones", async () => {
    open();
    api.listMessages
      .mockResolvedValueOnce(newest())
      .mockRejectedValueOnce(ApiError.network())
      .mockResolvedValueOnce(messages([said("u1", "user", "Older")]));
    await retryEarlier(userEvent.setup());
    await screen.findByText("Older");

    expect(items()[0]).toHaveFocus();
  });

  it.each([
    ["the mouse", true],
    ["the keyboard", false],
  ])(
    "scrolls to it after Try again only for a press by the keyboard, here by %s",
    async (way, preventScroll) => {
      open();
      api.listMessages
        .mockResolvedValueOnce(newest())
        .mockRejectedValueOnce(ApiError.network())
        .mockResolvedValueOnce(messages([said("u1", "user", "Older")]));
      const user = userEvent.setup();
      await renderPanel();
      await user.click(await screen.findByRole("button", { name: "Show earlier messages" }));
      const again = within(await screen.findByRole("alert")).getByRole("button", { name: "Try again" });
      const focus = vi.spyOn(HTMLElement.prototype, "focus");
      if (way === "the mouse") await user.click(again);
      else {
        again.focus();
        await user.keyboard("{Enter}");
      }
      await screen.findByText("Older");

      expect(items()[0]).toHaveFocus();
      expect(focus).toHaveBeenLastCalledWith({ preventScroll });
      focus.mockRestore();
    },
  );

  it("goes to Show earlier messages when Try again cannot read them either", async () => {
    open();
    api.listMessages.mockResolvedValueOnce(newest()).mockRejectedValue(ApiError.network());
    await retryEarlier(userEvent.setup());
    await waitFor(() => expect(api.listMessages).toHaveBeenCalledTimes(3));
    await screen.findByRole("alert");

    expect(screen.getByRole("button", { name: "Show earlier messages" })).toHaveFocus();
  });

  it("goes to the conversation after Try again of an answer written elsewhere", async () => {
    const user = fakeTimers();
    open();
    api.listMessages
      .mockResolvedValueOnce(
        messages([said("a1", "assistant", "", { status: "running" }), said("u1", "user", "Q")]),
      )
      .mockRejectedValueOnce(ApiError.network())
      .mockResolvedValue(messages([said("a1", "assistant", "Done."), said("u1", "user", "Q")]));
    await renderPanel();
    await within(thread()).findByText(/An answer is being written/);
    await poll();
    await user.click(tryAgain());

    expect(thread()).toHaveFocus();
  });
});

describe("Show earlier messages and the reader's view", () => {
  it("gives the first message that came the focus without scrolling to it", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "One")]));
    api.listMessages
      .mockResolvedValueOnce(messages([said("u2", "user", "Newer")], "older"))
      .mockResolvedValueOnce(messages([said("u1", "user", "Older")]));
    const user = userEvent.setup();
    await renderPanel();
    const earlier = await screen.findByRole("button", { name: "Show earlier messages" });
    // A browser's click focuses the button, as jsdom's does.
    const focus = vi.spyOn(HTMLElement.prototype, "focus");
    await user.click(earlier);
    await screen.findByText("Older");

    expect(items()[0]).toHaveFocus();
    expect(focus).toHaveBeenLastCalledWith({ preventScroll: true });
    focus.mockRestore();
  });

  it("brings that message into view for a press by keyboard, which would not see it otherwise", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "One")]));
    api.listMessages
      .mockResolvedValueOnce(messages([said("u2", "user", "Newer")], "older"))
      .mockResolvedValueOnce(messages([said("u1", "user", "Older")]));
    const user = userEvent.setup();
    await renderPanel();
    (await screen.findByRole("button", { name: "Show earlier messages" })).focus();
    const focus = vi.spyOn(HTMLElement.prototype, "focus");
    await user.keyboard("{Enter}");
    await screen.findByText("Older");

    expect(items()[0]).toHaveFocus();
    expect(focus).toHaveBeenLastCalledWith({ preventScroll: false });
    focus.mockRestore();
  });
});

describe("what a screen reader is told", () => {
  it("says that an answer is coming, once, and then the answer", async () => {
    await renderPanel();
    const run = await ask("Hello");
    expect(announced()).toBe("The assistant is answering.");
    await run.emit(started(run), textEvent("Hi"));
    await within(thread()).findByText("Hi");
    expect(announced()).toBe("The assistant is answering.");
    await run.emit(completed("a1", "Hi there"));
    expect(announced()).toBe("The assistant answered: Hi there");
  });

  it("says that an answer written elsewhere is being written, and then the answer", async () => {
    fakeTimers();
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "One")]));
    const running = messages([
      said("a1", "assistant", "", { status: "running", completed_at: null }),
      said("u1", "user", "Q"),
    ]);
    api.listMessages
      .mockResolvedValueOnce(running)
      .mockResolvedValueOnce(running)
      .mockResolvedValue(messages([said("a1", "assistant", "Done."), said("u1", "user", "Q")]));
    await renderPanel();
    await screen.findByText("Q");
    const writing = "An answer is being written. It is shown when it is complete.";
    expect(announced()).toBe(writing);
    await poll();
    expect(announced()).toBe(writing);
    await poll();
    expect(announced()).toBe("The assistant answered: Done.");
  });

  it("does not go on saying so about a message that was refused", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "One")]));
    await renderPanel();
    const run = await ask("Hello");
    await run.refuse(refusal());
    await screen.findByRole("alert");
    expect(announced()).toBe("");
  });

  it("says that a conversation was deleted in a region that was there before", async () => {
    api.listConversations.mockResolvedValue(conversations([conversation("gone", "Old one")]));
    api.listMessages.mockResolvedValueOnce(messages([said("u0", "user", "Before")]));
    await renderPanel();
    await screen.findByText("Before");
    const before = screen.getAllByRole("status");
    const run = await ask("Still here?");
    api.listMessages.mockRejectedValue(new ApiError(404, "NOT_FOUND", "Not found.", null));
    await run.refuse(new ApiError(404, "NOT_FOUND", "Not found.", null));

    const note = (await screen.findByText(/This conversation was deleted/)).closest('[role="status"]');
    expect(before).toContain(note);
  });
});

describe("the day's tokens, which the page shows", () => {
  const Usage = ({ refresh }: { refresh: number }) => <p>Answers ended: {refresh}</p>;
  const ended = () => screen.getByText(/^Answers ended:/).textContent;
  const renderWithUsage = async () => {
    render(<AssistantPanel Usage={Usage} />);
    await screen.findByRole("region", { name: "Conversation" });
  };

  it("are read again once an answer has ended, not while it is written", async () => {
    await renderWithUsage();
    const run = await ask("Hello");
    await run.emit(started(run), textEvent("Hi"));
    await within(thread()).findByText("Hi");
    expect(ended()).toBe("Answers ended: 0");

    await run.emit(completed("a1", "Hi"));
    expect(ended()).toBe("Answers ended: 1");
  });

  it("are read again when an answer is stopped", async () => {
    const user = userEvent.setup();
    await renderWithUsage();
    const run = await ask("Count", user);
    await run.emit(started(run), textEvent("One,"));
    await user.click(screen.getByRole("button", { name: "Stop" }));
    await waitFor(() => expect(ended()).toBe("Answers ended: 1"));
  });

  // The browser gives up at once; the server counts the call as the run ends, a moment later.
  it("are read once more when the conversation is asked again after a stop", async () => {
    const user = fakeTimers();
    await renderWithUsage();
    const run = await ask("Count", user);
    api.listMessages.mockResolvedValue(
      messages([said("a1", "assistant", "", { status: "cancelled" }), said(run.message.id, "user", "Count")]),
    );
    await user.click(screen.getByRole("button", { name: "Stop" }));
    expect(ended()).toBe("Answers ended: 1");

    await poll();
    expect(ended()).toBe("Answers ended: 2");
    await poll();
    expect(ended()).toBe("Answers ended: 2"); // once is enough
  });

  it("are read again when an answer that was written elsewhere has ended", async () => {
    fakeTimers();
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "Still going?")]));
    api.listMessages
      .mockResolvedValueOnce(
        messages([
          said("a1", "assistant", "Working", { status: "running", completed_at: null }),
          said("u1", "user", "Still going?"),
        ]),
      )
      .mockResolvedValue(
        messages([said("a1", "assistant", "Done now."), said("u1", "user", "Still going?")]),
      );
    await renderWithUsage();
    expect(ended()).toBe("Answers ended: 0");

    await poll();
    expect(await within(thread()).findByText("Done now.")).toBeInTheDocument();
    expect(ended()).toBe("Answers ended: 1");
  });

  it("stand after the conversation, so that nothing moves when they arrive", async () => {
    await renderWithUsage();
    const shown = screen.getByText(/^Answers ended:/);
    expect(thread().compareDocumentPosition(shown)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(box().compareDocumentPosition(shown)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });
});

describe("a code block", () => {
  it("wraps, so that it never scrolls sideways and needs no tab stop", () => {
    const css = readFileSync(path.join(import.meta.dirname, "assistant.module.css"), "utf8");
    const rule = /\.code\s*\{([^}]*)\}/.exec(css)![1];
    expect(rule).toMatch(/white-space:\s*pre-wrap;/);
    expect(rule).toMatch(/overflow-wrap:\s*anywhere;/);
  });
});

// Below 44rem the two columns are one, and the chat stands under the list (assistant.module.css).
describe("choosing a conversation", () => {
  const scrolled = vi.fn();
  const screenIsNarrow = (narrow: boolean) =>
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: narrow && query === "(max-width: 44rem)",
    }));
  const chosen = (name: string) => screen.getByRole("button", { name });
  /** What was brought into view, as far as it holds the conversation. */
  const inView = () => scrolled.mock.contexts.at(-1) as HTMLElement;

  beforeEach(() => {
    scrolled.mockReset();
    Element.prototype.scrollIntoView = scrolled;
    api.listConversations.mockResolvedValue(
      conversations([conversation("c1", "One"), conversation("c2", "Two")]),
    );
  });
  afterEach(() => {
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    vi.unstubAllGlobals();
  });

  it("brings the chat into view on a narrow screen, again once its messages are there", async () => {
    screenIsNarrow(true);
    await renderPanel();
    // The conversation that is open at first was chosen by nobody: the page stays where it is.
    expect(scrolled).not.toHaveBeenCalled();

    let arrive: (page: Schemas["MessagePage"]) => void = () => {};
    api.listMessages.mockImplementationOnce(() => new Promise((resolve) => (arrive = resolve)));
    await userEvent.click(chosen("Two"));
    expect(scrolled).toHaveBeenLastCalledWith({ block: "start" });
    const before = scrolled.mock.calls.length;
    await act(async () => arrive(messages([said("u2", "user", "Second")])));
    expect(scrolled.mock.calls.length).toBeGreaterThan(before);
    expect(inView()).toContainElement(thread());
    // A tap leaves the focus: moving it to the box would raise the on-screen keyboard.
    expect(chosen("Two")).toHaveFocus();
  });

  it("does not pull back somebody who scrolled on while the messages were on their way", async () => {
    screenIsNarrow(true);
    let at = 0;
    vi.spyOn(window, "scrollY", "get").mockImplementation(() => at);
    await renderPanel();
    let arrive: (page: Schemas["MessagePage"]) => void = () => {};
    api.listMessages.mockImplementationOnce(() => new Promise((resolve) => (arrive = resolve)));
    await userEvent.click(chosen("Two"));
    const before = scrolled.mock.calls.length;
    at = 600;
    await act(async () => arrive(messages([said("u2", "user", "Second")])));
    expect(scrolled.mock.calls.length).toBe(before);
  });

  // The list scrolls on its own: what brings more of it is where the rows are, not out of sight below them.
  it("has Load more as the last line of the list that scrolls", async () => {
    api.listConversations.mockResolvedValue(
      conversations([conversation("c1", "One")], { next_cursor: "c2" }),
    );
    await renderPanel();
    const scrolls = screen.getByRole("button", { name: "Load more" }).parentElement!;
    expect(scrolls).toContainElement(chosen("One"));
    expect(scrolls).not.toContainElement(screen.getByRole("heading", { name: "Conversations" }));
  });

  it("goes to the message box, once the conversation is there, when chosen with the keyboard", async () => {
    screenIsNarrow(false);
    await renderPanel();
    let arrive: (page: Schemas["MessagePage"]) => void = () => {};
    api.listMessages.mockImplementationOnce(() => new Promise((resolve) => (arrive = resolve)));
    chosen("Two").focus();
    await userEvent.keyboard("{Enter}");
    expect(chosen("Two")).toHaveFocus();
    await act(async () => arrive(messages([])));
    expect(box()).toHaveFocus();

    chosen("New conversation").focus();
    await userEvent.keyboard("{Enter}");
    expect(box()).toHaveFocus();
  });

  it("changes nothing for a mouse on a wide screen", async () => {
    screenIsNarrow(false);
    await renderPanel();
    await userEvent.click(chosen("Two"));
    await screen.findByRole("region", { name: "Conversation" });
    expect(chosen("Two")).toHaveFocus();
    await userEvent.click(chosen("New conversation"));
    expect(chosen("New conversation")).toHaveFocus();
    expect(scrolled).not.toHaveBeenCalled();
  });

  it.each(["One", "New conversation"])(
    "brings the chat into view although what is chosen is already open: %s",
    async (name) => {
      screenIsNarrow(true);
      await renderPanel();
      await userEvent.click(chosen(name));
      const once = scrolled.mock.calls.length;
      await userEvent.click(chosen(name));
      expect(scrolled.mock.calls.length).toBeGreaterThan(once);
    },
  );

  it("moves nothing when the open conversation is deleted", async () => {
    screenIsNarrow(true);
    await renderPanel();
    await userEvent.click(chosen("Two"));
    await screen.findByRole("region", { name: "Conversation" });
    scrolled.mockClear();
    await userEvent.click(screen.getByRole("button", { name: "Delete Two" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Two" })).toBeNull());
    await screen.findByRole("region", { name: "Conversation" });
    expect(scrolled).not.toHaveBeenCalled();
    expect(box()).not.toHaveFocus();
  });

  it("gives the list a height of its own where the chat stands under it", () => {
    const css = readFileSync(path.join(import.meta.dirname, "assistant.module.css"), "utf8");
    const narrow = /@media \(max-width: 44rem\) \{([\s\S]*?\n)\}/.exec(css)![1];
    expect(narrow).toMatch(/\.conversations\s*\{[^}]*max-height:\s*40vh;/);
    expect(css).toMatch(/\n\.conversations\s*\{[^}]*max-height:\s*60vh;[^}]*overflow-y:\s*auto;/);
  });
});

describe("words written right to left (Hebrew, Arabic)", () => {
  it("have their own direction: titles, messages, answers, links and the box", async () => {
    const answer =
      "תשובה\n\n- אחת `npm`\n- שתיים\n\n1. [כאן](https://example.com/a)\n2. שם\n\n- 2026\n- שלישי\n- רביעי";
    api.listConversations.mockResolvedValue(conversations([conversation("c1", "שלום")]));
    api.listMessages.mockResolvedValue(
      messages([said("a1", "assistant", answer), said("u1", "user", "שאלה")]),
    );
    await renderPanel();

    expect(await within(thread()).findByText("שאלה")).toHaveAttribute("dir", "auto");
    expect(within(thread()).getByText("תשובה")).toHaveAttribute("dir", "auto");
    expect(screen.getByRole("button", { name: "שלום" })).toHaveAttribute("dir", "auto");
    expect(box()).toHaveAttribute("dir", "auto");

    // A list takes its direction from its first item, which therefore has none of its own: a browser does not
    // count the text of a descendant that has one.
    const [first, second] = within(within(thread()).getByText("שתיים").closest("ul")!).getAllByRole(
      "listitem",
    );
    expect(first!.parentElement).toHaveAttribute("dir", "auto");
    expect(first).not.toHaveAttribute("dir");
    expect(second).toHaveAttribute("dir", "auto");
    expect(within(thread()).getByText("שם").closest("ol")).toHaveAttribute("dir", "auto");
    // An item without words has no direction to take: it goes with its list, and does not set it.
    expect(within(thread()).getByText("2026").closest("li")).not.toHaveAttribute("dir");
    expect(within(thread()).getByText("שלישי").closest("li")).not.toHaveAttribute("dir");
    expect(within(thread()).getByText("רביעי").closest("li")).toHaveAttribute("dir", "auto");
    // Code and addresses read left to right inside any sentence.
    expect(within(thread()).getByText("npm")).toHaveAttribute("dir", "ltr");
    expect(within(thread()).getByText("(https://example.com/a)")).toHaveAttribute("dir", "ltr");
  });
});
