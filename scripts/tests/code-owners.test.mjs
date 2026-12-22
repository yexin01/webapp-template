import assert from "node:assert/strict";
import test from "node:test";

import { dropCodeOwnersRules } from "../lib/template.mjs";

const FILE = [
  "# Header, then a blank line.",
  "",
  "# Migrations.",
  "/supabase/migrations/ @o",
  "",
  "# CI and scripts: one comment for two rules.",
  "/.github/ @o",
  "/scripts/ @o",
  "",
  "# The factory: a comment of its own.",
  "# It takes two lines.",
  "/tools/factory/ @o",
  "",
  "# The plugin.",
  "/.claude-plugin/ @o",
  "",
  "/apps/api/uv.lock @o",
  "",
].join("\n");

test("the rules of removed paths go, with the comment that only they had", () => {
  assert.equal(
    dropCodeOwnersRules(FILE, ["tools/factory", ".claude-plugin"]),
    [
      "# Header, then a blank line.",
      "",
      "# Migrations.",
      "/supabase/migrations/ @o",
      "",
      "# CI and scripts: one comment for two rules.",
      "/.github/ @o",
      "/scripts/ @o",
      "",
      "/apps/api/uv.lock @o",
      "",
    ].join("\n"),
  );
});

test("a comment shared with a rule that stays stays, and so does every rule of a path that is kept", () => {
  assert.equal(
    dropCodeOwnersRules(FILE, ["scripts"]).split("\n").filter((line) => line.startsWith("/")).join(" "),
    "/supabase/migrations/ @o /.github/ @o /tools/factory/ @o /.claude-plugin/ @o /apps/api/uv.lock @o",
  );
  assert.ok(dropCodeOwnersRules(FILE, ["scripts"]).includes("# CI and scripts: one comment for two rules.\n/.github/ @o\n\n"));
  assert.equal(dropCodeOwnersRules(FILE, []), FILE);
  // A path that only starts like a removed one is another path; a removed folder takes the rules inside it.
  assert.ok(dropCodeOwnersRules(FILE, ["tools/fact"]).includes("/tools/factory/ @o"));
  assert.ok(!dropCodeOwnersRules(FILE, ["tools"]).includes("/tools/factory/ @o"));
  assert.equal(dropCodeOwnersRules("/tools/factory-extra/ @o\n", ["tools/factory"]), "/tools/factory-extra/ @o\n");
});

test("a rule matches a removed path with or without its slashes, and one inside a removed folder goes too", () => {
  const rules = (text, gone) => dropCodeOwnersRules(text, gone);
  assert.equal(rules("/old @o\n", ["old"]), "");
  assert.equal(rules("old/ @o\n", ["old"]), "");
  assert.equal(rules("/old/inner/ @o\n", ["old"]), "");
  assert.equal(rules("/older/ @o\n", ["old"]), "/older/ @o\n");
  assert.equal(rules("*.md @o\n", ["old"]), "*.md @o\n");
});
