// @vitest-environment node
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { siteNameFromLayout } from "./seo.build";

const webDir = path.resolve(import.meta.dirname, "..");
const scratch: string[] = [];

afterAll(() => scratch.forEach((dir) => rmSync(dir, { recursive: true, force: true })));

/** A web app folder whose root layout holds `source`. */
function appWith(source: string): string {
  const dir = mkdtempSync(path.join(tmpdir(), "seo-name-"));
  scratch.push(dir);
  mkdirSync(path.join(dir, "src", "app"), { recursive: true });
  writeFileSync(path.join(dir, "src", "app", "layout.tsx"), source);
  return dir;
}

describe("the app's name, from the root layout's title (which pnpm init-template writes)", () => {
  it("is the name the root layout shows", async () => {
    const { metadata } = await import("./app/layout");
    expect(siteNameFromLayout(webDir)).toBe((metadata.title as { default: string }).default);
  });

  it.each([
    [
      'export const metadata = {\n  title: {\n    default: "Acme Cloud",\n    template: "%s · Acme Cloud",\n  },\n};',
      "Acme Cloud",
    ],
    ['export const metadata = { title: { template: "%s · A", default: "A (beta)!" } };', "A (beta)!"],
    ['export const metadata = { title: { default: "Say \\"hi\\"", template: "%s" } };', 'Say "hi"'],
  ])("is read from %j", (source, name) => {
    expect(siteNameFromLayout(appWith(source))).toBe(name);
  });

  it.each([
    'export const metadata = { title: "Acme" };',
    'export const metadata = { title: { default: "" } };',
    "export const metadata = { title: { default: NAME } };",
    "export const metadata = {};",
  ])("is asked for in %j with what to write", (source) => {
    expect(() => siteNameFromLayout(appWith(source))).toThrow(/title: \{ default: "Your app's name"/);
  });
});
