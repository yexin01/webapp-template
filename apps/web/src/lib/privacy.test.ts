import { readFileSync } from "node:fs";
import path from "node:path";

import { filterProperties } from "./analytics";
import { redactDeep, redactText, SENSITIVE_QUERY_PARAMETERS, stripQuery } from "./redact";

/** The names in `_SENSITIVE_QUERY` of the API's redaction.py, without its pattern for Clerk's parameters. */
const API_QUERY_PARAMETERS: string[] = (() => {
  const source = readFileSync(
    path.resolve(import.meta.dirname, "../../../api/app/kernel/infrastructure/redaction.py"),
    "utf8",
  );
  const call = /_SENSITIVE_QUERY = re\.compile\(([\s\S]*?)\n\)/.exec(source)?.[1] ?? "";
  const pattern = [...call.matchAll(/r"((?:[^"\\]|\\.)*)"/g)].map((match) => match[1]).join("");
  const names = /\[\?&\]\(\?:([^()]*)\)=/.exec(pattern)?.[1]?.split("|") ?? [];
  return names.filter((name) => !name.includes("["));
})();

describe("analytics allowlist", () => {
  it("drops properties that are not allowlisted for the event", () => {
    const props = { source: "web", email: "person@example.com" } as unknown as { source: string };
    expect(filterProperties("integration_test_sent", props)).toEqual({ source: "web" });
    expect(filterProperties("billing_portal_clicked", props as never)).toEqual({}); // pack:stripe
  });
});

describe("redaction", () => {
  it.each([
    "sk_" + "live_CANARY1234567890",
    "whsec_CANARY1234567890",
    "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl",
    "Bearer abcdefghijklmnop",
    "sk-" + "proj-CANARY_1234567890",
    "person@example.com",
  ])("removes %s", (secret) => {
    expect(redactText(`value ${secret} end`)).not.toContain(secret);
  });

  it("removes token query parameters and strips URLs", () => {
    expect(redactText("/x?token=abc123&ok=1")).toBe("/x?token=[REDACTED]&ok=1");
    expect(stripQuery("https://a.example/p?session_id=1#frag")).toBe("https://a.example/p");
  });

  it.each([...SENSITIVE_QUERY_PARAMETERS, "__clerk_unknown_future_param"])(
    "removes the value of the %s query parameter",
    (name) => {
      expect(redactText(`/p?a=1&${name}=CANARY&b=2`)).toBe(`/p?a=1&${name}=[REDACTED]&b=2`);
    },
  );

  // The API's own list, read from its source, so that a name added there and not here fails this test.
  it.each(API_QUERY_PARAMETERS)("removes the value of the %s query parameter, as the API does", (name) => {
    expect(redactText(`/p?a=1&${name}=CANARY&b=2`)).toBe(`/p?a=1&${name}=[REDACTED]&b=2`);
  });

  it("reads the API's list of query parameters", () => {
    expect(API_QUERY_PARAMETERS).toEqual(expect.arrayContaining(["token", "password", "signature"]));
  });

  it.each([
    ["after a hyphen", "id-", "id-"],
    ["after a dot", "ref.abc.", "ref.abc."],
    ["from the first eyJ of a longer run", "abc-eyJxxxx-", "abc-"],
  ])("removes a JWT %s", (_label, prefix, kept) => {
    const jwt = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl";
    expect(redactText(`${prefix}${jwt} end`)).toBe(`${kept}[REDACTED] end`);
  });

  it("removes an email address whose local part runs on past 64 characters", () => {
    const text = `x ${"a".repeat(100)}.jane.doe@example.com y`;
    expect(redactText(text)).not.toMatch(/jane|@example\.com/);
  });

  it.each([100, 300])("removes the whole of an email address with a %i-character local part", (length) => {
    const local = `jane.doe${"a".repeat(length - "jane.doe".length)}`;
    expect(redactText(`x ${local}@example.com y`)).toBe("x [REDACTED] y");
  });

  it.each(["+", "-", "_", "%", "7"])(
    "removes an email address written right after another one, joined by %s",
    (joiner) => {
      expect(redactText(`x to=jane@example.com${joiner}bob@example.org y`)).not.toMatch(/jane|bob|example/);
    },
  );

  const ADDRESSES_IN_ANY_SCRIPT = [
    "josé@example.com",
    "jose\u0301@example.com",
    "josé+tag@example.co.uk",
    "иван@example.ru",
    "用户@example.cn",
    "user@münchen.de",
    "иван@пример.рф",
    "用户@例子.中国",
  ];

  it.each(ADDRESSES_IN_ANY_SCRIPT)("removes the email address %s", (address) => {
    expect(redactText(`failed for ${address} now`)).toBe("failed for [REDACTED] now");
  });

  it.each(["+", "-", "_", "%", "7"])(
    "removes an email address in any script written right after another, joined by %s",
    (joiner) => {
      expect(redactText(`x to=josé@example.com${joiner}иван@пример.рф y`)).toBe("x to=[REDACTED] y");
    },
  );

  it.each(["ça va@bien", "a@b", "5€ @ 3", "@пример.рф", "иван@", "иван@пример"])(
    "keeps %s, which holds no email address",
    (text) => {
      expect(redactText(`x ${text} y`)).toBe(`x ${text} y`);
    },
  );

  it.each(["josé@example.com", "jose\u0301@example.com", "иван@пример.рф", "用户@例子.中国"])(
    "drops the email address %s however the length limit cuts it",
    (address) => {
      const kept = new Set<string>();
      for (let cut = 0; cut <= address.length; cut++) {
        const filler = " ".repeat(4096 - cut);
        kept.add(
          redactText(`${filler}${address} tail`)
            .slice(filler.length)
            .replace(/\[truncated\]$/, ""),
        );
      }
      expect([...kept]).toEqual([""]);
    },
  );

  it("removes what the unbounded email pattern removed, on 20,000 generated strings", () => {
    const unbounded = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
    const fragments = [
      "ab",
      "c",
      ".",
      "@",
      "+",
      "-",
      "1",
      " ",
      "x.yz",
      "@q.rs",
      ".tu",
      "_",
      "%",
      ".v",
      ",",
      "@a",
      "b.cd",
    ];
    let seed = 1; // Park–Miller, so a failing string can be reproduced
    const pick = (count: number) => {
      seed = (seed * 48_271) % 2_147_483_647;
      return seed % count;
    };
    for (let i = 0; i < 20_000; i++) {
      const text = Array.from({ length: 1 + pick(12) }, () => fragments[pick(fragments.length)]).join("");
      // Addresses written one after another, which it matched one by one, are now one match.
      const expected = text.replace(unbounded, "[REDACTED]").replace(/(?:\[REDACTED\])+/g, "[REDACTED]");
      expect(redactText(text), text).toBe(expected);
    }
  });
});

