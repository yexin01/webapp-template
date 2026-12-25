import { expect, it } from "vitest";

import { isAppPath } from "./paths";

it.each(["/", "/dashboard", "/things/", "/things?new=1#form", "/a.b/c-d_e~f"])(
  "takes %j for a page of this app",
  (path) => {
    expect(isAppPath(path)).toBe(true);
  },
);

it.each([
  "",
  "things",
  "https://example.com/things",
  "//example.com/things",
  "/\\example.com",
  "/.//example.com",
  "/things\nmore",
  "/things more",
  "javascript:alert(1)",
  "/things\u{202e}",
])("takes %j for no page of this app", (path) => {
  expect(isAppPath(path)).toBe(false);
});
