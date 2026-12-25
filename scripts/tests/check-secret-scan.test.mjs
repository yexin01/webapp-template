import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

import {
  checkReport,
  entropy,
  expectedRuleIds,
  expectedRulesFor,
  findScanner,
  formatFloors,
  formatTable,
  generateSamples,
  parseArgs,
  parseReport,
  pinnedImage,
  redact,
  scanCommand,
} from "../check-secret-scan.mjs";

// Evidence label: mocked. No test here runs gitleaks: a stub scanner stands in, and the real one is run by the
// `secrets` job of CI (`node scripts/check-secret-scan.mjs --self-test --require`) and by anyone who has it.
const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const script = path.join(repo, "scripts", "check-secret-scan.mjs");
const config = path.join(repo, ".gitleaks.toml");
const hook = path.join(repo, "scripts", "git-hooks", "pre-commit");

// The fixtures that are the same on every run: the URLs and identifiers that must stay quiet. They may appear
// in a label; every other value is random, and is never printed.
const CONSTANT = new Set([
  "postgres-local-default",
  "postgres-u-p",
  "postgres-unused",
  "postgres-env-placeholder",
  "postgres-angle-placeholder",
  "postgres-angle-placeholder-long",
  "postgres-bracket-placeholder-long",
  "postgres-word-like",
  "resend-identifier",
  "resend-identifier-long",
  "resend-inside-word",
  "whsec-dummy",
  "rsa-public-key-header",
]);
const constantValues = () => new Set(generateSamples().filter((sample) => CONSTANT.has(sample.id)).map((sample) => sample.value));

const finding = (file, rule) => ({
  RuleID: rule,
  Description: "stub",
  StartLine: 1,
  EndLine: 1,
  Match: "REDACTED",
  Secret: "REDACTED",
  File: `/scan/${file}`,
  Fingerprint: `${file}:${rule}:1`,
});
/** The report of a scanner that flags every secret by the rule expected for it, and nothing else. */
const completeReport = (samples) => samples.flatMap((sample) => sample.expect.map((rule) => finding(sample.file, rule)));
const withoutFile = (findings, file) => findings.filter((f) => path.basename(f.File) !== file);

// -- the rules file ---------------------------------------------------------------------------------------------

const toml = readFileSync(config, "utf8");
const rules = toml
  .split(/^\[\[rules\]\]$/m)
  .slice(1)
  .map((block) => ({
    id: /^id = "([^"]+)"$/m.exec(block)?.[1],
    description: /^description = "(.+)"$/m.exec(block)?.[1],
    keywords: /^keywords = \[(.+)\]$/m.exec(block)?.[1],
    secretGroup: /^secretGroup = (\d+)$/m.exec(block)?.[1],
    entropy: /^entropy = ([\d.]+)$/m.exec(block)?.[1],
    regex: /^regex = '''(.+)'''$/m.exec(block)?.[1],
  }));
const globalAllowlist = toml.slice(toml.indexOf("[allowlist]"), toml.indexOf("[[rules]]"));

/** A regular expression of the rules file, read as JavaScript: only the leading (?i) differs. */
const toJavaScript = (source) => (source.startsWith("(?i)") ? new RegExp(source.slice(4), "i") : new RegExp(source));
const allowRegexes = [.../^regexes = \[\n([\s\S]*?)^\]/m.exec(globalAllowlist)[1].matchAll(/^ {2}'''(.+)''',$/gm)].map((match) => toJavaScript(match[1]));

test("the rules file keeps the default rules and adds one rule for each credential that the samples cover", () => {
  assert.match(toml, /^\[extend\]\nuseDefault = true$/m);
  const ids = rules.map((rule) => rule.id);
  assert.equal(new Set(ids).size, ids.length, "a rule id is used twice");
  assert.deepEqual(
    ids.filter((id) => id.startsWith("template-")).sort(),
    expectedRuleIds().filter((id) => id.startsWith("template-")),
    "every template-* rule needs a sample in scripts/check-secret-scan.mjs, and every sample a rule",
  );
  assert.deepEqual(
    expectedRuleIds().filter((id) => !id.startsWith("template-")),
    ["stripe-access-token"],
    "the only expectation of a default rule is the control",
  );
});

test("every template rule has a description, keywords for gitleaks' prefilter, a secret group and an entropy floor that its samples copy", () => {
  const floors = formatFloors();
  for (const rule of rules.filter((r) => r.id.startsWith("template-"))) {
    assert.ok(rule.description && rule.description.length > 20, `${rule.id}: description`);
    assert.ok(rule.keywords && /^"[^"]+"(, "[^"]+")*$/.test(rule.keywords), `${rule.id}: keywords`);
    assert.equal(rule.secretGroup, "1", `${rule.id}: secretGroup`);
    assert.ok(rule.regex, `${rule.id}: regex`);
    assert.equal(Number(rule.entropy), floors[rule.id], `${rule.id}: the entropy floor of the rule and of its samples (FORMATS in scripts/check-secret-scan.mjs) differ`);
  }
});

