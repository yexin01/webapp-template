import { describe, expect, it } from "vitest";

import { isAppPath } from "./app-path";

describe("a path of this app (SEC-14)", () => {
  it.each([
    "/",
    "/dashboard",
    "/things/",
    "/notes",
    "/a/b-c_d.e~f",
    "/things?new=1#form",
    "/dashboard?tab=1",
    "/dashboard#top",
    "/a%20b",
  ])("%j may be opened", (path) => {
    expect(isAppPath(path)).toBe(true);
  });

  it.each([
    "",
    "things",
    "dashboard",
    "//evil.example",
    "//evil.example/path",
    "/\\evil.example",
    "https://evil.example",
    "javascript:alert(1)",
    "data:text/html,x",
    "/a b",
    "/a\tb",
    "/a\nb",
    "/a\\b",
    "/é",
    "/things\u{202e}",
    // What a browser makes of it names another host when it is read again.
    "/.//evil.example",
    "/x/..//evil.example",
  ])("%j is not offered", (path) => {
    expect(isAppPath(path)).toBe(false);
  });
});
