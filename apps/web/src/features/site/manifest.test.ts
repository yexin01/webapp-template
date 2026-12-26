// @vitest-environment node
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import { siteManifest } from "./manifest";

const appDir = path.resolve(import.meta.dirname, "../../app");

/** SITE-04: what a browser reads to install the app. */
describe("the web manifest", () => {
  it("starts at the home page and shows the app's own icon, which the app has", () => {
    expect(siteManifest()).toMatchObject({ start_url: "/", scope: "/", display: "browser" });
    expect(siteManifest().icons).toEqual([{ src: "/icon.svg", sizes: "any", type: "image/svg+xml" }]);
    expect(existsSync(path.join(appDir, "icon.svg"))).toBe(true);
  });

  // The name is written in two places, and `pnpm init-template` writes both: a rename by hand can miss one.
  it("calls the app what the root layout's title calls it", () => {
    const { name, short_name: shortName } = siteManifest();
    const layout = readFileSync(path.join(appDir, "layout.tsx"), "utf8");
    expect(name).toBeTruthy();
    expect(shortName).toBe(name);
    expect(layout).toContain(`default: ${JSON.stringify(name)}`);
  });
});
