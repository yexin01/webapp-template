// @vitest-environment node
/** OBS-07: an error that repeats the one before it is one event a minute, and a report that got lost does not count. */
import type { ErrorEvent } from "@sentry/nextjs";

import { dropRepeatedErrors } from "./sentry-repeats";

type Client = Parameters<NonNullable<ReturnType<typeof dropRepeatedErrors>["setup"]>>[0];
type Answer = { statusCode?: number };

/** The integration as a client runs it: `sends` says whether an event goes out, `answers` gives it what came back. */
function started(options?: Parameters<typeof dropRepeatedErrors>[0]) {
  const integration = dropRepeatedErrors(options);
  const hooks = new Map<string, (event: unknown, answer: Answer) => void>();
  const client = {
    on: (hook: string, callback: (event: unknown, answer: Answer) => void) => hooks.set(hook, callback),
  } as unknown as Client;
  integration.setup?.(client);
  return {
    sends: (event: ErrorEvent) => integration.processEvent?.(event, {}, client) !== null,
    answers: (answer: Answer) => hooks.get("afterSendEvent")?.({}, answer),
  };
}

const stack = (lineno: number, colno = 7, filename = "app:///page.js") => ({
  frames: [{ filename, function: "Page", lineno, colno }],
});

/** A failed export: an error with a cause, which the SDK lists first. */
const failure = ({
  message = "The export failed",
  cause = "fetch failed",
  type = "Error",
  at = stack(12),
} = {}) =>
  ({
    type: undefined,
    exception: {
      values: [
        { type: "TypeError", value: cause, stacktrace: stack(3) },
        { type, value: message, stacktrace: at },
      ],
    },
  }) as ErrorEvent;

const START = Date.parse("2026-12-26T12:00:00.000Z");
/** The clock, so many seconds after the test began. */
const setClock = (seconds: number) => vi.setSystemTime(START + seconds * 1000);

beforeEach(() => {
  vi.useFakeTimers({ now: START, toFake: ["Date"] });
});

afterEach(() => {
  vi.useRealTimers();
});

describe("dropRepeatedErrors", () => {
  it("sends an error that keeps repeating once a minute", () => {
    const { sends } = started();
    const sent = [0, 0.1, 30, 59.9, 60, 90, 119.9, 120].filter((second) => {
      setClock(second);
      return sends(failure());
    });
    expect(sent).toEqual([0, 60, 120]);
  });

  it.each([
    ["message, though its cause is the same", failure({ message: "The sign-in failed" })],
    ["type, though its cause is the same", failure({ type: "RangeError" })],
    ["line, though its cause is the same", failure({ at: stack(13) })],
    ["column, as in a bundle of one line", failure({ at: stack(12, 8) })],
    ["file", failure({ at: stack(12, 7, "app:///other.js") })],
    ["cause", failure({ cause: "read ECONNRESET" })],
    ["fingerprint", { ...failure(), fingerprint: ["exports"] }],
    ["event's message", { ...failure(), message: "Reported by hand" }],
  ])("sends an error at once that has another %s", (_case, other) => {
    const { sends } = started();
    expect([failure(), other, failure()].map(sends)).toEqual([true, true, true]);
  });

  it.each([
    ["nothing came back (no network, a rate limit, a full queue)", {}],
    ["Sentry was busy", { statusCode: 503 }],
    ["Sentry had too many", { statusCode: 429 }],
  ])("sends the next repeat when a report got lost: %s", (_case, answer) => {
    const { sends, answers } = started();
    expect(sends(failure())).toBe(true);
    answers(answer);
    expect(sends(failure())).toBe(true);
    answers({ statusCode: 200 });
    expect(sends(failure())).toBe(false);
  });

  it("does not repeat within the minute what Sentry refused: it would be refused again", () => {
    const { sends, answers } = started();
    expect(sends(failure())).toBe(true);
    answers({ statusCode: 413 });
    expect(sends(failure())).toBe(false);
  });

  it("does not listen to a transport that answers before it has sent a report, as the edge runtime's does", () => {
    const { sends, answers } = started({ hearsBack: false });
    expect(sends(failure())).toBe(true);
    answers({});
    expect(sends(failure())).toBe(false);
  });

  it("lets every event through that has neither a message nor an error to compare", () => {
    const { sends } = started();
    const entry = (message: string) => ({ type: undefined, logentry: { message } }) as ErrorEvent;
    expect([entry("Backup failed"), entry("Payment failed"), entry("Payment failed")].map(sends)).toEqual([
      true,
      true,
      true,
    ]);
  });

  it("does not wait for a clock that was set back", () => {
    const { sends } = started();
    expect(sends(failure())).toBe(true);
    setClock(-3600);
    expect(sends(failure())).toBe(true);
  });

  it("lets every item through that is no error", () => {
    const { sends } = started();
    const transaction = { ...failure(), type: "transaction" } as unknown as ErrorEvent;
    expect([transaction, transaction].map(sends)).toEqual([true, true]);
  });
});
