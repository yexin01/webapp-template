import "@testing-library/jest-dom/vitest";

import net from "node:net";

import { configure, getConfig } from "@testing-library/react";

/**
 * What a test finds on the screen has run its effects. When a render took long, React runs the effects (a listener
 * attached, focus moved) in the turn after the one that changed the page, and `findBy…` and `waitFor` could return
 * between the two: a test that then pressed a key or looked for the focus failed on a busy machine only.
 */
const { asyncWrapper } = getConfig();
const nextTurn = setImmediate; // the real one: a test may replace the timers
configure({
  asyncWrapper: (wait) =>
    asyncWrapper(async () => {
      const found = await wait();
      await new Promise((resolve) => nextTurn(resolve));
      return found;
    }),
});

/**
 * Unit tests run in mock mode and contact no provider (spec ENV-02). A connection to a host other than this machine is
 * refused, so nothing leaves it, and recorded: an SDK may swallow the refusal (and retry quietly), so the check is the
 * record, not the error. After each test file, any attempt not yet reported fails that file. Loopback and local socket
 * files are allowed. An SDK that loaded before a test replaced fetch keeps the real one, and sends what it
 * holds when the page goes away: the check makes that happen first, so the file that loaded it fails.
 */
type Guard = { attempts: string[]; reported: number };
const GUARD = Symbol.for("webapp-template.vitest.network-guard");
const LOOPBACK = /^(localhost|127(\.\d{1,3}){3}|::1|\[::1\]|::ffff:127(\.\d{1,3}){3})$/i;

/** The host a `Socket.prototype.connect` call names, or null for a local socket file. */
function target(args: unknown[]): { host: string; port: unknown } | null {
  // net.connect and tls.connect hand the socket their normalized arguments: one array whose first item is the options.
  const first = Array.isArray(args[0]) ? (args[0] as unknown[])[0] : args[0];
  if (typeof first === "object" && first !== null) {
    const options = first as { host?: unknown; path?: unknown; port?: unknown };
    if (options.path !== undefined) return null;
    return { host: typeof options.host === "string" ? options.host : "localhost", port: options.port };
  }
  if (typeof first === "string" && !/^\d+$/.test(first)) return null; // a path
  return { host: typeof args[1] === "string" ? args[1] : "localhost", port: first };
}

function install(): Guard {
  const holder = globalThis as typeof globalThis & { [GUARD]?: Guard };
  const installed = holder[GUARD];
  if (installed) return installed; // once per process: a worker runs this file before each test file
  const guard: Guard = { attempts: [], reported: 0 };
  const connect = net.Socket.prototype.connect;
  net.Socket.prototype.connect = function (this: net.Socket, ...args: unknown[]) {
    const named = target(args);
    if (named && !LOOPBACK.test(named.host)) {
      guard.attempts.push(`${named.host}:${String(named.port)}`);
      const refused = Object.assign(new Error(`A unit test tried to connect to ${named.host}`), {
        code: "ENETUNREACH",
      });
      process.nextTick(() => this.destroy(refused));
      return this;
    }
    return (connect as (...a: unknown[]) => net.Socket).apply(this, args);
  } as typeof net.Socket.prototype.connect;
  holder[GUARD] = guard;
  return guard;
}

const guard = install();

afterAll(async () => {
  // An SDK sends what it still holds when the page goes away, as the environment's teardown makes it do: make it send
  // now, while this file can still fail.
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("pagehide"));
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  const unreported = guard.attempts.slice(guard.reported);
  guard.reported = guard.attempts.length;
  expect(
    unreported,
    "a unit test file tried to connect to a host outside this machine (spec ENV-02: tests run in mock mode)",
  ).toEqual([]);
});
