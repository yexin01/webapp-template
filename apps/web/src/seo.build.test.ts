// @vitest-environment node
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { siteNameFromLayout } from "./seo.build";

const webDir = path.resolve(import.meta.dirname, "..");
const scratch: string[] = [];

afterAll(() => scratch.forEach((dir) => rmSync(dir, { recursive: true, force: true })));

/** A web app folder whose root layout, at `...at`/layout.tsx, holds `source`. */
function appWith(source: string, at: string[] = ["src", "app"]): string {
  const dir = mkdtempSync(path.join(tmpdir(), "seo-name-"));
  scratch.push(dir);
  mkdirSync(path.join(dir, ...at), { recursive: true });
  writeFileSync(path.join(dir, ...at, "layout.tsx"), source);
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

  it("is read from app/layout.tsx too, in an app without a src folder", () => {
    const layout = 'export const metadata = { title: { default: "Acme Cloud", template: "%s" } };';
    expect(siteNameFromLayout(appWith(layout, ["app"]))).toBe("Acme Cloud");
  });

  it("asks for a root layout where the app has none", () => {
    const dir = mkdtempSync(path.join(tmpdir(), "seo-name-"));
    scratch.push(dir);
    expect(() => siteNameFromLayout(dir)).toThrow(/no root layout.*src\/app\/layout\.tsx.*app\/layout\.tsx/);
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
