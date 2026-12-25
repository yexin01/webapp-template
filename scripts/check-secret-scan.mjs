#!/usr/bin/env node
// SEC-05: the secret scanner must recognise the credentials this template itself uses.
//
// gitleaks' default rules know none of the formats that the template's integrations produce (a PostgreSQL URL
// with a password, a `whsec_` webhook signing secret, a Resend, PostHog or Supabase key), so .gitleaks.toml has a
// dedicated `template-*` rule for each. A rule that quietly stops matching, or a public key (PostHog `phc_`,
// Supabase `sb_publishable_`, Clerk `pk_test_`) or a fixture URL that starts to be flagged, must fail CI. This
// script is that check: it writes samples that it generates at run time (never committed, never printed in
// full), scans them with the repository's rules, and compares what the scanner flagged with what each sample
// must produce.
//
//   node scripts/check-secret-scan.mjs --self-test                  scan generated samples
//   node scripts/check-secret-scan.mjs --self-test --require        a missing scanner fails instead of skipping (CI)
//   node scripts/check-secret-scan.mjs --self-test --config <file>  use another rules file than .gitleaks.toml
//
// The scanner is, in this order:
//   1. $GITLEAKS_BIN, when set (an explicit choice: if it cannot run, that is an error, not a skip);
//   2. `gitleaks` on PATH;
//   3. the image pinned in scripts/git-hooks/pre-commit (GITLEAKS_IMAGE: one pin for the hook and this script),
//      when Docker answers and the image is already present. It runs with `--network none` and is never pulled.
// With none of them the run prints `SKIPPED: <reason>` and exits 0, or exits 1 under --require.
//
// Standard library only, and nothing newer than Node 20: the CI job that runs this installs no Node of its own.
import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "..");
const DEFAULT_CONFIG = path.join(root, ".gitleaks.toml");
const HOOK = path.join(here, "git-hooks", "pre-commit");

const DOCKER_MEMORY = "256m";
const SCAN_TIMEOUT_MS = 120_000;
const PROBE_TIMEOUT_MS = 30_000;

const BASE62 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
const BASE64URL = `${BASE62}-_`;
const HEX = "0123456789abcdef";

/** Shannon entropy in bits per character, as gitleaks computes it for a rule's `entropy` floor. */
export function entropy(text) {
  const counts = new Map();
  for (const character of text) counts.set(character, (counts.get(character) ?? 0) + 1);
  let bits = 0;
  for (const count of counts.values()) {
    const p = count / text.length;
    bits -= p * Math.log2(p);
  }
  return bits;
}

/** At most four characters of a value and its length: enough to tell samples apart, nothing of the secret. */
export function redact(value) {
  return `${value.slice(0, 4)}...(${value.length})`;
}

// A random 16-character password has an entropy at or under its rule's floor (3.0) about one time in ten
// thousand. A sample that is re-drawn until it clears the floor by this margin keeps the self-test from failing
// for no reason, and the rules from being proved against a draw that no rule could be expected to flag.
const ENTROPY_MARGIN = 0.3;
const MAX_DRAWS = 200;

/**
 * Random text from a byte source (crypto.randomBytes unless a test passes another). Rejection sampling keeps
 * every character equally likely.
 */
function createRandom(bytes) {
  const chars = (alphabet, length) => {
    const limit = 256 - (256 % alphabet.length);
    let out = "";
    for (let round = 0; out.length < length; round += 1) {
      if (round > 1000) throw new Error("the byte source returned too few usable bytes");
      for (const byte of bytes(length * 2 + 16)) {
        if (byte >= limit) continue;
        out += alphabet[byte % alphabet.length];
        if (out.length === length) break;
      }
    }
    return out;
  };
  return { chars, bytes };
}

/** A value whose rule measures all of it. */
const token = (value) => ({ value, secret: value });

/**
 * One credential format. `rule` is the rule that must flag a secret (the default rule's id for the formats that
 * one already covers); a format without `rule` is public or a fixture, and nothing may flag it. `floor` copies
 * the rule's `entropy` in .gitleaks.toml (a test keeps the two equal); `make` returns the value and, as
 * `secret`, the part the rule measures. A quiet format `near` a rule stands just outside it (one character too
 * short, or a character the rule refuses) and clears that rule's entropy floor, so that only the rule's bounds keep
 * it quiet: a rule loosened there fails the self-test. Its `secret` is what a loosened rule would measure.
 */
