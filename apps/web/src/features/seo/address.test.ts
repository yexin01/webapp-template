// @vitest-environment node
import { afterEach, describe, expect, it, vi } from "vitest";

import { loadSeo, randomText, seeded } from "./site.testing";

afterEach(() => vi.unstubAllEnvs());

describe("absoluteUrl", () => {
  it.each([
    ["/", "https://app.example.com/"],
    ["/sign-in", "https://app.example.com/sign-in"],
    ["/opengraph-image/card.png", "https://app.example.com/opengraph-image/card.png"],
    ["/#organization", "https://app.example.com/#organization"],
    ["/a?b=c&d=e", "https://app.example.com/a?b=c&d=e"],
    ["/café", "https://app.example.com/caf%C3%A9"],
    ["/a b", "https://app.example.com/a%20b"],
  ])("puts the site's origin before %j", async (path, address) => {
    const { absoluteUrl } = await loadSeo();
    expect(absoluteUrl(path)).toBe(address);
  });

  it.each([
    "",
    "sign-in",
    "./sign-in",
    "//evil.test",
    "//evil.test/x",
    "///evil.test",
    "/\\evil.test",
    "\\/evil.test",
    "\\\\evil.test",
    "/a\\b",
    "https://evil.test/",
    "http:evil.test",
    "javascript:alert(1)",
    " /a",
    "/a\tb",
    "/\t/evil.test",
    "/\n/evil.test",
    "/\r/evil.test",
    "/a\u0000",
    "/a\u007f",
    "/a\u0085",
    "/a/../b",
    "/..",
    "/.",
    "/a/./b",
    "/a/%2e%2E/b",
    "/%2e",
    "/a/.%2e?x",
    "/a/..#b",
  ])("refuses %j, which is not a path of this application", async (path) => {
    const { absoluteUrl } = await loadSeo();
    expect(() => absoluteUrl(path)).toThrow(/not a path of this application/);
  });

  it.each([
    "http://localhost:3000",
    "https://app.example.com",
    "https://app.example.com:8443",
    "http://[::1]:3000",
    "http://[0:0:0:0:0:0:0:1]:3000",
  ])("only ever answers an address of %s, whatever the path (generated)", async (origin) => {
    const { absoluteUrl } = await loadSeo({ origin });
    const site = new URL(origin).origin;
    const random = seeded(20261225);
    const alphabet = [
      "/",
      "/",
      "/",
      "\\",
      ".",
      "..",
      "%",
      "2e",
      "2F",
      "e",
      "@",
      ":",
      "?",
      "#",
      "&",
      "=",
      " ",
    ].concat([
      "\t",
      "\n",
      "\r",
      "\u0000",
      "\u0085",
      "\u2028",
      "　",
      "é",
      "😀",
      "evil.test",
      "https:",
      "a",
      "-",
    ]);
    let answered = 0;
    for (let i = 0; i < 4000; i += 1) {
      const path = `${random() < 0.8 ? "/" : ""}${randomText(random, alphabet, 8)}`;
      let address: string;
      try {
        address = absoluteUrl(path);
      } catch {
        continue;
      }
      answered += 1;
      expect(new URL(address).origin, `${JSON.stringify(path)} left the site`).toBe(site);
      expect(address.startsWith(`${site}/`), `${JSON.stringify(path)} -> ${address}`).toBe(true);
    }
    expect(answered, "the generator makes paths the function takes").toBeGreaterThan(500);
  });
});