test("the allowlist stays narrow: no path exemptions but .gitleaksignore, and the public keys are listed by exact shape", () => {
  const paths = /^paths = \[\n([\s\S]*?)^\]/m.exec(globalAllowlist)[1];
  assert.deepEqual([...paths.matchAll(/'''(.+)'''/g)].map((match) => match[1]), ["(^|/)\\.gitleaksignore$"]);
  for (const exact of ["^phc_[A-Za-z0-9]+$", "^sb_publishable_[A-Za-z0-9_-]+$", "^pk_(?:test|live)_[A-Za-z0-9+/=]+$", "^MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA$"]) {
    assert.ok(allowRegexes.some((regex) => regex.source === exact), `${exact} is not in the allowlist`);
  }
});

// A rough model of gitleaks for the template-* rules only (keyword prefilter, regex, secret group, entropy floor,
// allowlist on the secret), so that `pnpm test:scripts` catches a broken regex without a scanner. The real scan is
// the authority: the self-test of CI.
function modelFlags(sample) {
  const flagged = [];
  for (const rule of rules.filter((r) => r.id.startsWith("template-"))) {
    const keywords = [...rule.keywords.matchAll(/"([^"]+)"/g)].map((match) => match[1]);
    if (!keywords.some((keyword) => sample.content.toLowerCase().includes(keyword))) continue;
    const regex = toJavaScript(rule.regex);
    const global = new RegExp(regex.source, `g${regex.flags}`);
    for (const match of sample.content.matchAll(global)) {
      const secret = match[Number(rule.secretGroup)];
      if (secret === undefined || entropy(secret) <= Number(rule.entropy)) continue;
      if (allowRegexes.some((allowed) => allowed.test(secret))) continue;
      flagged.push(rule.id);
    }
  }
  return flagged;
}

test("read as JavaScript, the regexes of the template rules match the secret samples and not the public ones (a model, not gitleaks)", () => {
  for (let run = 0; run < 25; run += 1) {
    for (const sample of generateSamples()) {
      const flagged = modelFlags(sample);
      if (sample.expect[0]?.startsWith("template-")) assert.ok(flagged.includes(sample.expect[0]), `${sample.label} (${sample.shape}) is not matched by ${sample.expect[0]}`);
      else if (!sample.expect.length) assert.deepEqual(flagged, [], `${sample.label} (${sample.shape}) should stay quiet`);
    }
  }
});

// -- the samples ----------------------------------------------------------------------------------------------

test("every format is written in the four shapes, with the template's variable names in .env and neutral names in code", () => {
  const samples = generateSamples();
  assert.equal(new Set(samples.map((sample) => sample.file)).size, samples.length, "file names must be unique");
  assert.deepEqual([...new Set(samples.map((sample) => sample.file.split(".").pop()))].sort(), ["env", "json", "py", "ts"]);
  const byId = (id, extension) => samples.find((sample) => sample.file === `${id}.${extension}`);
  assert.match(byId("postgres-url-24", "env").content, /^DATABASE_URL=postgresql:\/\/app_user:[A-Za-z0-9]{24}@db\.internal\.example:5432\/app\n$/);
  assert.match(byId("postgres-url-24", "ts").content, /^const x = "postgresql:\/\/.+";\n$/);
  assert.match(byId("postgres-url-24", "py").content, /^x = "postgresql:\/\/.+"\n$/);
  assert.deepEqual(Object.keys(JSON.parse(byId("postgres-url-24", "json").content)), ["v"]);
  const names = Object.fromEntries(samples.filter((sample) => sample.file.endsWith(".env")).map((sample) => [sample.id, sample.content.split("=")[0]]));
  for (const [id, name] of [
    ["postgres-url-24", "DATABASE_URL"],
    ["whsec-stripe", "STRIPE_WEBHOOK_SECRET"],
    ["whsec-svix-24", "CLERK_WEBHOOK_SIGNING_SECRET"],
    ["resend-long", "RESEND_API_KEY"],
    ["posthog-personal", "POSTHOG_PERSONAL_API_KEY"],
    ["supabase-secret", "SUPABASE_SECRET_KEY"],
    ["supabase-access-token", "SUPABASE_ACCESS_TOKEN"],
    ["posthog-project-token", "NEXT_PUBLIC_POSTHOG_KEY"],
  ]) {
    assert.equal(names[id], name);
  }
});