const FORMATS = [
  {
    id: "postgres-url-24",
    label: "PostgreSQL URL, random 24-character password",
    env: "DATABASE_URL",
    rule: "template-postgres-url-password",
    floor: 3.0,
    make: (r) => {
      const password = r.chars(BASE62, 24);
      return { value: `postgresql://app_user:${password}@db.internal.example:5432/app`, secret: password };
    },
  },
  {
    id: "postgres-url-16-driver",
    label: "PostgreSQL URL with a driver, 16-character password",
    env: "MIGRATION_DATABASE_URL",
    rule: "template-postgres-url-password",
    floor: 3.0,
    make: (r) => {
      const password = r.chars(BASE62, 16);
      const url = `postgresql+psycopg://app_login.abcdefgh:${password}@pooler.internal.example:6543/postgres?sslmode=require`;
      return { value: url, secret: password };
    },
  },
  {
    id: "postgres-url-hex",
    label: "PostgreSQL URL, 32 hex characters (postgres://)",
    env: "DATABASE_URL",
    rule: "template-postgres-url-password",
    floor: 3.0,
    make: (r) => {
      const password = r.chars(HEX, 32);
      return { value: `postgres://svc:${password}@10.0.0.5:5432/app`, secret: password };
    },
  },
  {
    // What .env.example asks for: special characters of a password are percent-encoded.
    id: "postgres-url-encoded",
    label: "PostgreSQL URL, percent-encoded password",
    env: "DATABASE_URL",
    rule: "template-postgres-url-password",
    floor: 3.0,
    make: (r) => {
      const password = `${r.chars(BASE62, 10)}%40${r.chars(BASE62, 8)}%2F${r.chars(BASE62, 6)}`;
      return { value: `postgresql://app_user:${password}@db.internal.example:5432/app`, secret: password };
    },
  },
  {
    id: "postgres-url-upper-scheme",
    label: "PostgreSQL URL with an upper-case scheme (the rule ignores case)",
    env: "DATABASE_URL",
    rule: "template-postgres-url-password",
    floor: 3.0,
    make: (r) => {
      const password = r.chars(BASE62, 20);
      return { value: `POSTGRESQL://app_user:${password}@db.internal.example:5432/app`, secret: password };
    },
  },
  {
    id: "whsec-stripe",
    label: "Stripe webhook secret (whsec_, 32 letters and digits)",
    env: "STRIPE_WEBHOOK_SECRET",
    rule: "template-whsec-signing-secret",
    floor: 3.0,
    make: (r) => token(`whsec_${r.chars(BASE62, 32)}`),
  },
  {
    id: "whsec-stripe-cli",
    label: "Stripe CLI webhook secret (whsec_, 64 hex)",
    env: "STRIPE_WEBHOOK_SECRET",
    rule: "template-whsec-signing-secret",
    floor: 3.0,
    make: (r) => token(`whsec_${r.chars(HEX, 64)}`),
  },
  {
    id: "whsec-svix-24",
    label: "Svix/Clerk signing secret (whsec_, base64 of 24 bytes)",
    env: "CLERK_WEBHOOK_SIGNING_SECRET",
    rule: "template-whsec-signing-secret",
    floor: 3.0,
    make: (r) => token(`whsec_${base64With(r, 24, /[+/]/)}`),
  },
  {
    id: "whsec-svix-64",
    label: "Svix/Clerk signing secret (whsec_, base64 of 64 bytes)",
    env: "CLERK_WEBHOOK_SIGNING_SECRET",
    rule: "template-whsec-signing-secret",
    floor: 3.0,
    make: (r) => token(`whsec_${base64With(r, 64, /[+/]/)}`),
  },
  {
    id: "resend-id-secret",
    label: "Resend API key (re_ + 8 characters + _ + 24)",
    env: "RESEND_API_KEY",
    rule: "template-resend-api-key",
    floor: 3.5,
    make: (r) => token(`re_${r.chars(BASE62, 8)}_${r.chars(BASE62, 24)}`),
  },
  {
    id: "resend-long",
    label: "Resend API key (re_ + 32 characters)",
    env: "RESEND_API_KEY",
    rule: "template-resend-api-key",
    floor: 3.5,
    make: (r) => token(`re_${r.chars(BASE62, 32)}`),
  },
  {
    id: "posthog-personal",
    label: "PostHog personal API key (phx_)",
    env: "POSTHOG_PERSONAL_API_KEY",
    rule: "template-posthog-personal-api-key",
    floor: 3.5,
    make: (r) => token(`phx_${r.chars(BASE62, 43)}`),
  },
  {
    id: "posthog-project-secret",
    label: "PostHog project secret key (phs_)",
    env: "POSTHOG_PROJECT_SECRET_KEY",
    rule: "template-posthog-project-secret-key",
    floor: 3.5,
    make: (r) => token(`phs_${r.chars(BASE62, 43)}`),
  },
  {
    id: "supabase-secret",
    label: "Supabase secret key (sb_secret_)",
    env: "SUPABASE_SECRET_KEY",
    rule: "template-supabase-secret-key",
    floor: 3.5,
    make: (r) => token(`sb_secret_${r.chars(BASE64URL, 22)}_${r.chars(BASE62, 8)}`),
  },
  {
    id: "supabase-access-token",
    label: "Supabase personal access token (sbp_, 40 hex)",
    env: "SUPABASE_ACCESS_TOKEN",
    rule: "template-supabase-access-token",
    floor: 3.0,
    make: (r) => token(`sbp_${r.chars(HEX, 40)}`),
  },
  {
    id: "tvly-key",
    label: "API key with the tvly- prefix",
    env: "TVLY_API_KEY",
    rule: "template-tvly-api-key",
    floor: 3.5,
    make: (r) => token(`tvly-${r.chars(BASE62, 32)}`),
  },
  {
    id: "tvly-dev-key",
    label: "API key with the tvly-dev- prefix",
    env: "TVLY_API_KEY",
    rule: "template-tvly-api-key",
    floor: 3.5,
    make: (r) => token(`tvly-dev-${r.chars(BASE62, 32)}`),
  },
  {
    id: "fc-key",
    label: "API key with the fc- prefix (32 hex)",
    env: "FC_API_KEY",
    rule: "template-fc-api-key",
    floor: 3.0,
    make: (r) => token(`fc-${r.chars(HEX, 32)}`),
  },
  {
    // The app's own keys (.gitleaks.toml): the slug an initialized app has, "_apikey_", 49 letters and digits.
    id: "app-api-key",
    label: "a key of this app's API (<slug>_apikey_)",
    env: "PROGRAM_BEARER",
    rule: "template-app-api-key",
    floor: 3.5,
    make: (r) => token(`my-app_apikey_${r.chars(BASE62, 49)}`),
  },
  {
    // A default rule covers it: the control that shows the scan itself works.
    id: "stripe-sk-live",
    label: "Stripe secret key (sk_live_), a default rule",
    env: "STRIPE_SECRET_KEY",
    rule: "stripe-access-token",
    floor: 2,
    make: (r) => token(`sk_live_${r.chars(BASE62, 24)}`),
  },

  // Public keys and fixtures: nothing may flag these.
  {
    id: "posthog-project-token",
    label: "PostHog project token (phc_), public",
    env: "NEXT_PUBLIC_POSTHOG_KEY",
    make: (r) => ({ value: `phc_${r.chars(BASE62, 43)}` }),
  },
  {
    id: "supabase-publishable",
    label: "Supabase publishable key (sb_publishable_), public",
    env: "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY",
    make: (r) => ({ value: `sb_publishable_${r.chars(BASE64URL, 22)}_${r.chars(BASE62, 8)}` }),
  },
  {
    id: "clerk-publishable",
    label: "Clerk publishable key (pk_test_), public",
    env: "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY",
    make: (r) => {
      const frontendApi = `${r.chars("abcdefghijklmnopqrstuvwxyz", 10)}.clerk.accounts.dev$`;
      return { value: `pk_test_${Buffer.from(frontendApi).toString("base64").replace(/=+$/, "")}` };
    },
  },
  {
    // The local database's credentials. Not its port: init-template moves that, and its check fails on any file that
    // still holds the template's port.
    id: "postgres-local-default",
    label: "local default URL, postgres:postgres",
    env: "DATABASE_URL",
    make: () => ({ value: "postgresql://postgres:postgres@127.0.0.1:5432/app" }),
  },
  {
    id: "postgres-u-p",
    label: "fixture URL, u:p",
    env: "DATABASE_URL",
    make: () => ({ value: "postgresql://u:p@localhost/app" }),
  },
  {
    id: "postgres-unused",
    label: "fixture URL, unused:unused",
    env: "DATABASE_URL",
    make: () => ({ value: "postgresql://unused:unused@127.0.0.1:1/unused" }),
  },
  {
    id: "postgres-env-placeholder",
    label: "URL with a ${...} placeholder as the password",
    env: "DATABASE_URL",
    make: () => ({ value: "postgresql://app:${DB_PASSWORD}@db.internal.example:5432/app" }),
  },
  {
    id: "postgres-angle-placeholder",
    label: "URL with a <...> placeholder as the password",
    env: "DATABASE_URL",
    make: () => ({ value: "postgresql://app_login:<password>@db.internal.example:5432/app" }),
  },
  {
    id: "postgres-word-like",
    label: "URL with a long, word-like password",
    env: "DATABASE_URL",
    make: () => ({ value: "postgresql://app:passwordpasswordpassword@db.internal.example:5432/app" }),
  },
  {
    id: "postgres-short-random",
    label: "URL with a short random password (15 characters, one under the rule's 16)",
    env: "DATABASE_URL",
    near: "template-postgres-url-password",
    make: (r) => {
      const password = r.chars(BASE62, 15);
      return { value: `postgresql://app:${password}@db.internal.example:5432/app`, secret: password };
    },
  },
  {
    id: "postgres-angle-placeholder-long",
    label: "URL with a long <...> placeholder as the password",
    env: "DATABASE_URL",
    near: "template-postgres-url-password",
    make: () => ({
      value: "postgresql://app_login:<your-database-password-here>@db.internal.example:5432/app",
      secret: "<your-database-password-here>",
    }),
  },
  {
    id: "postgres-bracket-placeholder-long",
    label: "URL with a long [...] placeholder as the password, the form of Supabase's connection strings",
    env: "DATABASE_URL",
    near: "template-postgres-url-password",
    make: () => ({
      value: "postgresql://postgres:[YOUR-DATABASE-PASSWORD]@db.abcdefghijklmnopqrst.supabase.co:5432/postgres",
      secret: "[YOUR-DATABASE-PASSWORD]",
    }),
  },
  {
    id: "postgres-marked",
    label: "URL whose random password carries a marker (canary)",
    env: "DATABASE_URL",
    make: (r) => ({ value: `postgresql://app:canary${r.chars(BASE62, 20)}@db.internal.example:5432/app` }),
  },
  {
    id: "resend-identifier",
    label: "identifier re_render_all_components",
    env: "RENDER_FUNCTION",
    make: () => ({ value: "re_render_all_components" }),
  },
  {
    id: "resend-identifier-long",
    label: "identifier shaped like a Resend key, word-like",
    env: "RENDER_FUNCTION",
    make: () => ({ value: "re_translation_internationalization" }),
  },
  {
    id: "whsec-dummy",
    label: "whsec_ dummy of one repeated letter",
    env: "STRIPE_WEBHOOK_SECRET",
    make: () => ({ value: `whsec_${"a".repeat(40)}` }),
  },
  {
    id: "whsec-31",
    label: "whsec_ and 31 characters, one under the rule's 32",
    env: "WEBHOOK_LABEL",
    near: "template-whsec-signing-secret",
    make: (r) => token(`whsec_${r.chars(BASE62, 31)}`),
  },
  {
    id: "resend-secret-19",
    label: "re_, an id and 19 characters, one under the rule's 20",
    env: "RENDER_FUNCTION",
    near: "template-resend-api-key",
    make: (r) => token(`re_${r.chars(BASE62, 8)}_${r.chars(BASE62, 19)}`),
  },
  {
    id: "resend-inside-word",
    label: "identifier with re_ inside a word (where_...)",
    env: "RENDER_FUNCTION",
    near: "template-resend-api-key",
    // The secret is cut from the value: written out on its own, the rule would flag this file.
    make: () => {
      const value = "where_ThisIdentifierHasMoreThanThirtyLetters";
      return { value, secret: value.slice(value.indexOf("re_")) };
    },
  },
  {
    id: "posthog-personal-29",
    label: "phx_ and 29 characters, one under the rule's 30",
    env: "ANALYTICS_LABEL",
    near: "template-posthog-personal-api-key",
    make: (r) => token(`phx_${r.chars(BASE62, 29)}`),
  },
  {
    id: "posthog-project-secret-29",
    label: "phs_ and 29 characters, one under the rule's 30",
    env: "ANALYTICS_LABEL",
    near: "template-posthog-project-secret-key",
    make: (r) => token(`phs_${r.chars(BASE62, 29)}`),
  },
  {
    id: "supabase-secret-19",
    label: "sb_secret_ and 19 characters, one under the rule's 20",
    env: "SUPABASE_LABEL",
    near: "template-supabase-secret-key",
    make: (r) => token(`sb_secret_${r.chars(BASE64URL, 19)}`),
  },
  {
    id: "supabase-access-token-41",
    label: "sbp_ and 41 hex digits, one over the rule's 40",
    env: "SUPABASE_LABEL",
    near: "template-supabase-access-token",
    make: (r) => {
      const hex = r.chars(HEX, 41);
      return { value: `sbp_${hex}`, secret: `sbp_${hex.slice(0, 40)}` };
    },
  },
  {
    id: "tvly-23",
    label: "tvly- and 23 characters, one under the rule's 24",
    env: "SEARCH_LABEL",
    near: "template-tvly-api-key",
    make: (r) => token(`tvly-${r.chars(BASE62, 23)}`),
  },
  {
    id: "fc-31",
    label: "fc- and 31 hex digits, one under the rule's 32",
    env: "CRAWL_LABEL",
    near: "template-fc-api-key",
    make: (r) => token(`fc-${r.chars(HEX, 31)}`),
  },
  {
    id: "app-api-key-48",
    label: "a key of this app's API, one character short",
    env: "PROGRAM_LABEL",
    near: "template-app-api-key",
    make: (r) => token(`my-app_apikey_${r.chars(BASE62, 48)}`),
  },
  {
    // Code that checks a key's type may name this constant, and the generic rule flags it by its entropy.
    id: "rsa-public-key-header",
    label: "the fixed start of an RSA-2048 public key, public",
    env: "CLERK_JWT_KEY_PREFIX",
    make: () => ({ value: "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA" }),
  },
];

