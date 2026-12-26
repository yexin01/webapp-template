/**
 * Values that identify an un-initialized copy of the template, and the record of
 * the integrations an initialized copy kept. Shared by init-template, its test,
 * and check-placeholders so they cannot drift.
 */
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import { PACKS, ownedBy, resolveSelection, sourceFiles } from "./packs.mjs";

export const ORIGINAL_NAME = "SaaS Template";
export const ORIGINAL_SLUG = "saas-template";
export const ORIGINAL_DB_PORT = "54329";

// The name lands verbatim in JSON, Python, TOML, TSX, and Markdown, and the
// API's OpenAPI generator escapes non-ASCII characters, so only printable
// ASCII that is inert in all of them is accepted. Spaces are single and
// between words, as init-template trims --name.
const SAFE_NAME = /^[A-Za-z0-9](?:[A-Za-z0-9.,()+!-]| (?! |$))*$/;
const SLUG = /^[a-z][a-z0-9-]{1,40}$/;
// A name or slug that contains the original would be renamed again on every re-run.
const ORIGINAL = /saas[ _-]?template/i;

/** A product name init-template accepts as --name. */
export function isValidName(value) {
  return typeof value === "string" && value.length <= 60 && SAFE_NAME.test(value) && !ORIGINAL.test(value);
}

/** A slug init-template accepts as --slug. */
export function isValidSlug(value) {
  return typeof value === "string" && SLUG.test(value) && !ORIGINAL.test(value);
}

/**
 * Ports the template's own servers use, so the local PostgreSQL port must not:
 * web, API, the performance server, and the e2e web and API servers
 * (apps/web/playwright.config.ts).
 */
export const TAKEN_PORTS = new Set(["3000", "8000", "8001", "3100", "8100"]);

// How a placeholder's value is checked (`isValid`), what init-template says it must be when it fails (`expected`),
// and whether a file already filled in holds that same value (`holds`), so that a re-run with another is refused.
const CONTACT = { isValid: isValidContact, expected: "an email address or an https URL", holds: holdsContact };
const OWNERS = {
  isValid: isValidCodeOwners,
  expected:
    "one or more owners separated by single spaces (up to 200 characters in all), each a GitHub user (@name, or @name_shortcode for an Enterprise Managed User), a team (@org/team-slug), or an email address",
  holds: holdsCodeOwners,
};

/**
 * Community contacts are adopter-owned (DEC-012, ADR-0002): the template
 * ships placeholders that init-template replaces. So are the code owners of
 * .github/CODEOWNERS (SEC-12). `example` is what the quick start's command gives: run as it is printed, it leaves a
 * contact that reaches nobody, which check:placeholders reports like the placeholder itself.
 */
export const PLACEHOLDERS = [
  { file: "SECURITY.md", token: "{{SECURITY_CONTACT}}", example: "security@your-product.example", option: "security-contact", ...CONTACT },
  { file: "CODE_OF_CONDUCT.md", token: "{{CONDUCT_CONTACT}}", example: "conduct@your-product.example", option: "conduct-contact", ...CONTACT },
  { file: ".github/CODEOWNERS", token: "{{CODE_OWNERS}}", example: "@your-org/your-team", option: "code-owners", ...OWNERS },
];
// pack:site:start

/**
 * The text of the public site (the `site` pack) that a renamed project has to write itself: the product's description,
 * the home page's sections and the two legal pages, whose placeholders all start with the same words, and the home
 * page's headline. Not options of init-template (PLACEHOLDERS above): no flag can write an app's legal pages.
 */