test("each secret sample has the format of its provider, and each public one is public", () => {
  const value = (samples, id) => samples.find((sample) => sample.id === id).value;
  const samples = generateSamples();
  assert.match(value(samples, "postgres-url-hex"), /^postgres:\/\/svc:[0-9a-f]{32}@/);
  assert.match(value(samples, "postgres-url-16-driver"), /^postgresql\+psycopg:\/\/[^:]+:[A-Za-z0-9]{16}@/);
  assert.match(value(samples, "postgres-url-encoded"), /^postgresql:\/\/app_user:[A-Za-z0-9]{10}%40[A-Za-z0-9]{8}%2F[A-Za-z0-9]{6}@/);
  assert.match(value(samples, "whsec-stripe"), /^whsec_[A-Za-z0-9]{32}$/);
  assert.match(value(samples, "whsec-stripe-cli"), /^whsec_[0-9a-f]{64}$/);
  assert.match(value(samples, "whsec-svix-24"), /^whsec_[A-Za-z0-9+/]{32}$/);
  assert.match(value(samples, "whsec-svix-24"), /[+/]/, "the Svix sample must hold a base64 character that is not a letter or a digit");
  assert.match(value(samples, "whsec-svix-64"), /^whsec_[A-Za-z0-9+/]{86}==$/);
  assert.match(value(samples, "resend-id-secret"), /^re_[A-Za-z0-9]{8}_[A-Za-z0-9]{24}$/);
  assert.match(value(samples, "resend-long"), /^re_[A-Za-z0-9]{32}$/);
  assert.match(value(samples, "posthog-personal"), /^phx_[A-Za-z0-9]{43}$/);
  assert.match(value(samples, "posthog-project-secret"), /^phs_[A-Za-z0-9]{43}$/);
  assert.match(value(samples, "supabase-secret"), /^sb_secret_[A-Za-z0-9_-]{22}_[A-Za-z0-9]{8}$/);
  assert.match(value(samples, "supabase-access-token"), /^sbp_[0-9a-f]{40}$/);
  assert.match(value(samples, "stripe-sk-live"), /^sk_live_[A-Za-z0-9]{24}$/);
  assert.match(value(samples, "tvly-key"), /^tvly-[A-Za-z0-9]{32}$/);
  assert.match(value(samples, "tvly-dev-key"), /^tvly-dev-[A-Za-z0-9]{32}$/);
  assert.match(value(samples, "fc-key"), /^fc-[0-9a-f]{32}$/);
  assert.match(value(samples, "tvly-23"), /^tvly-[A-Za-z0-9]{23}$/);
  assert.match(value(samples, "fc-31"), /^fc-[0-9a-f]{31}$/);
  assert.match(value(samples, "postgres-url-upper-scheme"), /^POSTGRESQL:\/\/app_user:[A-Za-z0-9]{20}@/);
  // Just outside a rule: one character short, or one too many.
  assert.match(value(samples, "postgres-short-random"), /^postgresql:\/\/app:[A-Za-z0-9]{15}@/);
  assert.match(value(samples, "whsec-31"), /^whsec_[A-Za-z0-9]{31}$/);
  assert.match(value(samples, "resend-secret-19"), /^re_[A-Za-z0-9]{8}_[A-Za-z0-9]{19}$/);
  assert.match(value(samples, "posthog-personal-29"), /^phx_[A-Za-z0-9]{29}$/);
  assert.match(value(samples, "posthog-project-secret-29"), /^phs_[A-Za-z0-9]{29}$/);
  assert.match(value(samples, "supabase-secret-19"), /^sb_secret_[A-Za-z0-9_-]{19}$/);
  assert.match(value(samples, "supabase-access-token-41"), /^sbp_[0-9a-f]{41}$/);
  assert.match(value(samples, "posthog-project-token"), /^phc_[A-Za-z0-9]{43}$/);
  assert.match(value(samples, "supabase-publishable"), /^sb_publishable_[A-Za-z0-9_-]{22}_[A-Za-z0-9]{8}$/);
  assert.match(value(samples, "clerk-publishable"), /^pk_test_[A-Za-z0-9+/]+$/);
  assert.equal(value(samples, "postgres-local-default"), "postgresql://postgres:postgres@127.0.0.1:5432/app");
  assert.equal(value(samples, "postgres-u-p"), "postgresql://u:p@localhost/app");
  assert.equal(value(samples, "resend-identifier"), "re_render_all_components");
  assert.deepEqual(expectedRulesFor("posthog-project-token.env"), []);
  assert.deepEqual(expectedRulesFor("resend-long.json"), ["template-resend-api-key"]);
  assert.equal(expectedRulesFor("no-such-sample.env"), null);
});