/** Base64 of `size` random bytes that contains a character matching `needed` (`+` or `/`, or padding). */
function base64With(r, size, needed) {
  for (let draw = 0; draw < MAX_DRAWS; draw += 1) {
    const text = Buffer.from(r.bytes(size)).toString("base64");
    if (needed.test(text) || text.endsWith("=")) return text;
  }
  throw new Error("could not draw a base64 secret with a '+', a '/' or padding");
}

/** How a credential appears in a repository: the template's own variable name, and neutral names in code. */
const SHAPES = [
  { id: "env", extension: "env", describe: (format) => `.env ${format.env}`, render: (value, format) => `${format.env}=${value}\n` },
  { id: "ts", extension: "ts", describe: () => "ts", render: (value) => `const x = "${value}";\n` },
  { id: "py", extension: "py", describe: () => "py", render: (value) => `x = "${value}"\n` },
  { id: "json", extension: "json", describe: () => "json", render: (value) => `${JSON.stringify({ v: value })}\n` },
];

const fileName = (format, shape) => `${format.id}.${shape.extension}`;

/** The rules that may flag a sample file: what a format of the table expects of the file named so. */
export function expectedRulesFor(file) {
  for (const format of FORMATS) {
    for (const shape of SHAPES) if (fileName(format, shape) === file) return format.rule ? [format.rule] : [];
  }
  return null;
}

