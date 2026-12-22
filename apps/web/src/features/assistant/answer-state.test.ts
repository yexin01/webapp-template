/**
 * The messages on the page while their fate is being learnt: what a send, a read and a refusal do to them.
 */
import type { AssistantEvent } from "@/lib/api/assistant-stream";
import type { Schemas } from "@/lib/api/client";

import {
  applyEvent,
  asked,
  discarded,
  fromStored,
  merge,
  named,
  pendingId,
  sentNow,
  type Message,
} from "./answer-state";

const NOW = "2026-12-22T10:00:00Z";

const listed = (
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
const stored = (id: string, role: "user" | "assistant", text: string) => fromStored(listed(id, role, text));
const ids = (messages: Message[]) => messages.map((message) => message.id);

describe("a message being sent", () => {
  it("is unconfirmed until the API says it has it", () => {
    const [question] = sentNow("m1", "Hello");
    expect(question.unconfirmed).toBe(true);

    const after = named(asked([], "m1", "Hello"), "m1", "a1");
    expect(after.map((message) => message.unconfirmed)).toEqual([undefined, undefined]);
    expect(ids(after)).toEqual(["m1", "a1"]);
  });

  it("is settled by a read that shows it", () => {
    const after = merge(asked([], "m1", "Hello"), [listed("m1", "user", "Hello")]);
    expect(after).toHaveLength(1);
    expect(after[0]!.unconfirmed).toBeUndefined();
  });

  it("takes the place of an earlier try of it that the API is not known to have", () => {
    const before = [stored("u0", "user", "Before"), ...sentNow("m1", "Hello")];
    expect(ids(asked(before, "m1", "Hello"))).toEqual(["u0", "m1", pendingId("m1")]);
  });

  it("never moves a stored message", () => {
    const before = [stored("m1", "user", "Hello"), stored("a1", "assistant", "Hi")];
    const after = asked(before, "m1", "Hello");
    expect(ids(after)).toEqual(["m1", "a1", pendingId("m1")]);
    expect(after[0]).toBe(before[0]);
  });
});

describe("a message the API did not keep", () => {
  it("leaves the page with the answer it awaited", () => {
    const before = [stored("u0", "user", "Before"), ...sentNow("m1", "Hello")];
    expect(ids(discarded(before, "m1"))).toEqual(["u0"]);
  });

  it("does not take a stored message with it", () => {
    const before = [stored("m1", "user", "Hello"), sentNow("m1", "Hello")[1]];
    expect(ids(discarded(before, "m1"))).toEqual(["m1"]);
  });
});

describe("what a read no longer shows", () => {
  const written = [
    stored("u0", "user", "Before"),
    stored("u1", "user", "Refused"),
    fromStored(listed("a1", "assistant", "", { status: "running" })),
  ];

  it("is gone, with the whole conversation listed or only its newest page", () => {
    expect(ids(merge(written, [listed("u0", "user", "Before")], true))).toEqual(["u0"]);
    expect(ids(merge(written, [listed("u0", "user", "Before")]))).toEqual(["u0"]);
    expect(merge(written.slice(1), [], true)).toEqual([]);
  });

  it("stays when it can be older than the page that was read", () => {
    const newest = [listed("a2", "assistant", "Two"), listed("u2", "user", "Second")];
    const current = [stored("u0", "user", "Before"), stored("u2", "user", "Second")];
    expect(ids(merge(current, newest))).toEqual(["u0", "u2", "a2"]);
    expect(ids(merge([stored("u0", "user", "Before")], newest))).toEqual(["u0", "u2", "a2"]);
  });

  it("stays when this page sent it", () => {
    const sent = named(asked([], "m1", "Hello"), "m1", "a1");
    expect(ids(merge(sent, [], true))).toEqual(["m1"]);
    const read = merge(asked([], "m1", "Hello"), [listed("m1", "user", "Hello")], true);
    expect(ids(merge(read, [], true))).toEqual(["m1"]);
    expect(ids(merge(asked([], "m2", "Unsure"), [], true))).toEqual(["m2", pendingId("m2")]);
  });
});

describe("a read of the newest messages", () => {
  it("puts what is new after the message before it, not after one sent later", () => {
    // The first message was stopped before its answer had a name; a second was sent; now a read shows both.
    const current: Message[] = [
      sentNow("m1", "First")[0],
      { ...sentNow("m1", "First")[1], status: "cancelled" },
      stored("m2", "user", "Second"),
      stored("a2", "assistant", "Two"),
    ];
    const after = merge(current, [
      listed("a2", "assistant", "Two"),
      listed("m2", "user", "Second"),
      listed("a1", "assistant", "", { status: "cancelled" }),
      listed("m1", "user", "First"),
    ]);
    expect(ids(after)).toEqual(["m1", "a1", "m2", "a2"]);
  });

  it("puts what is new at the end when what is before it is not shown", () => {
    const after = merge([stored("u0", "user", "Before")], [listed("u9", "user", "Elsewhere")]);
    expect(ids(after)).toEqual(["u0", "u9"]);
  });
});

describe("the documents a tool's result came from", () => {
  const call = { call_id: "t1", name: "find_documents", label: "Find documents", arguments: "{}" };
  const part: Schemas["ToolPart"] = { type: "tool", ...call, ok: true, sources: [], documents: ["b.txt"] };
  const finished = { type: "tool_finished" as const, call_id: "t1", ok: true, sources: [] };
  const running = () => applyEvent(sentNow("m1", "Hi")[1], { type: "tool_started", ...call });
  const documentsOf = (message: Message) =>
    message.parts.flatMap((each) => (each.type === "tool" ? [each.documents] : []));
  const read = (of: unknown) =>
    fromStored(listed("a1", "assistant", "", { parts: [of] as Schemas["Message"]["parts"] }));

  it("come with the event that ends a tool, and with a stored part", () => {
    expect(documentsOf(running())).toEqual([[]]);
    expect(documentsOf(applyEvent(running(), { ...finished, documents: ["a.txt"] }))).toEqual([["a.txt"]]);
    expect(documentsOf(read(part))).toEqual([["b.txt"]]);
  });

  it("are none where an API one deployment older says nothing of them", () => {
    const older: Record<string, unknown> = { ...part };
    delete older.documents;
    const event = finished as unknown as Extract<AssistantEvent, { type: "tool_finished" }>;
    expect(documentsOf(applyEvent(running(), event))).toEqual([[]]);
    expect(documentsOf(read(older))).toEqual([[]]);
  });
});