test("the secrets are generated at run time: two runs share no random value, and none is in a source file", () => {
  const first = generateSamples();
  const second = generateSamples();
  for (const [index, sample] of first.entries()) {
    assert.equal(sample.value === second[index].value, CONSTANT.has(sample.id), `${sample.label}: ${CONSTANT.has(sample.id) ? "a fixture changed" : "not random"}`);
  }
  const sources = [readFileSync(script, "utf8"), readFileSync(fileURLToPath(import.meta.url), "utf8")].join("\n");
  for (const sample of first.filter((s) => !CONSTANT.has(s.id))) assert.ok(!sources.includes(sample.value), `${sample.label} appears in a source file`);
});

test("a secret sample, and a quiet one near a rule, always clears that rule's entropy floor by a margin, so that the self-test cannot flake or pass for the wrong reason", () => {
  const floors = formatFloors();
  for (let run = 0; run < 400; run += 1) {
    for (const sample of generateSamples()) {
      const rule = sample.expect[0] ?? sample.near;
      if (!rule) continue;
      assert.ok(entropy(sample.secret) >= floors[rule] + 0.25, `${sample.label}: entropy ${entropy(sample.secret)} is too close to the floor of ${rule}`);
    }
  }
});

test("a byte source that gives nothing random fails loudly instead of looping or passing", () => {
  assert.throws(() => generateSamples({ bytes: (size) => Buffer.alloc(size) }), /no sample cleared the entropy floor/);
  assert.throws(() => generateSamples({ bytes: (size) => Buffer.alloc(size, 255) }), /too few usable bytes/);
});

test("a value is shown as at most its first four characters and its length", () => {
  assert.equal(redact("whsec_0123456789"), "whse...(16)");
  assert.equal(redact("ab"), "ab...(2)");
  for (const sample of generateSamples()) assert.match(redact(sample.value), /^.{1,4}\.\.\.\(\d+\)$/s);
});

// -- the check of a report --------------------------------------------------------------------------------------

test("a complete report passes", () => {
  const samples = generateSamples();
  const { rows, failures } = checkReport(samples, completeReport(samples));
  assert.deepEqual(failures, []);
  assert.equal(rows.length, samples.length);
  assert.ok(rows.every((row) => row.ok));
});

test("a report that misses one expected finding fails, and names the sample, the shape and the rule", () => {
  const samples = generateSamples();
  const missed = samples.find((sample) => sample.id === "resend-id-secret" && sample.file.endsWith(".ts"));
  const { failures } = checkReport(samples, withoutFile(completeReport(samples), missed.file));
  assert.equal(failures.length, 1);
  assert.match(failures[0], /Resend API key \(re_ \+ 8 characters \+ _ \+ 24\) \(ts\)/);
  assert.match(failures[0], /template-resend-api-key/);
  assert.match(failures[0], /found nothing/);
});

test("a rule other than the expected one does not stand in for it: the generic rule must not mask a missing dedicated rule", () => {
  const samples = generateSamples();
  const sample = samples.find((s) => s.id === "whsec-svix-24" && s.file.endsWith(".env"));
  const report = [...withoutFile(completeReport(samples), sample.file), finding(sample.file, "generic-api-key")];
  const { failures } = checkReport(samples, report);
  assert.equal(failures.length, 1);
  assert.match(failures[0], /not flagged by template-whsec-signing-secret; found generic-api-key/);
});

test("a second rule that also flags a secret does no harm", () => {
  const samples = generateSamples();
  const sample = samples.find((s) => s.id === "resend-long" && s.file.endsWith(".env"));
  const { failures } = checkReport(samples, [...completeReport(samples), finding(sample.file, "generic-api-key")]);
  assert.deepEqual(failures, []);
});

test("a report that flags a public sample or a fixture fails, and names it", () => {
  const samples = generateSamples();
  for (const [id, label] of [
    ["posthog-project-token", /PostHog project token \(phc_\), public \(\.env NEXT_PUBLIC_POSTHOG_KEY\)/],
    ["postgres-u-p", /fixture URL, u:p/],
    ["postgres-short-random", /short random password/],
  ]) {
    const sample = samples.find((s) => s.id === id && s.file.endsWith(".env"));
    const { failures } = checkReport(samples, [...completeReport(samples), finding(sample.file, "generic-api-key")]);
    assert.equal(failures.length, 1, id);
    assert.match(failures[0], label);
    assert.match(failures[0], /flagged by generic-api-key/);
  }
});

test("the report matches findings to samples by file name, wherever the scanner saw the directory", () => {
  const samples = generateSamples();
  const report = completeReport(samples).map((f) => ({ ...f, File: `/some/other/mount/${path.basename(f.File)}` }));
  assert.deepEqual(checkReport(samples, report).failures, []);
});

