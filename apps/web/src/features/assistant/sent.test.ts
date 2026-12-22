/**
 * What the page knows of the last message it sent: which ID goes with which words, and when that is settled.
 */
import { ApiError } from "@/lib/api/errors";

import { answered, idFor, NOTHING_SENT, returned, sentReducer, type Sent, type SentEvent } from "./sent";

const run = (...events: SentEvent[]): Sent => events.reduce(sentReducer, NOTHING_SENT);
const sent: SentEvent = { type: "sent", id: "m1", text: "Hello" };
const next = () => "m2";

describe("the ID a message is sent with", () => {
  it("is new while nothing is in doubt", () => {
    expect(idFor(NOTHING_SENT, "Hello", next)).toBe("m2");
  });

  it("is the same for the same words while the API may not have them", () => {
    expect(idFor(run(sent), "Hello", next)).toBe("m1");
  });

  it("is new for other words", () => {
    expect(idFor(run(sent), "Hello again", next)).toBe("m2");
  });

  it.each<[string, SentEvent[]]>([
    ["the API said it has it", [sent, { type: "shown", ids: ["m1"] }]],
    ["a read of the conversation showed it", [sent, { type: "shown", ids: ["a1", "m1", "u0"] }]],
    ["the API answered that it did not keep it", [sent, { type: "refused" }]],
  ])("is new once %s", (_why, events) => {
    expect(idFor(run(...events), "Hello", next)).toBe("m2");
  });
});

describe("what is known of the message", () => {
  it("is not settled by a read that does not show it", () => {
    expect(run(sent, { type: "shown", ids: ["u0"] })).toEqual({
      state: "unconfirmed",
      id: "m1",
      text: "Hello",
    });
  });

  it("stays stored when something refuses it afterwards", () => {
    expect(run(sent, { type: "shown", ids: ["m1"] }, { type: "refused" })).toEqual({
      state: "stored",
      id: "m1",
    });
  });

  it("is stored when a later read shows a message the API had refused", () => {
    expect(run(sent, { type: "refused" }, { type: "shown", ids: ["m1"] })).toEqual({
      state: "stored",
      id: "m1",
    });
  });

  it("is of the last message alone", () => {
    expect(run(sent, { type: "sent", id: "m2", text: "Other" }, { type: "shown", ids: ["m1"] })).toEqual({
      state: "unconfirmed",
      id: "m2",
      text: "Other",
    });
  });

  it("is nothing when nothing was sent", () => {
    expect(run({ type: "shown", ids: ["m1"] })).toEqual(NOTHING_SENT);
    expect(run({ type: "refused" })).toEqual(NOTHING_SENT);
  });
});

describe("an answer of the API", () => {
  const status = (value: number) => new ApiError(value, "HTTP_ERROR", "x", null);

  it.each([400, 401, 403, 404, 409, 422, 429, 500, 503])("is its own at status %i", (value) => {
    expect(answered(status(value))).toBe(true);
  });

  it.each<[string, unknown]>([
    ["a lost connection", ApiError.network()],
    ["a timeout", ApiError.timeout()],
    ["a proxy that gave up waiting (408)", status(408)],
    ["a bad gateway", status(502)],
    ["a gateway timeout", status(504)],
    ["an error of another kind", new Error("x")],
  ])("is not known after %s", (_why, error) => {
    expect(answered(error)).toBe(false);
  });
});

describe("words that are given back to the box", () => {
  it("fill an empty box", () => {
    expect(returned("", "Hello")).toBe("Hello");
    expect(returned("  \n", "Hello")).toBe("Hello");
  });

  it("are not written twice", () => {
    expect(returned("Hello", "Hello")).toBe("Hello");
    expect(returned("Hello \n", "Hello")).toBe("Hello");
  });

  it("go before what was typed since, so that neither is lost", () => {
    expect(returned("And then", "Hello")).toBe("Hello\n\nAnd then");
  });
});
