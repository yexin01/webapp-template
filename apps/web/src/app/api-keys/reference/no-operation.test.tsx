import { readFileSync } from "node:fs";
import path from "node:path";

import { render, screen } from "@testing-library/react";

import { referenceTags } from "@/features/api-reference";

import { generateStaticParams } from "./[tag]/page";
import ApiReferencePage from "./page";

/**
 * KEY-11: an app where no operation takes a key, as when the example of projects is gone and no other route was given
 * one yet. The document is the committed one, less what it says of keys.
 */
vi.mock("../../../../../../packages/contracts/openapi.json", async (importOriginal) => {
  const { default: contract } = await importOriginal<{
    default: { paths: Record<string, Record<string, object>> };
  }>();
  const paths = Object.entries(contract.paths).map(([route, item]) => [
    route,
    Object.fromEntries(
      Object.entries(item).map(([method, operation]) => [method, { ...operation, security: [] }]),
    ),
  ]);
  return { default: { ...contract, paths: Object.fromEntries(paths) as object } };
});

const guide = "docs/features/api-keys.md";

describe("the reference of an API where no operation takes a key", () => {
  it("has no page but the first", () => {
    expect(referenceTags()).toEqual([]);
    expect(generateStaticParams()).toEqual([]);
  });

  it("says so in one sentence, names the guide's words on how a route takes one, and explains no call", () => {
    const { container } = render(<ApiReferencePage />);
    expect(container).toHaveTextContent(
      `No operation takes an API key yet. How a route comes to take one is in ${guide}, under “Let a route take a key”.`,
    );
    expect(screen.queryAllByRole("heading", { level: 2 })).toEqual([]);
    expect(container.querySelector("pre")).toBeNull();
    const words = readFileSync(path.resolve(import.meta.dirname, "../../../../../..", guide), "utf8");
    expect(words).toMatch(/^### Let a route take a key$/m);
  });
});