test("the table and the failures show a redacted prefix, never a value", () => {
  const samples = generateSamples();
  const { rows, failures } = checkReport(samples, []);
  const text = `${formatTable(rows)}\n${failures.join("\n")}`;
  const constants = constantValues();
  for (const sample of samples.filter((s) => !constants.has(s.value))) assert.ok(!text.includes(sample.value), `${sample.label} is printed in full`);
  assert.match(text, /^SAMPLE +SHAPE +VALUE +EXPECTED +FOUND +RESULT$/m);
  assert.match(text, /whse\.\.\.\(38\)/);
  assert.match(text, /FAIL$/m);
});

test("a scanner's report must be a list of findings", () => {
  assert.deepEqual(parseReport("[]"), []);
  assert.equal(parseReport(JSON.stringify([finding("a.env", "r")])).length, 1);
  assert.throws(() => parseReport("not json"), /not JSON/);
  assert.throws(() => parseReport("{}"), /not a list of findings/);
  assert.throws(() => parseReport('[{"File":"a"}]'), /not a list of findings/);
});

test("the command line", () => {
  assert.deepEqual({ ...parseArgs(["--self-test", "--require"]), config: undefined }, { selfTest: true, require: true, config: undefined, help: false });
  assert.equal(parseArgs(["--self-test", "--config", "x.toml"]).config, path.resolve("x.toml"));
  assert.equal(parseArgs(["--config=y.toml"]).config, path.resolve("y.toml"));
  assert.equal(parseArgs(["--self-test"]).config, config);
  assert.throws(() => parseArgs(["--config"]), /needs a file/);
  assert.throws(() => parseArgs(["--selftest"]), /unknown argument/);
});

// -- finding the scanner ----------------------------------------------------------------------------------------

const ok = { status: 0 };
const notFound = { error: Object.assign(new Error("spawn ENOENT"), { code: "ENOENT" }), status: null };
/** A spawn that answers by command, and remembers what it was asked. */
const fakeSpawn = (answers) => {
  const calls = [];
  const spawn = (command, args) => {
    calls.push([command, ...args].join(" "));
    const answer = answers[`${command} ${args[0]}`] ?? answers[command] ?? notFound;
    return answer;
  };
  return { spawn, calls };
};

test("the hook pins the image that the self-test falls back to, by digest", () => {
  const image = pinnedImage(readFileSync(hook, "utf8"));
  assert.match(image, /^[\w./-]+:v\d+\.\d+\.\d+@sha256:[0-9a-f]{64}$/);
  assert.throws(() => pinnedImage('GITLEAKS_IMAGE="zricethezav/gitleaks:latest"'), /pinned by digest/);
});

test("GITLEAKS_BIN comes first, and when it cannot run that is an error, not a skip", () => {
  const working = fakeSpawn({ "/opt/gl dir": ok });
  assert.deepEqual(findScanner({ env: { GITLEAKS_BIN: "/opt/gl" }, spawn: working.spawn }), { kind: "bin", bin: "/opt/gl", label: "GITLEAKS_BIN (/opt/gl)" });
  assert.deepEqual(working.calls, ["/opt/gl dir --help"]);
  const broken = findScanner({ env: { GITLEAKS_BIN: "/opt/missing" }, spawn: fakeSpawn({}).spawn });
  assert.match(broken.error, /GITLEAKS_BIN is set to \/opt\/missing/);
  assert.equal(broken.skip, undefined);
});

test("gitleaks on PATH is used before Docker is looked at", () => {
  const { spawn, calls } = fakeSpawn({ "gitleaks dir": ok });
  assert.equal(findScanner({ env: {}, spawn }).kind, "bin");
  assert.ok(!calls.some((call) => call.startsWith("docker")));
});

test("the pinned image is used only when Docker answers and the image is present, and the reason for a skip says which", () => {
  const image = pinnedImage(readFileSync(hook, "utf8"));
  const present = findScanner({ env: {}, spawn: fakeSpawn({ "docker info": ok, "docker image": ok }).spawn });
  assert.deepEqual(present, { kind: "docker", image, label: `Docker image ${image}` });

  const noImage = fakeSpawn({ "docker info": ok, "docker image": { status: 1 } });
  const absent = findScanner({ env: {}, spawn: noImage.spawn });
  assert.match(absent.skip, /gitleaks is not on PATH; the pinned image is not present locally \(docker pull .+; this script never pulls\)/);
  assert.equal(noImage.calls.at(-1), `docker image inspect ${image}`);

  assert.match(findScanner({ env: {}, spawn: fakeSpawn({ "docker info": { status: 1 } }).spawn }).skip, /Docker is installed but not running/);
  assert.match(findScanner({ env: {}, spawn: fakeSpawn({}).spawn }).skip, /gitleaks is not on PATH; Docker is not installed/);
  const old = findScanner({ env: {}, spawn: fakeSpawn({ "gitleaks dir": { status: 1 } }).spawn });
  assert.match(old.skip, /the gitleaks on PATH cannot scan a directory/);
});

