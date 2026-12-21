// @vitest-environment node
import { sentryBuildOptions, sourceMapUploadProblems } from "./sentry.build";

describe("source-map upload to Sentry", () => {
  const TOKEN = "CANARYtoken0123456789";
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
      });
    }
  });
});
