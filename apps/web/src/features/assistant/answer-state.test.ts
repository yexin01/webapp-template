/**
 * The messages on the page while their fate is being learnt: what a send, a read and a refusal do to them.
 */
import type { Schemas } from "@/lib/api/client";

import { asked, discarded, fromStored, merge, named, pendingId, sentNow, type Message } from "./answer-state";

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