/** Every rule id that some sample expects. */
export function expectedRuleIds() {
  return [...new Set(FORMATS.flatMap((format) => (format.rule ? [format.rule] : [])))].sort();
}

/** The entropy floor that each format copied from its rule, by rule id. */
export function formatFloors() {
  return Object.fromEntries(FORMATS.filter((format) => format.rule).map((format) => [format.rule, format.floor]));
}

/**
 * Samples for every format in every shape. Values come from `bytes` (crypto.randomBytes unless a test passes
 * another source) and are re-drawn until their entropy clears the floor of their rule, or of the rule they stand
 * near, with a margin.
 */
export function generateSamples({ bytes = randomBytes } = {}) {
  const random = createRandom(bytes);
  const floors = formatFloors();
  const samples = [];
  for (const format of FORMATS) {
    const floor = format.rule ? format.floor : format.near ? floors[format.near] : undefined;
    if (format.near && floor === undefined) throw new Error(`${format.id}: no secret sample has the rule ${format.near}`);
    let made;
    for (let draw = 0; ; draw += 1) {
      if (draw === MAX_DRAWS) throw new Error(`${format.id}: no sample cleared the entropy floor of ${floor}`);
      made = format.make(random);
      if (floor === undefined || entropy(made.secret) >= floor + ENTROPY_MARGIN) break;
    }
    for (const shape of SHAPES) {
      samples.push({
        id: format.id,
        label: format.label,
        shape: shape.describe(format),
        file: fileName(format, shape),
        content: shape.render(made.value, format),
        value: made.value,
        secret: made.secret ?? null,
        expect: format.rule ? [format.rule] : [],
        near: format.near ?? null,
      });
    }
  }
  return samples;
}