test("the image runs without network, is never pulled, is limited in memory, and sees only the samples, the rules and the report folder", () => {
  const image = pinnedImage(readFileSync(hook, "utf8"));
  const { command, args } = scanCommand({ kind: "docker", image }, { samplesDir: "/t/samples", config: "/r/.gitleaks.toml", outDir: "/t/out", user: ["--user", "1:2"] });
  assert.equal(command, "docker");
  assert.deepEqual(args.slice(0, 9), ["run", "--rm", "--network", "none", "--pull", "never", "--memory", "256m", "--user"]);
  assert.deepEqual(
    args.filter((_, index) => args[index - 1] === "--mount"),
    ["type=bind,source=/t/samples,target=/scan,readonly", "type=bind,source=/r/.gitleaks.toml,target=/gitleaks.toml,readonly", "type=bind,source=/t/out,target=/out"],
  );
  assert.equal(args[args.indexOf(image) + 1], "dir");
  assert.ok(args.includes("--redact") && args.includes("--exit-code") && args.includes("/out/report.json"));
  assert.ok(!args.includes("-v") && !args.includes("--privileged") && !args.includes("--network=host"));
});

// -- the CLI, with a stub scanner ---------------------------------------------------------------------------------

const posix = process.platform !== "win32";

/** A folder with a stand-in for gitleaks: a wrapper that runs stub.mjs, which writes a gitleaks-shaped report. */
function makeStub(t) {
  const dir = realpathSync(mkdtempSync(path.join(tmpdir(), "secret-scan-test-")));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const stub = path.join(dir, "stub.mjs");
  writeFileSync(
    stub,
    `import { mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { expectedRulesFor } from ${JSON.stringify(pathToFileURL(script).href)};

const args = process.argv.slice(2);
if (args[0] === "dir" && args.includes("--help")) process.exit(0);
const mode = process.env.STUB_MODE ?? "complete";
const dir = args[1];
const report = args[args.indexOf("--report-path") + 1];
const capture = process.env.STUB_CAPTURE;
const files = readdirSync(dir).sort();
mkdirSync(capture, { recursive: true });
writeFileSync(path.join(capture, "call.json"), JSON.stringify({ args, cwd: process.cwd() }));
writeFileSync(path.join(capture, "files.json"), JSON.stringify(Object.fromEntries(files.map((file) => [file, readFileSync(path.join(dir, file), "utf8")]))));
if (mode === "fail") { console.error("stub: boom"); process.exit(2); }
if (mode === "no-report") process.exit(0);
if (mode === "garbage") { writeFileSync(report, "this is not a report"); process.exit(0); }
const finding = (file, rule) => ({ RuleID: rule, Description: "stub", StartLine: 1, EndLine: 1, Match: "REDACTED", Secret: "REDACTED", File: path.join(dir, file), Fingerprint: file + ":" + rule + ":1" });
const findings = [];
for (const file of files) {
  if (file === process.env.STUB_DROP) continue;
  for (const rule of expectedRulesFor(file) ?? []) findings.push(finding(file, mode === "generic-only" ? "generic-api-key" : rule));
  if (file === process.env.STUB_FALSE_POSITIVE) findings.push(finding(file, "generic-api-key"));
}
writeFileSync(report, JSON.stringify(findings, null, 1));
`,
  );
  const wrapper = path.join(dir, "gitleaks-stub");
  writeFileSync(wrapper, `#!/bin/sh\nexec ${JSON.stringify(process.execPath)} ${JSON.stringify(stub)} "$@"\n`);
  chmodSync(wrapper, 0o755);
  return { dir, wrapper, capture: path.join(dir, "capture") };
}

function runCli(args, env) {
  const result = spawnSync(process.execPath, [script, ...args], { encoding: "utf8", env: { ...process.env, GITLEAKS_BIN: "", ...env } });
  return { ...result, output: `${result.stdout}${result.stderr}` };
}

const stubRun = (t, extra = {}, args = ["--self-test", "--require"]) => {
  const stub = makeStub(t);
  const result = runCli(args, { GITLEAKS_BIN: stub.wrapper, STUB_CAPTURE: stub.capture, ...extra });
  return { stub, ...result };
};

const skipOnWindows = !posix && "the stub scanner is a shell wrapper";

test("a scanner that reports everything expected: exit 0, a table, and no value in full", { skip: skipOnWindows }, (t) => {
  const run = stubRun(t);
  assert.equal(run.status, 0, run.output);
  assert.match(run.stdout, /secret scan self-test passed: \d+ secret samples flagged by the rule expected for each, \d+ public or fixture samples quiet\./);
  assert.match(run.stdout, /^SAMPLE +SHAPE +VALUE +EXPECTED +FOUND +RESULT$/m);
  const files = JSON.parse(readFileSync(path.join(run.stub.capture, "files.json"), "utf8"));
  assert.equal(Object.keys(files).length, generateSamples().length);
  const constants = constantValues();
  const values = Object.entries(files)
    .filter(([file]) => file.endsWith(".ts"))
    .map(([, content]) => /^const x = "(.+)";\n$/.exec(content)[1])
    .filter((value) => !constants.has(value));
  assert.ok(values.length > 15);
  for (const value of values) assert.ok(!run.output.includes(value), "a sample value was printed in full");
});

