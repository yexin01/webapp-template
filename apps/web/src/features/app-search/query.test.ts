import type { Schemas } from "@/lib/api/client";

import { isAppPath, isAskable, normalize, openable, summary } from "./query";

type Group = Schemas["AppSearchGroup"];

const hit = (id: string, path = "/dashboard"): Schemas["AppSearchHit"] => ({
  id,
  title: `Title ${id}`,
  snippet: "",
  path,
  updated_at: "2026-12-01T00:00:00Z",
});
const group = (label: string, hits: number, over: Partial<Group> = {}): Group => ({
  kind: label.toLowerCase().replaceAll(" ", "_"),
  label,
  hits: Array.from({ length: hits }, (_, n) => hit(`${label}-${n}`)),
  more: false,
  failed: false,
  ...over,
});

describe("what is asked", () => {
  it.each([
    ["road map", "road map"],
    ["  road \t\n map  ", "road map"],
    ["", ""],
    ["   ", ""],
    // The spelling stays as typed: the API matches it composed and decomposed.
    ["Cafe\u0301", "Cafe\u0301"],
  ])("%j is asked as %j", (typed, asked) => {
    expect(normalize(typed)).toBe(asked);
  });

  it.each([
    ["", false],
    ["a", false],
    ["a ", false],
    [" a", false],
    ["ab", true],
    ["a b", true],
    // One letter with its accent typed apart is one character, as a person counts it (and as the API does).
    ["e\u0301", false],
    ["e\u0301x", true],
    // A character outside the first plane is one character, not two.
    ["😀", false],
    ["😀😀", true],
    // Two characters in any script.
    ["計画", true],
    ["خط", true],
    // The composed form of this letter is two characters (U+0915 U+093C): the API counts that form.
    ["\u0958", true],
  ])("%j is long enough to ask: %s", (typed, askable) => {
    expect(isAskable(normalize(typed))).toBe(askable);
  });
});

describe("what an answer says in a line", () => {
  it.each([
    [[], "Nothing found."],
    [[group("Projects", 0)], "Nothing found."],
    [[group("Projects", 1)], "1 result."],
    [[group("Projects", 2), group("Notes", 1)], "3 results."],
    [
      [group("Projects", 5, { more: true }), group("Notes", 1)],
      "6 results. More matches in Projects than are shown. Type more to narrow the search.",
    ],
    [
      [group("Projects", 5, { more: true }), group("Knowledge base", 5, { more: true })],
      "10 results. More matches in Projects and Knowledge base than are shown. Type more to narrow the search.",
    ],
    [[group("Projects", 2), group("Notes", 0, { failed: true })], "2 results. Notes could not be searched."],
    // The kinds that answered found nothing, and one did not answer.
    [
      [group("Projects", 0), group("Notes", 0, { failed: true })],
      "Nothing found. Notes could not be searched.",
    ],
    // Nothing answered: "nothing found" would say more than is known.
    [
      [group("Projects", 0, { failed: true }), group("Notes", 0, { failed: true })],
      "Projects and Notes could not be searched.",
    ],
    [
      [
        group("Projects", 0, { failed: true }),
        group("Notes", 0, { failed: true }),
        group("Conversations", 0, { failed: true }),
      ],
      "Projects, Notes, and Conversations could not be searched.",
    ],
  ])("%#: %j", (groups, line) => {
    expect(summary(groups)).toBe(line);
  });

  it("never holds a title, a snippet or an id of a hit", () => {
    const line = summary([group("Projects", 2, { more: true }), group("Notes", 0, { failed: true })]);
    expect(line).not.toMatch(/Title|Projects-0/);
  });
});

describe("a path of this app (SEC-14)", () => {
  it.each(["/", "/dashboard", "/notes", "/a/b-c_d.e~f", "/dashboard?tab=1", "/dashboard#top", "/a%20b"])(
    "%j may be opened",
    (path) => {
      expect(isAppPath(path)).toBe(true);
    },
  );

  it.each([
    "",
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
    // What a browser makes of it names another host when it is read again.
    "/.//evil.example",
    "/x/..//evil.example",
  ])("%j is not offered", (path) => {
    expect(isAppPath(path)).toBe(false);
  });

  it("leaves out the hits that cannot be opened, and keeps the rest of the answer as it is", () => {
    const answered = [
      {
        ...group("Projects", 0, { more: true }),
        hits: [hit("1"), hit("2", "//evil.example"), hit("3", "/notes")],
      },
      group("Notes", 0, { failed: true }),
    ];
    const kept = openable(answered);
    expect(kept.map((g) => g.hits.map((h) => h.id))).toEqual([["1", "3"], []]);
    expect(kept.map(({ kind, label, more, failed }) => ({ kind, label, more, failed }))).toEqual(
      answered.map(({ kind, label, more, failed }) => ({ kind, label, more, failed })),
    );
  });
});