describe("redaction cost on long strings (OBS-06)", () => {
  const MB = 1_000_000;
  const SECRET = "sk_" + "live_CANARY1234567890";
  const timed = <T>(run: () => T): [T, number] => {
    const started = performance.now();
    const result = run();
    return [result, performance.now() - started];
  };

  it.each([
    ["a run of email characters", "a".repeat(50_000)],
    ["a run of JWT-like segments", "eyJ-".repeat(12_500)],
    ["a long local part before a dotted domain", `${"a".repeat(25_000)}@${"b.".repeat(12_500)}`],
  ])("takes linear time on %s, even without the length cap", (_label, text) => {
    const [, ms] = timed(() => redactText(text, Infinity));
    expect(ms).toBeLessThan(500);
  });

  // Long enough that a quadratic pattern takes seconds, so it fails; on 1 MB it would stall the run for an hour.
  const RUN = 84_000;
  const unchanged = (text: string): [string, string] => [text, text];
  it.each<[string, string, string]>([
    ["local-part characters", ...unchanged("a.%+-_".repeat(RUN / 6))],
    ["local-part characters before an @", ...unchanged(`${"a".repeat(RUN)}@`)],
    ["local-part characters before an address", `${"a".repeat(RUN)}@example.com`, "[REDACTED]"],
    ["@ between local-part characters", ...unchanged("a@".repeat(RUN / 2))],
    ["@", ...unchanged("@".repeat(RUN))],
    ["dots after an @", ...unchanged(`a@${".".repeat(RUN)}`)],
    ["dotted labels after an @", ...unchanged(`a@${"b.".repeat(RUN / 2)}`)],
    ["addresses written one after another", `a@b.cc${".d@e.ff".repeat(RUN / 7)}`, "[REDACTED]"],
    ["near-addresses after one", `a@b.cc${".d@e".repeat(RUN / 4)}`, `[REDACTED]${".d@e".repeat(RUN / 4)}`],
    ["accented local-part characters", ...unchanged("é.%+-_".repeat(RUN / 6))],
    ["accented local-part characters before an @", ...unchanged(`${"é".repeat(RUN)}@`)],
    ["accented local-part characters before an address", `${"é".repeat(RUN)}@example.com`, "[REDACTED]"],
    ["dotted Cyrillic labels after an @", ...unchanged(`a@${"д.".repeat(RUN / 2)}`)],
    ["addresses in Cyrillic written one after another", `й@д.сс${".д@е.фф".repeat(RUN / 7)}`, "[REDACTED]"],
  ])(
    "redacts email addresses in linear time on a run of %s, even without the length cap",
    (_label, text, expected) => {
      const [redacted, ms] = timed(() => redactText(text, Infinity));
      expect(ms).toBeLessThan(500);
      expect(redacted).toBe(expected);
    },
  );

  it("keeps the first 4096 characters, without a token cut in half", () => {
    const filler = "word ".repeat(819); // 4095 characters
    const redacted = redactText(`${filler}x${SECRET} ${SECRET}`);
    expect(redacted).toBe(`${filler}[truncated]`);
    expect(redactText(`${filler}x`)).toBe(`${filler}x`);
  });

  it("strips URLs with 2 MB of separators in linear time", () => {
    const base = "https://app.example.com/dashboard";
    const urls = ["#", "?", "?#"].map(
      (separator) => `${base}${separator.repeat((2 * MB) / separator.length)}`,
    );
    const [stripped, ms] = timed(() => urls.map(stripQuery));
    expect(ms).toBeLessThan(500);
    expect(stripped).toEqual([base, base, base]);
  });
});