/** The JSON that `gitleaks ... --report-format json` writes: an array of findings. */
export function parseReport(text) {
  let findings;
  try {
    findings = JSON.parse(text);
  } catch (error) {
    throw new Error(`the scanner's report is not JSON (${error.message})`);
  }
  if (!Array.isArray(findings) || findings.some((f) => typeof f !== "object" || f === null || typeof f.RuleID !== "string" || typeof f.File !== "string")) {
    throw new Error("the scanner's report is not a list of findings with RuleID and File");
  }
  return findings;
}

/**
 * Compares the findings with the samples. A secret is flagged when one finding in its file carries a rule it
 * expects (other rules may flag it too, as the generic rule does for a `.env` line); a public sample is flagged
 * by any finding at all.
 */
export function checkReport(samples, findings) {
  const flagged = new Map();
  for (const finding of findings) {
    const name = path.basename(finding.File);
    if (!flagged.has(name)) flagged.set(name, new Set());
    flagged.get(name).add(finding.RuleID);
  }
  const rows = samples.map((sample) => {
    const found = [...(flagged.get(sample.file) ?? [])].sort();
    const ok = sample.expect.length ? sample.expect.some((rule) => found.includes(rule)) : found.length === 0;
    return { label: sample.label, shape: sample.shape, file: sample.file, value: redact(sample.value), expected: sample.expect, found, ok };
  });
  const failures = rows
    .filter((row) => !row.ok)
    .map((row) =>
      row.expected.length
        ? `${row.label} (${row.shape}): not flagged by ${row.expected.join(" or ")}; found ${row.found.join(", ") || "nothing"}`
        : `${row.label} (${row.shape}): public or fixture value, but flagged by ${row.found.join(", ")}`,
    );
  return { rows, failures };
}

