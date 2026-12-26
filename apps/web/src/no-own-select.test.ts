// @vitest-environment node
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

/**
 * A choice of one value from a few is `SelectField` (`ui/select-field.tsx`) on every page: its label, its error and its
 * look are made once, and it hands on only a value it offered. A page that writes a `<select>` makes them again.
 */
const OWN_SELECT = /<select\b/;

const srcDir = import.meta.dirname;

/** What a page is made of: `ui/` is where the one `<select>` is. */
const pages = () => ["app", "features"].flatMap((dir) => sources(path.join(srcDir, dir)));

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) return sources(file);
    return /\.tsx?$/.test(entry.name) && !/\.(?:test|d)\.tsx?$/.test(entry.name) ? [file] : [];
  });
}

describe("a page writes no <select> of its own (FE-03)", () => {
  it("scans the pages and the features", () => {
    const files = pages().map((file) => path.relative(srcDir, file));
    expect(files).toEqual(expect.arrayContaining(["app/page.tsx", "features/projects/projects-panel.tsx"]));
  });

  it("finds none", () => {
    const found = pages().flatMap((file) =>
      readFileSync(file, "utf8")
        .split("\n")
        .flatMap((line, index) =>
          OWN_SELECT.test(line) ? [`${path.relative(srcDir, file)}:${index + 1}`] : [],
        ),
    );
    expect(found, "Use SelectField (src/ui/select-field.tsx).").toEqual([]);
  });

  it.each(["<select", "<select>", '<select id="size">'])("recognizes %s", (code) => {
    expect(code).toMatch(OWN_SELECT);
  });

  it.each(["<SelectField", "useRef<HTMLSelectElement>(null)"])("lets %s through", (code) => {
    expect(code).not.toMatch(OWN_SELECT);
  });
});