export const SITE_PLACEHOLDER_MARK = "[Placeholder:";
export const SITE_PLACEHOLDERS = [
  { file: "apps/web/src/features/site/product.ts", token: SITE_PLACEHOLDER_MARK },
  { file: "apps/web/src/features/site/landing-sections.tsx", token: SITE_PLACEHOLDER_MARK },
  { file: "apps/web/src/app/terms/page.tsx", token: SITE_PLACEHOLDER_MARK },
  { file: "apps/web/src/app/privacy/page.tsx", token: SITE_PLACEHOLDER_MARK },
  // The home page's own words are the core's, and no placeholder: they describe the template.
  {
    file: "apps/web/src/app/page.tsx",
    token: "Ship your SaaS on a secure foundation",
    note: "the headline, and the sentence under it, describe the template",
  },
];
/** The pages of the web app, each of which is read for the mark too, the ones added later included. */
export const SITE_PAGES = "apps/web/src/app";
// pack:site:end

const EMAIL = /^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$/;
const HTTPS_URL = /^https:\/\/[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+(:\d{1,5})?(\/[A-Za-z0-9._~%/#?=&+-]*)?$/;

/** A contact is an email address or an https URL, nothing that could inject Markdown or HTML. */
export function isValidContact(value) {
  return typeof value === "string" && value.length <= 200 && (EMAIL.test(value) || HTTPS_URL.test(value));
}

// GitHub's rules for a login (a user or an organization): letters, digits and single hyphens, none at either end,
// up to 39 characters. A user of an Enterprise Managed Users enterprise (EMU) has a login of that form, an underscore,
// and the enterprise's short code of 3 to 8 letters or digits (@mona-cat_octo), all within the 39 characters; the
// pattern also takes the enterprise's setup user, its short code and `_admin` (@octo_admin). An organization's name
// has no underscore; after the slash, a team's slug allows them.
const GITHUB_USER = /^@(?=[A-Za-z0-9_-]{1,39}$)[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*(?:_[A-Za-z0-9]{3,8})?$/;
const GITHUB_TEAM = /^@(?=[A-Za-z0-9-]{1,39}\/)[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\/[A-Za-z0-9_-]+$/;

/**
 * Code owners are one or more owners separated by single spaces, each a GitHub user (@name, or @name_shortcode for
 * an Enterprise Managed User), a team (@org/team-slug), or an email address. Nothing else reaches .github/CODEOWNERS,
 * where `#` starts a comment and a newline starts a rule.
 */
export function isValidCodeOwners(value) {
  return (
    typeof value === "string" &&
    value.length <= 200 &&
    value.split(" ").every((owner) => GITHUB_USER.test(owner) || GITHUB_TEAM.test(owner) || EMAIL.test(owner))
  );
}

/** Whether `text` holds the contact `value` whole, not as a part of a longer one (`**value**` in the template). */
export function holdsContact(text, value) {
  const escaped = value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`(?:^|[\\s*<(\\[])${escaped}(?=$|[\\s*>)\\]])`, "m").test(text);
}

/**
 * `text`, the contents of .github/CODEOWNERS, without the rules for the paths in `gone` (repository-relative, no
 * slashes at the ends) or for anything inside them. A paragraph (lines between blank lines) that has no rule left
 * loses its comment too; one that keeps a rule keeps its comment.
 */
export function dropCodeOwnersRules(text, gone) {
  const isRule = (line) => line.trim() !== "" && !line.trim().startsWith("#");
  const goes = (line) => {
    const target = line.trim().split(/\s+/)[0].replace(/^\/|\/$/g, "");
    return gone.some((path) => target === path || target.startsWith(`${path}/`));
  };
  // The paragraphs and the blank lines between them, alternately.
  const parts = text.split(/(\n\n+)/);
  let result = "";
  for (let i = 0; i < parts.length; i += 2) {
    const lines = parts[i].split("\n");
    const kept = lines.filter((line) => !(isRule(line) && goes(line)));
    if (kept.length < lines.length && !kept.some(isRule)) continue;
    result += (result ? parts[i - 1] : "") + kept.join("\n");
  }
  return text.endsWith("\n") && result && !result.endsWith("\n") ? `${result}\n` : result;
}

/** Whether a rule of .github/CODEOWNERS has exactly the owners `value`, in any order (GitHub ignores the order). */
export function holdsCodeOwners(text, value) {
  const owners = (list) => [...list].sort().join(" ");
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith("#"))
    .some((rule) => owners(rule.split(/\s+/).slice(1)) === owners(value.split(" ")));
}

/**
 * The template maintainers' own records. An adopter's copy drops them by default
 * (`--keep-template-material` keeps them): the DEC-001 deployment proof and the
 * integration notes, the factory (tools/factory and the plugin that installs it,
 * .claude-plugin: an adopter's project installs it by reference, with no copy),
 * and the files in the evidence folder, which describe runs of the template
 * itself. The adopter's evidence starts empty.
 */
export const TEMPLATE_ONLY_PATHS = ["proofs", "docs-notes", "tools/factory", ".claude-plugin"];
export const EVIDENCE_DIR = "dev-docs/evidence";

/** The specification stays as inherited reference; this marks the banner init-template adds to it. */
export const SPEC_FILE = "dev-docs/engineering-implementation-plan.md";
export const SPEC_BANNER_MARKER = "<!-- inherited-reference -->";
export const SPEC_BANNER = `> **Inherited reference.** This is the specification the template's code was built against, copied into this project when it was created. Requirement and decision IDs in the code and tests (for example \`ENV-02\`) refer to it. Its decision register (§3), phase plan (§18), status (§23), and links to evidence describe the template's own history: they do not block work in this project, and the evidence files were not copied. Record this project's decisions as ADRs in \`dev-docs/adr/\`.
${SPEC_BANNER_MARKER}`;

/** Prose that only makes sense in the template itself; an adopter's copy drops it, markers included. */
export const TEMPLATE_ONLY_BLOCK = /<!-- template-only:start -->[\s\S]*?<!-- template-only:end -->\n?/g;

/** Where init-template reads the adopter's versions of files that are the template's own. */
export const ADOPTER_TEMPLATES = "scripts/templates/adopter";

/**
 * The line of the adopter AGENTS.md that init-template replaces, on the first run, with the record of the
 * integrations kept (`selectionRecord`, put in place by `placeRecord`).
 */
export const RECORD_PLACEHOLDER = "<!-- integrations: written by pnpm init-template -->";
/**
 * The record is a region of the root AGENTS.md: from its machine-readable line `<!-- packs: <names> -->` (the packs
 * kept, comma-separated, or `none`) to the line `<!-- packs:end -->`. The footprint check lets the region name every
 * pack (scripts/check-packs.mjs). Neither line is a marker, or looks like one: `packs` is not `pack`.
 */
export const RECORD_END = "<!-- packs:end -->";
const RECORD_START = /^<!-- packs: (.*?) -->$/;
const RECORD_SECTION = "## Integrations in this app";

const describe = (name) => {
  const { job, provider } = PACKS.find((pack) => pack.name === name);
  return `${job} (${provider})`;
};

/** The lines of `text`, without their line endings. */
const linesOf = (text) => text.split("\n").map((line) => line.replace(/\r$/, ""));

/**
 * The record of a selection, for the copy's AGENTS.md: the machine-readable line, the tools kept and left out (job,
 * provider), where the template came from (`origin`, its clone's remote, and `commit`; null when unknown), how to
 * add a tool back and where to read how newer features come in, and the line that ends the record.
 */
export function selectionRecord({ keep, remove, origin, commit }) {
  const tools = (names) => (names.length ? names.map(describe).join("; ") : "none");
  const source = `${origin ? `\`${origin}\`` : "the template repository"}${commit ? ` at commit \`${commit}\`` : ""}`;
  return [
    `<!-- packs: ${keep.join(",") || "none"} -->`,
    "",
    `This app was created with \`pnpm init-template\` from ${source}. Its optional integrations:`,
    "",
    `- Included: ${tools(keep)}.`,
    `- Left out: ${tools(remove)}.`,
    "",
    `To add a tool back, copy its manifest entry in \`scripts/lib/packs.mjs\`, the files it owns and its marked regions (the \`pack:<name>\` comments) from ${commit ? "that commit" : "the template"}, give its migrations later numbers than yours, then run \`pnpm verify\`. A feature newer than this app, and the template's later fixes, come in together with everything else that changed in the template: in a clone of the template, read "Take a feature" in \`docs/features/README.md\`.`,
    "",
    RECORD_END,
  ].join("\n");
}

/**
 * The record regions of `text` (an AGENTS.md), as 0-based line ranges with both ends included: a line
 * `<!-- packs: <names> -->` to the next line `<!-- packs:end -->`. A start without an end is no region.
 * @returns {Array<[number, number]>}
 */
export function recordRegions(text) {
  const regions = [];
  let start = -1;
  linesOf(text).forEach((line, index) => {
    if (start < 0) {
      if (RECORD_START.test(line)) start = index;
    } else if (line === RECORD_END) {
      regions.push([start, index]);
      start = -1;
    }
  });
  return regions;
}

/**
 * The packs that the first record of `text` (an AGENTS.md) keeps, in lower case as written (`none` keeps none), or null
 * when the text holds no record (`recordRegions`: a start line without its end line is none).
 * @returns {string[] | null}
 */
export function recordedPacks(text) {
  const [region] = recordRegions(text);
  if (!region) return null;
  const names = RECORD_START.exec(linesOf(text)[region[0]])[1];
  return names.split(",").map((name) => name.trim().toLowerCase()).filter((name) => name && name !== "none");
}

/**
 * `text` (an AGENTS.md) with `record` in place, in the file's own line endings: instead of the adopter template's
 * placeholder, else instead of an earlier record (a run that stopped part-way and is repeated), else appended in a
 * section of its own (the template's own AGENTS.md, kept by --keep-template-material).
 */
export function placeRecord(text, record) {
  const eol = text.includes("\r\n") ? "\r\n" : "\n";
  const recordText = record.replaceAll("\n", eol);
  if (text.includes(RECORD_PLACEHOLDER)) return text.replace(RECORD_PLACEHOLDER, () => recordText);
  const [region] = recordRegions(text);
  if (region) {
    const lines = text.split("\n");
    const [first, last] = region;
    return [...lines.slice(0, first), recordText + (lines[last].endsWith("\r") ? "\r" : ""), ...lines.slice(last + 1)].join("\n");
  }
  return `${text.replace(/(?:\r?\n)+$/, "")}${eol}${eol}${RECORD_SECTION}${eol}${eol}${recordText}${eol}`;
}

/**
 * The integrations the copy at `root` has (`keep`, pack names): its AGENTS.md record when there is one (`recorded`),
 * else what its files show, for a copy without a record (initialized before the record existed, or by a
 * --keep-template-material run that removed nothing): a pack is kept while any path it owns exists, and a pack that
 * owns no path yet counts as kept.
 * @returns {{ keep: string[], recorded: boolean }}
 */
export function currentSelection(root) {
  const publicNames = resolveSelection(undefined).keep;
  const agents = path.join(root, "AGENTS.md");
  const text = existsSync(agents) ? readFileSync(agents, "utf8") : "";
  const line = linesOf(text).map((each) => RECORD_START.exec(each)?.[1]).find((names) => names !== undefined);
  if (line !== undefined) {
    // In manifest order; `none`, and a name the manifest does not know (an edit by hand), keep nothing.
    const names = line.split(",").map((name) => name.trim().toLowerCase());
    return { keep: publicNames.filter((name) => names.includes(name)), recorded: true };
  }
  let files;
  const exists = (entry) =>
    entry.includes("*") ? (files ??= sourceFiles(root)).some((rel) => ownedBy(rel, [entry])) : existsSync(path.join(root, entry));
  const keep = publicNames.filter((name) => {
    const { owns } = PACKS.find((pack) => pack.name === name);
    return owns.length === 0 || owns.some(exists);
  });
  return { keep, recorded: false };
}
