// @vitest-environment node
import { afterEach, describe, expect, it, vi } from "vitest";

import { isPublicPage, PUBLIC_PAGES } from "@/lib/page-access";

import { loadSeo, randomText, seeded } from "./site.testing";

afterEach(() => vi.unstubAllEnvs());

/** Paths that look like the public ones and paths that do not. */
function generatedPaths(count: number): string[] {
  const random = seeded(1225);
  const segments = [
    "/",
    "/",
    "sign-in",
    "sign-up",
    "sign-inx",
    "dashboard",
    "api",
    "v1",
    "members",
    "a",
    "..",
    "",
  ];
  return Array.from({ length: count }, () => `/${randomText(random, segments, 5)}`);
}

describe("which builds may be indexed", () => {
  it.each(["local", "test", "preview"])("%s: none, not even the home page", async (appEnv) => {
    const { isIndexingAllowed, mayBeIndexed } = await loadSeo({ appEnv });
    expect(isIndexingAllowed()).toBe(false);
    expect(mayBeIndexed("/")).toBe(false);
  });

  it("production: the public pages meant to be found, and no other path", async () => {
    const { isIndexingAllowed, mayBeIndexed, UNLISTED_PUBLIC_PAGES } = await loadSeo();
    expect(isIndexingAllowed()).toBe(true);
    expect(mayBeIndexed("/")).toBe(true);
    for (const path of generatedPaths(3000)) {
      const unlisted = Object.keys(UNLISTED_PUBLIC_PAGES).some((entry) => {
        const section = entry.replace(/\/\*$/, "");
        return path === section || path.startsWith(`${section}/`);
      });
      expect(mayBeIndexed(path), path).toBe(isPublicPage(path) && !unlisted);
    }
  });

  // next.config.ts hands down only an environment it validated (lib/env.server.test.ts); a build handed none, or
  // another word, is taken for local.
  it.each([undefined, "Production"])(
    "a build handed %j for its environment is taken for local",
    async (appEnv) => {
      const { isIndexingAllowed } = await loadSeo({ appEnv });
      expect(isIndexingAllowed()).toBe(false);
    },
  );
});

describe("the public pages that are not meant to be found", () => {
  it("are public pages, each named once with a reason", async () => {
    const { UNLISTED_PUBLIC_PAGES } = await loadSeo();
    for (const [entry, reason] of Object.entries(UNLISTED_PUBLIC_PAGES)) {
      expect(PUBLIC_PAGES).toContain(entry);
      expect(reason).toMatch(/\S.{10,}/);
    }
  });

  it("leave the rest of the public pages to be found, a section by its root", async () => {
    const { findablePages } = await loadSeo();
    expect(findablePages(["/", "/pricing", "/docs/*", "/sign-in/*", "/sign-up/*"])).toEqual([
      "/",
      "/pricing",
      "/docs",
    ]);
    expect(findablePages(["/*"])).toEqual(["/"]);
    expect(findablePages(["/sign-in/*"])).toEqual([]);
  });

  it("read one list: a section covers its sub-paths exactly as page-access.ts does", async () => {
    const { covers } = await loadSeo();
    for (const path of generatedPaths(3000)) {
      expect(
        PUBLIC_PAGES.some((entry) => covers(entry, path)),
        path,
      ).toBe(isPublicPage(path));
    }
  });
});
