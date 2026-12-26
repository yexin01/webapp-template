// @vitest-environment node
import { existsSync, mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { withSentryConfig } from "@sentry/nextjs/config";

import { sentryBuildOptions, sourceMapUploadProblems } from "./sentry.build";

const TOKEN = "CANARYtoken0123456789";

describe("source-map upload to Sentry", () => {
  const ORG_TOKEN = `sntrys_${TOKEN}`;

  it("needs a project when a token is set, and names it without echoing the token", () => {
    const found = sourceMapUploadProblems({ SENTRY_AUTH_TOKEN: TOKEN, SENTRY_ORG: "acme" });
    expect(found).toEqual([
      "SENTRY_PROJECT (the web project's slug) is required when SENTRY_AUTH_TOKEN is set",
    ]);
    expect(found.join()).not.toContain(TOKEN);
  });

  it("needs an organization unless the token is an organization token", () => {
    expect(sourceMapUploadProblems({ SENTRY_AUTH_TOKEN: TOKEN, SENTRY_PROJECT: "web" })).toEqual([
      "SENTRY_ORG is required unless SENTRY_AUTH_TOKEN is an organization token (sntrys_...)",
    ]);
    expect(
      sourceMapUploadProblems({ SENTRY_AUTH_TOKEN: TOKEN, SENTRY_PROJECT: "web", SENTRY_ORG: "acme" }),
    ).toEqual([]);
  });

  it("accepts an organization token with a project", () => {
    expect(sourceMapUploadProblems({ SENTRY_AUTH_TOKEN: ORG_TOKEN, SENTRY_PROJECT: "web" })).toEqual([]);
    expect(sourceMapUploadProblems({ SENTRY_AUTH_TOKEN: ORG_TOKEN })).toEqual([
      "SENTRY_PROJECT (the web project's slug) is required when SENTRY_AUTH_TOKEN is set",
    ]);
  });

  it("asks for nothing without a token, whatever else is set", () => {
    expect(sourceMapUploadProblems({})).toEqual([]);
    expect(sourceMapUploadProblems({ SENTRY_AUTH_TOKEN: " ", SENTRY_PROJECT: "web" })).toEqual([]);
    expect(sourceMapUploadProblems({ SENTRY_ORG: "acme", SENTRY_PROJECT: "web" })).toEqual([]);
  });

  it("keeps the plugin's own warnings and upload errors in the build log, but only when an upload is configured", () => {
    expect(sentryBuildOptions({ SENTRY_AUTH_TOKEN: TOKEN })).toEqual({
      silent: false,
      telemetry: false,
      sourcemaps: { disable: false },
      release: { setCommits: false },
      tunnelRoute: false,
    });
    for (const env of [
      {},
      { SENTRY_AUTH_TOKEN: "" },
      { SENTRY_AUTH_TOKEN: " " },
      { SENTRY_PROJECT: "web" },
    ]) {
      expect(sentryBuildOptions(env)).toEqual({
        silent: true,
        telemetry: false,
        sourcemaps: { disable: true },
        release: { setCommits: false },
        tunnelRoute: false,
      });
    }
  });
});

/**
 * ADR-0004 §11: browser events go straight to Sentry. In a build on Vercel the SDK adds a relay by itself, a route file
 * in the source tree and a rewrite to it, unless its options say no. This asks the installed SDK, not a stand-in: a
 * version that takes "no" in other words fails here.
 */
describe("the relay the SDK adds to a build on Vercel (ADR-0004 §11)", () => {
  const argv = process.argv;
  let project: string;

  beforeEach(() => {
    project = mkdtempSync(path.join(tmpdir(), "sentry-build-"));
    mkdirSync(path.join(project, "src/app"), { recursive: true });
    vi.spyOn(process, "cwd").mockReturnValue(project);
    vi.stubEnv("VERCEL", "1");
    vi.stubEnv("VERCEL_ENV", "production");
    process.argv = [...argv, "build"];
  });

  afterEach(() => {
    process.argv = argv;
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
    rmSync(project, { recursive: true, force: true });
  });

  async function relayOf(options: object) {
    const config = withSentryConfig({}, options) as { rewrites?: () => Promise<unknown> };
    return {
      route: existsSync(path.join(project, "src/app/sentry-tunnel")),
      rewrites: await config.rewrites?.(),
    };
  }

  it("is not added with this app's options", async () => {
    for (const env of [{}, { SENTRY_AUTH_TOKEN: TOKEN, SENTRY_ORG: "acme", SENTRY_PROJECT: "web" }]) {
      expect(await relayOf(sentryBuildOptions(env))).toEqual({ route: false, rewrites: undefined });
    }
  });

  it("is added when the options say nothing of it, so the test above sees what it is about", async () => {
    const { route } = await relayOf({ silent: true });
    expect(route, "the SDK adds no relay by itself any more: `tunnelRoute: false` may go").toBe(true);
  });
});