describe("deep redaction for error reports", () => {
  const SECRET = "sk_" + "live_CANARY1234567890";

  class ThrowingToString {
    toString(): string {
      throw new Error("toString failed");
    }
  }
  const unreadable: [string, () => unknown][] = [
    ["an instance whose toString throws", () => new ThrowingToString()],
    // String() throws: no toString anywhere on the prototype chain.
    ["an instance without Object.prototype", () => Object.create(Object.create(null) as object) as object],
    [
      "an object with a throwing getter",
      () =>
        Object.defineProperty({}, "boom", {
          enumerable: true,
          get() {
            throw new Error("getter failed");
          },
        }),
    ],
    [
      "a proxy that cannot list its keys",
      () =>
        new Proxy(
          {},
          {
            ownKeys() {
              throw new Error("ownKeys failed");
            },
          },
        ),
    ],
  ];

  it.each(unreadable)("never throws on %s, and keeps redacting its siblings", (_label, make) => {
    expect(redactDeep(make())).toSatisfy((v: unknown) => JSON.stringify(v).includes("[Unserializable]"));
    const value = { secret: SECRET, odd: make() };
    const redacted = redactDeep(value) as Record<string, unknown>;
    expect(redacted.secret).toBe("[REDACTED]");
    expect(JSON.stringify(redacted.odd)).toContain("[Unserializable]");
  });

  it("replaces only the property that cannot be read", () => {
    const value = Object.defineProperty({ secret: SECRET }, "boom", {
      enumerable: true,
      get() {
        throw new Error("getter failed");
      },
    });
    expect(redactDeep(value)).toEqual({ secret: "[REDACTED]", boom: "[Unserializable]" });
  });

  it("cuts cycles and repeated references", () => {
    const node: Record<string, unknown> = { secret: SECRET };
    node.self = node;
    const shared = { secret: SECRET };
    const redacted = redactDeep({ node, a: shared, b: shared }) as Record<string, Record<string, unknown>>;
    expect(redacted.node?.self).toBe("[Circular]");
    expect(redacted.a?.secret).toBe("[REDACTED]");
    expect(redacted.b).toBe("[Repeated]");
    // Every key pointing back at the object: without cycle tracking this grows as k^depth.
    const fan: Record<string, unknown> = {};
    for (let i = 0; i < 50; i++) fan[`k${i}`] = fan;
    const started = performance.now();
    expect(JSON.stringify(redactDeep(fan))).not.toContain(SECRET);
    expect(performance.now() - started).toBeLessThan(250);
  });

  it("bounds breadth and total work, and redacts object keys", () => {
    const rows = Array.from({ length: 100_000 }, (_, i) => ({ id: i, email: `person${i}@example.com` }));
    const wide = Object.fromEntries(Array.from({ length: 5_000 }, (_, i) => [`key${i}`, i]));
    const grid = Array.from({ length: 1_000 }, () => Array.from({ length: 1_000 }, (_, i) => ({ i })));
    const started = performance.now();
    const redactedRows = redactDeep(rows) as unknown[];
    const redactedWide = redactDeep(wide) as Record<string, unknown>;
    const redactedGrid = JSON.stringify(redactDeep(grid));
    expect(performance.now() - started).toBeLessThan(1_000);
    expect(redactedRows).toHaveLength(1_001);
    expect(redactedRows.at(-1)).toBe("[99000 more items]");
    expect(JSON.stringify(redactedRows)).not.toContain("@example.com");
    expect(Object.keys(redactedWide)).toHaveLength(1_001);
    expect(redactedGrid).toContain("[Truncated]");
    expect(redactDeep({ [`${SECRET}`]: 1 })).toEqual({ "[REDACTED]": 1 });
  });
});
