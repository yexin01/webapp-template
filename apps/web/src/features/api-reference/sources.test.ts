// @vitest-environment node
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

/** KEY-13: what the reference's pages may not do, checked in the sources: jsdom neither bundles nor lays out. */
const src = path.resolve(import.meta.dirname, "../..");

describe("what keeps the document out of the browser", () => {
  const sources = (folder: string): string[] =>
    readdirSync(folder, { recursive: true, encoding: "utf8" })
      .filter((file) => /\.[cm]?[jt]sx?$/.test(file) && !/\.(test|testing)\./.test(file))
      .map((file) => path.join(folder, file));

  // `server-only` fails the build when a module of the browser imports this one (features/api-reference/contract.ts).
  it("is read by one module, which the browser may not import", () => {
    const readers = sources(src).filter((file) =>
      /contracts\/openapi\.json["']/.test(readFileSync(file, "utf8")),
    );
    expect(readers.map((file) => path.relative(src, file))).toEqual(["features/api-reference/contract.ts"]);
    expect(readFileSync(readers[0]!, "utf8")).toMatch(/^import "server-only";$/m);
  });
});

describe("a narrow page (WCAG 1.4.10)", () => {
  const stylesheet = readFileSync(path.join(import.meta.dirname, "reference.module.css"), "utf8").replace(
    /\/\*[\s\S]*?\*\//g,
    "",
  );
  const declared = (selector: string) =>
    [...stylesheet.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
      .filter(([, selectors = ""]) => selectors.split(",").some((one) => one.trim() === selector))
      .map(([, , body = ""]) => body)
      .join(";");

  // A path, a field's name and an example have few places to break at.
  it("breaks a long word anywhere, and wraps the examples", () => {
    expect(declared(".reference")).toMatch(/overflow-wrap:\s*anywhere/);
    expect(declared(".example")).toMatch(/white-space:\s*pre-wrap/);
    // Nothing keeps a line from wrapping, and no box scrolls on its own.
    expect(stylesheet).not.toMatch(/nowrap|overflow-x/);
  });
});

// pack:docker:start
describe("the web image", () => {
  const file = (name: string) => readFileSync(path.resolve(src, "../../..", name), "utf8");

  // Its build context lets in only what is listed, and the build stage copies only what it names.
  it("is built with the document the reference reads", () => {
    expect(file("docker/web/Dockerfile.dockerignore").split("\n")).toContain(
      "!packages/contracts/openapi.json",
    );
    expect(file("docker/web/Dockerfile")).toMatch(
      /^COPY packages\/contracts\/openapi\.json packages\/contracts\/$/m,
    );
  });
});
// pack:docker:end