/** The table of the run: one line per sample and shape. */
export function formatTable(rows) {
  const cells = [
    ["SAMPLE", "SHAPE", "VALUE", "EXPECTED", "FOUND", "RESULT"],
    ...rows.map((row) => [row.label, row.shape, row.value, row.expected.join(" | ") || "(nothing)", row.found.join(", ") || "-", row.ok ? "ok" : "FAIL"]),
  ];
  const widths = cells[0].map((_, column) => Math.max(...cells.map((line) => line[column].length)));
  return cells.map((line) => line.map((cell, column) => (column === line.length - 1 ? cell : cell.padEnd(widths[column]))).join("  ")).join("\n");
}

/** The image reference that the pre-commit hook pins: `name:tag@sha256:digest`. */
export function pinnedImage(hookText) {
  const match = /^GITLEAKS_IMAGE="([^"\s]+@sha256:[0-9a-f]{64})"/m.exec(hookText);
  if (!match) throw new Error("scripts/git-hooks/pre-commit has no GITLEAKS_IMAGE pinned by digest");
  return match[1];
}

function describeFailure(result) {
  if (result.error) return result.error.code === "ENOENT" ? "not found" : result.error.message;
  if (result.signal) return `killed by ${result.signal}`;
  return `exit ${result.status}`;
}