test("the scanner is run on the generated samples with the repository's rules, redacted, from outside the repository", { skip: skipOnWindows }, (t) => {
  const run = stubRun(t);
  const { args, cwd } = JSON.parse(readFileSync(path.join(run.stub.capture, "call.json"), "utf8"));
  assert.equal(args[0], "dir");
  assert.equal(realpathSync(args[args.indexOf("--config") + 1]), realpathSync(config));
  for (const flag of ["--redact", "--no-banner", "--exit-code", "--report-format", "--report-path"]) assert.ok(args.includes(flag), flag);
  assert.equal(args[args.indexOf("--report-format") + 1], "json");
  assert.equal(args[args.indexOf("--exit-code") + 1], "0");
  for (const folder of [cwd, args[1]]) assert.ok(folder !== repo && !folder.startsWith(repo + path.sep), `${folder} is inside the repository`);
  assert.ok(!existsSync(args[1]), "the temporary folder with the samples was left behind");
});

test("a scanner that drops one expected finding: exit 1, and the sample and the rule are named", { skip: skipOnWindows }, (t) => {
  const dropped = generateSamples().find((sample) => sample.id === "supabase-secret" && sample.file.endsWith(".py")).file;
  const run = stubRun(t, { STUB_DROP: dropped });
  assert.equal(run.status, 1, run.output);
  assert.match(run.stderr, /secret scan self-test: FAILED \(1 of \d+ samples\)/);
  assert.match(run.stderr, /Supabase secret key \(sb_secret_\) \(py\): not flagged by template-supabase-secret-key; found nothing/);
  assert.match(run.stdout, /Supabase secret key \(sb_secret_\) +py +\S+ +template-supabase-secret-key +- +FAIL/);
  assert.doesNotMatch(run.stdout, /passed/);
});

test("a scanner that flags a public key: exit 1, and the sample is named", { skip: skipOnWindows }, (t) => {
  const flagged = generateSamples().find((sample) => sample.id === "supabase-publishable" && sample.file.endsWith(".env")).file;
  const run = stubRun(t, { STUB_FALSE_POSITIVE: flagged });
  assert.equal(run.status, 1, run.output);
  assert.match(run.stderr, /Supabase publishable key \(sb_publishable_\), public \(\.env NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY\): public or fixture value, but flagged by generic-api-key/);
});

test("on GitHub Actions a failure is annotated, and a pass is not", { skip: skipOnWindows }, (t) => {
  const failed = stubRun(t, { GITHUB_ACTIONS: "true", STUB_MODE: "generic-only" });
  assert.equal(failed.status, 1);
  assert.match(failed.stdout, /^::error::secret scan self-test: FAILED \(\d+ of \d+ samples\):$/m);
  const passed = stubRun(t, { GITHUB_ACTIONS: "true" });
  assert.equal(passed.status, 0, passed.output);
  assert.doesNotMatch(passed.output, /::error::/);
  const empty = realpathSync(mkdtempSync(path.join(tmpdir(), "secret-scan-empty-")));
  t.after(() => rmSync(empty, { recursive: true, force: true }));
  const missing = runCli(["--self-test", "--require"], { GITHUB_ACTIONS: "true", PATH: empty });
  assert.equal(missing.status, 1);
  assert.match(missing.stdout, /^::error::secret scan self-test: --require is set/m);
});

test("a scanner that flags the secrets only by a generic rule does not pass", { skip: skipOnWindows }, (t) => {
  const run = stubRun(t, { STUB_MODE: "generic-only" });
  assert.equal(run.status, 1);
  assert.match(run.stderr, /found generic-api-key/);
});

test("a scanner that fails, writes no report, or writes garbage is an error, never a pass", { skip: skipOnWindows }, (t) => {
  const failing = stubRun(t, { STUB_MODE: "fail" });
  assert.equal(failing.status, 1);
  assert.match(failing.stderr, /the scanner failed \(exit 2\):\nstub: boom/);
  const silent = stubRun(t, { STUB_MODE: "no-report" });
  assert.equal(silent.status, 1);
  assert.match(silent.stderr, /wrote no report/);
  const garbage = stubRun(t, { STUB_MODE: "garbage" });
  assert.equal(garbage.status, 1);
  assert.match(garbage.stderr, /not JSON/);
});