/**
 * Finds a scanner. Returns `{ kind: "bin", bin, label }`, `{ kind: "docker", image, label }`,
 * `{ error }` (an explicit GITLEAKS_BIN that cannot run) or `{ skip }` (nothing is available, and why).
 */
export function findScanner({ env = process.env, spawn = spawnSync, hook = HOOK } = {}) {
  const probe = (command, args) => spawn(command, args, { stdio: "ignore", timeout: PROBE_TIMEOUT_MS });
  const canScanDirectories = (bin) => {
    const result = probe(bin, ["dir", "--help"]);
    return result.error || result.status !== 0 ? describeFailure(result) : null;
  };

  if (env.GITLEAKS_BIN) {
    const problem = canScanDirectories(env.GITLEAKS_BIN);
    if (problem) return { error: `GITLEAKS_BIN is set to ${env.GITLEAKS_BIN}, and \`dir --help\` fails there (${problem})` };
    return { kind: "bin", bin: env.GITLEAKS_BIN, label: `GITLEAKS_BIN (${env.GITLEAKS_BIN})` };
  }

  const reasons = [];
  const problem = canScanDirectories("gitleaks");
  if (!problem) return { kind: "bin", bin: "gitleaks", label: "gitleaks on PATH" };
  reasons.push(problem === "not found" ? "gitleaks is not on PATH" : `the gitleaks on PATH cannot scan a directory (${problem}; 8.19 or newer has \`dir\`)`);

  const image = pinnedImage(readFileSync(hook, "utf8"));
  const docker = probe("docker", ["info"]);
  if (docker.error?.code === "ENOENT") reasons.push("Docker is not installed");
  else if (docker.error || docker.status !== 0) reasons.push("Docker is installed but not running");
  else if (probe("docker", ["image", "inspect", image]).status !== 0) {
    reasons.push(`the pinned image is not present locally (docker pull ${image}; this script never pulls)`);
  } else return { kind: "docker", image, label: `Docker image ${image}` };
  return { skip: reasons.join("; ") };
}

/**
 * The command that scans `samplesDir` with the rules in `config` and writes the report into `outDir`. For the
 * image: no network, never pulled, 256 MB, the samples and the rules mounted read-only, and nothing else.
 */
export function scanCommand(scanner, { samplesDir, config, outDir, user = [] }) {
  const flags = ["--report-format", "json", "--redact", "--no-banner", "--no-color", "--exit-code", "0", "--log-level", "error"];
  if (scanner.kind === "bin") {
    return { command: scanner.bin, args: ["dir", samplesDir, "--config", config, "--report-path", path.join(outDir, "report.json"), ...flags] };
  }
  // --mount, unlike -v, refuses a source that does not exist instead of creating a directory in its place.
  const mount = (source, target, readonly) => ["--mount", `type=bind,source=${source},target=${target}${readonly ? ",readonly" : ""}`];
  return {
    command: "docker",
    args: [
      ...["run", "--rm", "--network", "none", "--pull", "never", "--memory", DOCKER_MEMORY, ...user],
      ...mount(samplesDir, "/scan", true),
      ...mount(config, "/gitleaks.toml", true),
      ...mount(outDir, "/out", false),
      ...[scanner.image, "dir", "/scan", "--config", "/gitleaks.toml", "--report-path", "/out/report.json", ...flags],
    ],
  };
}

/** Runs the scanner on `samplesDir` and returns its findings. Throws unless the scanner ran and wrote a report. */
function scan(scanner, { samplesDir, config, workDir }) {
  const outDir = path.join(workDir, "out");
  mkdirSync(outDir);
  const user = typeof process.getuid === "function" ? ["--user", `${process.getuid()}:${process.getgid()}`] : [];
  const { command, args } = scanCommand(scanner, { samplesDir, config, outDir, user });
  // From the work directory, so that no .gitleaksignore or .gitleaks.toml of the repository joins the scan.
  const result = spawnSync(command, args, { cwd: workDir, encoding: "utf8", timeout: SCAN_TIMEOUT_MS });
  if (result.error || result.status !== 0) {
    const detail = `${result.stderr ?? ""}`.trim().slice(-2000);
    throw new Error(`the scanner failed (${describeFailure(result)})${detail ? `:\n${detail}` : ""}`);
  }
  const report = path.join(outDir, "report.json");
  if (!existsSync(report)) throw new Error("the scanner exited 0 but wrote no report");
  return parseReport(readFileSync(report, "utf8"));
}

/** Parses the command line. Throws a message for anything it does not know. */
export function parseArgs(argv) {
  const options = { selfTest: false, require: false, config: DEFAULT_CONFIG, help: false };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--self-test") options.selfTest = true;
    else if (arg === "--require") options.require = true;
    else if (arg === "-h" || arg === "--help") options.help = true;
    else if (arg === "--config" || arg.startsWith("--config=")) {
      const value = arg === "--config" ? argv[(index += 1)] : arg.slice("--config=".length);
      if (!value) throw new Error("--config needs a file");
      options.config = path.resolve(value);
    } else throw new Error(`unknown argument: ${arg}`);
  }
  return options;
}

const USAGE = `usage: node scripts/check-secret-scan.mjs --self-test [--require] [--config <file>]

  --self-test     scan generated samples of every credential the template uses, with the repository's rules
  --require       a missing scanner is a failure (exit 1) instead of SKIPPED (exit 0); CI passes it
  --config <file> the gitleaks rules to test (default: .gitleaks.toml at the repository root)

The scanner is $GITLEAKS_BIN, else gitleaks on PATH, else the image pinned in scripts/git-hooks/pre-commit.`;

/** Runs the self-test. Returns the exit status: 0 all hold (or skipped), 1 a mismatch, an error, or skipped under --require. */
export function selfTest(options, { env = process.env, out = console.log, err = console.error } = {}) {
  // On GitHub Actions a failure is also an annotation, as the step it replaces printed one.
  const fail = (message) => {
    err(`secret scan self-test: ${message}`);
    if (env.GITHUB_ACTIONS === "true") out(`::error::secret scan self-test: ${message.split("\n")[0]}`);
    return 1;
  };
  let scanner;
  try {
    scanner = findScanner({ env });
  } catch (error) {
    return fail(error.message);
  }
  if (scanner.error) return fail(scanner.error);
  if (scanner.skip) {
    out(`SKIPPED: ${scanner.skip}`);
    if (!options.require) return 0;
    return fail("--require is set, so a missing scanner is a failure: a clean scan would mean nothing.");
  }
  if (!existsSync(options.config) || !statSync(options.config).isFile()) return fail(`the rules file ${options.config} does not exist`);

  const workDir = mkdtempSync(path.join(realpathSync(tmpdir()), "secret-scan-"));
  try {
    const samplesDir = path.join(workDir, "samples");
    mkdirSync(samplesDir);
    const samples = generateSamples();
    for (const sample of samples) writeFileSync(path.join(samplesDir, sample.file), sample.content);
    const findings = scan(scanner, { samplesDir, config: realpathSync(options.config), workDir });
    const { rows, failures } = checkReport(samples, findings);

    out(`scanner: ${scanner.label}; rules: ${path.relative(process.cwd(), options.config) || options.config}`);
    out(formatTable(rows));
    const secrets = samples.filter((sample) => sample.expect.length).length;
    if (failures.length) return fail(`FAILED (${failures.length} of ${samples.length} samples):\n  - ${failures.join("\n  - ")}`);
    out(`\nsecret scan self-test passed: ${secrets} secret samples flagged by the rule expected for each, ${samples.length - secrets} public or fixture samples quiet.`);
    return 0;
  } catch (error) {
    return fail(error.message);
  } finally {
    try {
      rmSync(workDir, { recursive: true, force: true });
    } catch {
      // A temporary directory that cannot be removed is not a result of the check.
    }
  }
}

export function main(argv = process.argv.slice(2), env = process.env) {
  let options;
  try {
    options = parseArgs(argv);
  } catch (error) {
    console.error(`${error.message}\n\n${USAGE}`);
    return 2;
  }
  if (options.help || !options.selfTest) {
    (options.help ? console.log : console.error)(USAGE);
    return options.help ? 0 : 2;
  }
  return selfTest(options, { env });
}

/**
 * Whether node runs this file as its command. Both paths are resolved, since node resolves symbolic links in the
 * module's URL and not in argv: compared as given, a command started through a linked path would run nothing and
 * exit 0.
 */
function isCommand() {
  try {
    return Boolean(process.argv[1]) && realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url));
  } catch {
    return false;
  }
}

if (isCommand()) {
  process.exitCode = main();
}