test("no scanner: SKIPPED and exit 0, but exit 1 under --require", { skip: skipOnWindows }, (t) => {
  const empty = realpathSync(mkdtempSync(path.join(tmpdir(), "secret-scan-empty-")));
  t.after(() => rmSync(empty, { recursive: true, force: true }));
  const skipped = runCli(["--self-test"], { PATH: empty });
  assert.equal(skipped.status, 0, skipped.output);
  assert.match(skipped.stdout, /^SKIPPED: gitleaks is not on PATH; Docker is not installed$/m);
  const required = runCli(["--self-test", "--require"], { PATH: empty });
  assert.equal(required.status, 1);
  assert.match(required.stdout, /^SKIPPED: /m);
  assert.match(required.stderr, /--require is set/);
});

test("a GITLEAKS_BIN that cannot run fails even without --require", { skip: skipOnWindows }, () => {
  const run = runCli(["--self-test"], { GITLEAKS_BIN: path.join(tmpdir(), "secret-scan-no-such-gitleaks") });
  assert.equal(run.status, 1);
  assert.match(run.stderr, /GITLEAKS_BIN is set to .+no-such-gitleaks/);
  assert.doesNotMatch(run.output, /SKIPPED/);
});

test("without --self-test the script says how to use it, and an unknown option is refused", () => {
  const bare = runCli([], {});
  assert.equal(bare.status, 2);
  assert.match(bare.stderr, /usage: node scripts\/check-secret-scan\.mjs --self-test/);
  const unknown = runCli(["--self-test", "--frobnicate"], {});
  assert.equal(unknown.status, 2);
  assert.match(unknown.stderr, /unknown argument: --frobnicate/);
  assert.equal(runCli(["--help"], {}).status, 0);
});

test("started through a symbolic link, the script still runs instead of exiting 0 having done nothing", { skip: skipOnWindows }, (t) => {
  const dir = realpathSync(mkdtempSync(path.join(tmpdir(), "secret-scan-test-")));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const linked = path.join(dir, "check-secret-scan.mjs");
  symlinkSync(script, linked);
  const bare = spawnSync(process.execPath, [linked], { encoding: "utf8", env: { ...process.env, GITLEAKS_BIN: "" } });
  assert.equal(bare.status, 2);
  assert.match(bare.stderr, /usage: node scripts\/check-secret-scan\.mjs --self-test/);
});

test("importing the script runs nothing", () => {
  const result = spawnSync(process.execPath, ["--input-type=module", "-e", `await import(${JSON.stringify(pathToFileURL(script).href)}); console.log("imported")`], { encoding: "utf8" });
  assert.equal(result.stdout.trim(), "imported");
  assert.equal(result.stderr, "");
  assert.equal(result.status, 0);
});

// The hook's fallback gives the scanner `git diff` on stdin. A developer's diff tool (diff.external) would replace that
// text with its own, which can wrap a key apart or leave the change out, and the commit would go through.
test("the hook hands the scanner git's own diff, whatever diff tool the developer configured", { skip: skipOnWindows }, (t) => {
  const dir = realpathSync(mkdtempSync(path.join(tmpdir(), "hook-")));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const repoDir = path.join(dir, "repo");
  const bin = path.join(dir, "bin");
  const git = (...args) => assert.equal(spawnSync("git", args, { cwd: repoDir, env: isolated }).status, 0, args.join(" "));
  const isolated = { PATH: `${bin}:/usr/bin:/bin`, HOME: dir, GIT_CONFIG_NOSYSTEM: "1", GIT_AUTHOR_NAME: "t", GIT_AUTHOR_EMAIL: "t@example.invalid", GIT_COMMITTER_NAME: "t", GIT_COMMITTER_EMAIL: "t@example.invalid" };
  for (const folder of [repoDir, bin]) mkdirSync(folder);
  // A Docker that is running and keeps what it is given to scan.
  writeFileSync(path.join(bin, "docker"), `#!/bin/sh\n[ "$1" = run ] && cat > '${dir}/scanned'\nexit 0\n`);
  writeFileSync(path.join(bin, "differ"), "#!/bin/sh\nexit 0\n");
  for (const tool of ["docker", "differ"]) chmodSync(path.join(bin, tool), 0o755);
  git("init", "-q");
  git("config", "diff.external", path.join(bin, "differ"));
  writeFileSync(path.join(repoDir, "app.py"), 'marker = "what-the-scanner-must-see"\n');
  git("add", "app.py");
  const run = spawnSync("sh", [hook], { cwd: repoDir, env: isolated, encoding: "utf8" });
  assert.equal(run.status, 0, run.stderr);
  assert.match(readFileSync(path.join(dir, "scanned"), "utf8"), /^\+marker = "what-the-scanner-must-see"$/m);
});
