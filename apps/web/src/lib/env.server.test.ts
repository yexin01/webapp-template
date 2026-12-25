// @vitest-environment node
import { generateKeyPairSync } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";

import type { AppEnv } from "./env";
import { ConfigError, isWebVariable, loadServerEnv, telemetryMode } from "./env.server";

// Synthetic, well-formed development keys; neither grants access to anything.
const publishable = `pk_test_${Buffer.from("example-app.clerk.accounts.dev$").toString("base64")}`;
const livePublishable = `pk_live_${Buffer.from("clerk.example.com$").toString("base64")}`;
const base = {
  APP_ENV: "local",
  NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: publishable,
  CLERK_SECRET_KEY: "sk_test_not_a_real_secret",
};
const serving = { serving: true };
/** What a preview or production deployment names explicitly (ENV-03): both telemetry modes, and the origin it is served from. */
const NAMED = {
  ANALYTICS_MODE: "disabled", // pack:posthog
  ERROR_REPORTING_MODE: "disabled", // pack:sentry
  APP_BASE_URL: "https://app.example.com",
};

const ORIGIN_PROBLEM = "API_ORIGIN must be an http(s) origin, with no path, query, fragment, or credentials";
const JWT_KEY_PROBLEM =
  "CLERK_JWT_KEY must be a PEM-encoded RSA public key of 2048 bits, the Clerk instance's own: copy the PEM public key from Clerk Dashboard > API keys > Show JWT public key, or leave CLERK_JWT_KEY empty to fetch the key set";
/** A generated public key as a PEM, the form Clerk's dashboard shows. */
function publicPem(
  type: "rsa" | "ec",
  options: { modulusLength?: number; publicExponent?: number } = {},
): string {
  const { publicKey } =
    type === "rsa"
      ? generateKeyPairSync("rsa", { modulusLength: options.modulusLength ?? 2048, ...options })
      : generateKeyPairSync("ec", { namedCurve: "P-256" });
  return publicKey.export({ type: "spki", format: "pem" }).toString().trim();
}
const RSA_2048 = publicPem("rsa");

function problems(env: Record<string, string | undefined>, options = serving): string[] {
  try {
    loadServerEnv(env, options);
    return [];
  } catch (error) {
    if (!(error instanceof ConfigError)) throw error;
    return [...error.problems];
  }
}

describe("web server configuration (ENV-03)", () => {
  it("accepts a minimal local configuration and applies defaults", () => {
    const env = loadServerEnv(base, serving);
    expect(env).toMatchObject({
      appEnv: "local",
      apiOrigin: "http://127.0.0.1:8000",
      analytics: { mode: "disabled", enabled: false, host: "https://us.i.posthog.com" }, // pack:posthog
      errorReporting: { mode: "disabled", enabled: false, tracesSampleRate: 0 }, // pack:sentry
    });
    expect(Object.isFrozen(env)).toBe(true);
  });

  it.each([
    [
      { NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: "pk_test_replace_me" },
      "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is still the .env.example placeholder (copy it from Clerk Dashboard > API keys)",
    ],
    [{ NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: "not-a-key" }, "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is malformed"],
    [{ NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: "" }, "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is required"],
    [
      { CLERK_SECRET_KEY: "sk_test_replace_me" },
      "CLERK_SECRET_KEY is malformed or still the .env.example placeholder",
    ],
    [{ CLERK_SECRET_KEY: undefined }, "CLERK_SECRET_KEY is required"],
    [{ CLERK_JWT_KEY: "not a pem" }, JWT_KEY_PROBLEM],
    [{ APP_ENV: "staging" }, "APP_ENV must be local, test, preview, or production"],
    [{ API_ORIGIN: "127.0.0.1:8000" }, ORIGIN_PROBLEM],
    [{ API_ORIGIN: "ftp://api.example.com" }, ORIGIN_PROBLEM],
    [{ API_ORIGIN: "https://api.example.com//" }, ORIGIN_PROBLEM],
    [{ API_ORIGIN: "https://api.example.com/v2" }, ORIGIN_PROBLEM],
    [{ API_ORIGIN: "https://api.example.com/api/v1/" }, ORIGIN_PROBLEM],
    [{ API_ORIGIN: "https://api.example.com?x=1" }, ORIGIN_PROBLEM],
    [{ API_ORIGIN: "https://api.example.com/?" }, ORIGIN_PROBLEM],
    [{ API_ORIGIN: "https://api.example.com#frag" }, ORIGIN_PROBLEM],
    [{ API_ORIGIN: "https://user:pass@api.example.com" }, ORIGIN_PROBLEM],
    [{ API_ORIGIN: "https://token@api.example.com" }, ORIGIN_PROBLEM],
    [{ ANALYTICS_MODE: "live" }, "ANALYTICS_MODE=live is only allowed when APP_ENV=production"], // pack:posthog
    [{ ERROR_REPORTING_MODE: "live" }, "ERROR_REPORTING_MODE=live is only allowed when APP_ENV=production"], // pack:sentry
    // pack:posthog:start
    [{ ANALYTICS_MODE: "mock" }, "ANALYTICS_MODE must be disabled, sandbox, or live"],
    [{ ANALYTICS_MODE: "sandbox" }, "NEXT_PUBLIC_POSTHOG_KEY is required when ANALYTICS_MODE is enabled"],
    [
      { NEXT_PUBLIC_POSTHOG_HOST: "eu.i.posthog.com" },
      "NEXT_PUBLIC_POSTHOG_HOST must be an absolute http(s) URL",
    ],
    // pack:posthog:end
    // pack:sentry:start
    [
      { ERROR_REPORTING_MODE: "sandbox" },
      "NEXT_PUBLIC_SENTRY_DSN is required when ERROR_REPORTING_MODE is enabled",
    ],
    [
      { NEXT_PUBLIC_SENTRY_DSN: "https://o1.ingest.sentry.io/2" },
      "NEXT_PUBLIC_SENTRY_DSN must be a Sentry DSN (https://<key>@<host>/<id>)",
    ],
    [{ SENTRY_TRACES_SAMPLE_RATE: "abc" }, "SENTRY_TRACES_SAMPLE_RATE must be a number from 0 to 1"],
    [{ SENTRY_TRACES_SAMPLE_RATE: "1.5" }, "SENTRY_TRACES_SAMPLE_RATE must be a number from 0 to 1"],
    [{ SENTRY_TRACES_SAMPLE_RATE: "-0.1" }, "SENTRY_TRACES_SAMPLE_RATE must be a number from 0 to 1"],
    // pack:sentry:end
    [
      { NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: livePublishable },
      "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is a live key; live keys are only allowed when APP_ENV=production",
    ],
  ])("rejects %o", (patch, message) => {
    expect(problems({ ...base, ...patch })).toContain(message);
  });

  it.each([
    ["https://api.example.com", "https://api.example.com"],
    ["https://api.example.com/", "https://api.example.com"],
    ["http://127.0.0.1:8100", "http://127.0.0.1:8100"],
    ["HTTPS://API.Example.com:443/", "https://api.example.com"],
  ])("accepts the API origin %s as %s", (value, origin) => {
    expect(loadServerEnv({ ...base, API_ORIGIN: value }, serving).apiOrigin).toBe(origin);
  });

  describe("API_ORIGIN in production", () => {
    // Every request's session token is forwarded to this origin by the /api/v1 rewrite.
    const production = {
      APP_ENV: "production",
      NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: livePublishable,
      CLERK_SECRET_KEY: "sk_live_not_a_real_secret",
      ...NAMED,
    };

    it.each([
      "http://api.example.com",
      "http://10.0.0.5:8000",
      "http://127.evil.example",
      "http://localhost.:8000",
    ])("refuses plain http to %s", (origin) => {
      expect(problems({ ...production, API_ORIGIN: origin })).toEqual([
        "API_ORIGIN must use https in production",
      ]);
    });

    it.each([
      ["https://api.example.com", "https://api.example.com"],
      ["http://127.0.0.1:8000", "http://127.0.0.1:8000"],
      ["http://127.1:8000", "http://127.0.0.1:8000"],
      ["http://localhost:8000", "http://localhost:8000"],
      ["http://[::1]:8000", "http://[::1]:8000"],
      [undefined, "http://127.0.0.1:8000"],
    ])("accepts %s, as %s", (origin, expected) => {
      expect(loadServerEnv({ ...production, API_ORIGIN: origin }, serving).apiOrigin).toBe(expected);
    });

    it.each(["preview", "local"])("still accepts plain http when APP_ENV=%s", (appEnv) => {
      expect(problems({ ...base, ...NAMED, APP_ENV: appEnv, API_ORIGIN: "http://api.example.com" })).toEqual(
        [],
      );
    });
  });

  it("names variables but never echoes their values", () => {
    const secret = "sk_live_" + "CANARY0123456789abcdef";
    const env = {
      ...base,
      CLERK_SECRET_KEY: secret,
      ANALYTICS_MODE: "phc_CANARYpasted_into_the_wrong_field", // pack:posthog
      SENTRY_TRACES_SAMPLE_RATE: "CANARY", // pack:sentry
    };
    const error = (() => {
      try {
        loadServerEnv(env, serving);
      } catch (caught) {
        return caught as ConfigError;
      }
    })();
    expect(error).toBeInstanceOf(ConfigError);
    expect(error?.message).toContain("CLERK_SECRET_KEY");
    expect(error?.message).toContain("ANALYTICS_MODE"); // pack:posthog
    expect(error?.message).not.toContain("CANARY");
  });

  it("requires the Clerk secret only when serving, as for the account-free CI build", () => {
    const build = { NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: publishable };
    expect(problems(build, { serving: false })).toEqual([]);
    expect(problems(build, { serving: true })).toEqual(["CLERK_SECRET_KEY is required"]);
  });

  it("needs no Clerk keys under APP_ENV=test but still refuses live keys there", () => {
    expect(problems({ APP_ENV: "test" })).toEqual([]);
    expect(problems({ APP_ENV: "test", CLERK_SECRET_KEY: "sk_live_x" })).toEqual([
      "CLERK_SECRET_KEY is a live key; live keys are only allowed when APP_ENV=production",
    ]);
  });

  it("requires live keys and no sandbox telemetry in production (ENV-02, ENV-04)", () => {
    const production = {
      ...base,
      APP_ENV: "production",
      ...NAMED,
      ANALYTICS_MODE: "sandbox", // pack:posthog
      NEXT_PUBLIC_POSTHOG_KEY: "phc_x", // pack:posthog
    };
    expect(problems(production)).toEqual([
      "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY must be a live key when APP_ENV=production",
      "CLERK_SECRET_KEY must be a live key when APP_ENV=production",
      "ANALYTICS_MODE=sandbox is not allowed when APP_ENV=production", // pack:posthog
    ]);
    const live = loadServerEnv(
      {
        APP_ENV: "production",
        NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: livePublishable,
        CLERK_SECRET_KEY: "sk_live_not_a_real_secret",
        ANALYTICS_MODE: "live", // pack:posthog
        NEXT_PUBLIC_POSTHOG_KEY: "phc_x", // pack:posthog
        // pack:sentry:start
        ERROR_REPORTING_MODE: "live",
        NEXT_PUBLIC_SENTRY_DSN: "https://publickey@o1.ingest.sentry.io/2",
        SENTRY_TRACES_SAMPLE_RATE: "0.25",
        // pack:sentry:end
        APP_BASE_URL: NAMED.APP_BASE_URL,
      },
      serving,
    );
    expect(live).toMatchObject({ appEnv: "production", clerkPublishableKey: livePublishable });
    expect(live.analytics.enabled).toBe(true); // pack:posthog
    expect(live.errorReporting).toMatchObject({ enabled: true, tracesSampleRate: 0.25 }); // pack:sentry
  });

  // pack:stripe:start
  describe("STRIPE_CUSTOM_DOMAIN", () => {
    it.each([
      "https://payments.example.com",
      "payments.example.com/x",
      "payments",
      "Payments.Example.com",
      "payments.example.com:8443",
    ])("rejects %s", (value) => {
      expect(problems({ ...base, STRIPE_CUSTOM_DOMAIN: value })).toEqual([
        "STRIPE_CUSTOM_DOMAIN must be a hostname such as payments.example.com",
      ]);
    });

    it("accepts a hostname, and is unset by default or when empty", () => {
      expect(loadServerEnv({ ...base, STRIPE_CUSTOM_DOMAIN: "payments.example.com" }, serving)).toMatchObject(
        {
          stripeCustomDomain: "payments.example.com",
        },
      );
      expect(loadServerEnv(base, serving).stripeCustomDomain).toBeNull();
      expect(loadServerEnv({ ...base, STRIPE_CUSTOM_DOMAIN: " " }, serving).stripeCustomDomain).toBeNull();
    });

    it("is read from the repository .env by the web app", () => {
      expect(isWebVariable("STRIPE_CUSTOM_DOMAIN")).toBe(true);
      expect(isWebVariable("STRIPE_SECRET_KEY")).toBe(false);
    });
  });
  // pack:stripe:end

  // pack:files:start
  describe("NEXT_PUBLIC_FILES_ORIGIN", () => {
    const remote = { ...base, FILES_MODE: "sandbox" };
    const NOT_AN_ORIGIN =
      "NEXT_PUBLIC_FILES_ORIGIN must be an origin (scheme, host, optional port; no path or credentials)";

    it.each([
      "bucket.example.com",
      "ftp://bucket.example.com",
      "https://bucket.example.com/files",
      "https://bucket.example.com?canary=1",
      "https://user:CANARY@bucket.example.com",
      // What would widen the policy that the origin joins.
      "https://*.example.com",
      "https://bucket.example.com; script-src *",
      "https://bucket.example.com https://elsewhere.example.com",
    ])("refuses %s, which is no origin", (value) => {
      expect(problems({ ...remote, NEXT_PUBLIC_FILES_ORIGIN: value })).toEqual([NOT_AN_ORIGIN]);
    });

    it.each(["http://bucket.example.com", "http://10.0.0.2:9000", "http://localhost.example.com"])(
      "refuses %s: plain http off this machine",
      (value) => {
        expect(problems({ ...remote, NEXT_PUBLIC_FILES_ORIGIN: value })).toEqual([
          "NEXT_PUBLIC_FILES_ORIGIN must use https (http is accepted for a store on this machine only)",
        ]);
      },
    );

    it.each([
      ["https://account.r2.cloudflarestorage.com", "https://account.r2.cloudflarestorage.com"],
      ["HTTPS://Bucket.Example.com:443/", "https://bucket.example.com"],
      ["http://localhost:9000", "http://localhost:9000"],
      ["http://127.0.0.1:9000", "http://127.0.0.1:9000"],
      ["http://[::1]:9000", "http://[::1]:9000"],
    ])("accepts %s", (value, origin) => {
      expect(loadServerEnv({ ...remote, NEXT_PUBLIC_FILES_ORIGIN: value }, serving).filesOrigin).toBe(origin);
    });

    it.each(["sandbox", "live"])("is required when FILES_MODE is %s", (mode) => {
      expect(problems({ ...base, FILES_MODE: mode })).toEqual([
        "NEXT_PUBLIC_FILES_ORIGIN is required when FILES_MODE is sandbox or live",
      ]);
    });

    it.each([undefined, "mock", "disabled"])("is left out of the policy when FILES_MODE is %s", (mode) => {
      const env = { ...base, FILES_MODE: mode, NEXT_PUBLIC_FILES_ORIGIN: "https://bucket.example.com" };
      expect(loadServerEnv(env, serving).filesOrigin).toBeNull();
      expect(problems({ ...base, FILES_MODE: mode })).toEqual([]);
    });

    // In mock the browser sends a file through the app's /api/v1 rewrite, whose body limit next.config.ts raises.
    it.each([undefined, "mock"])("knows that uploads go through the app when FILES_MODE is %s", (mode) => {
      expect(loadServerEnv({ ...base, FILES_MODE: mode }, serving).filesThroughApp).toBe(true);
    });

    it.each(["sandbox", "live", "disabled"])("knows that none do when FILES_MODE is %s", (mode) => {
      const env = { ...base, FILES_MODE: mode, NEXT_PUBLIC_FILES_ORIGIN: "https://bucket.example.com" };
      expect(loadServerEnv(env, serving).filesThroughApp).toBe(false);
    });

    it("is read with FILES_MODE from the repository .env, without the store's keys", () => {
      expect(isWebVariable("FILES_MODE")).toBe(true);
      expect(isWebVariable("NEXT_PUBLIC_FILES_ORIGIN")).toBe(true);
      expect(isWebVariable("FILES_S3_SECRET_ACCESS_KEY")).toBe(false);
    });
  });
  // pack:files:end

  it("treats an empty value as unset", () => {
    expect(
      loadServerEnv(
        {
          ...base,
          ANALYTICS_MODE: "", // pack:posthog
          SENTRY_TRACES_SAMPLE_RATE: " ", // pack:sentry
        },
        serving,
      ),
    ).toMatchObject({
      analytics: { mode: "disabled" }, // pack:posthog
      errorReporting: { tracesSampleRate: 0 }, // pack:sentry
    });
  });

  it("lets the web process load only its own variables from the shared .env", () => {
    for (const name of [
      "APP_ENV",
      "API_ORIGIN",
      "CLERK_SECRET_KEY",
      "NEXT_PUBLIC_POSTHOG_KEY", // pack:posthog
      "ANALYTICS_MODE", // pack:posthog
    ]) {
      expect(isWebVariable(name)).toBe(true);
    }
    for (const name of [
      "STRIPE_SECRET_KEY", // pack:stripe
      "STRIPE_WEBHOOK_SECRET", // pack:stripe
      "DATABASE_URL",
      "LLM_API_KEY", // pack:llm
      "CRON_SECRET",
      "CLERK_WEBHOOK_SIGNING_SECRET",
      // pack:sentry:start
      "SENTRY_DSN",
      "SENTRY_AUTH_TOKEN",
      "SENTRY_ORG",
      "SENTRY_PROJECT",
      // pack:sentry:end
      "VERCEL",
    ]) {
      expect(isWebVariable(name)).toBe(false);
    }
  });
});

describe("Next.js's MCP endpoint in next dev (NEXT_DEV_MCP_ENABLED)", () => {
  it.each([
    ["unset", undefined],
    ["empty", ""],
    ["false", "false"],
  ])("is off when the variable is %s", (_case, value) => {
    expect(loadServerEnv({ ...base, NEXT_DEV_MCP_ENABLED: value }, serving).devMcpServer).toBe(false);
  });

  it("is on only when the variable is true", () => {
    expect(loadServerEnv({ ...base, NEXT_DEV_MCP_ENABLED: "true" }, serving).devMcpServer).toBe(true);
    expect(loadServerEnv({ ...base, NEXT_DEV_MCP_ENABLED: " true " }, serving).devMcpServer).toBe(true);
  });

  it.each(["1", "yes", "on", "TRUE", "enabled"])("refuses %j by name, without echoing it", (value) => {
    expect(problems({ ...base, NEXT_DEV_MCP_ENABLED: value })).toEqual([
      "NEXT_DEV_MCP_ENABLED must be true or false",
    ]);
  });

  it("is read from the repository .env", () => {
    expect(isWebVariable("NEXT_DEV_MCP_ENABLED")).toBe(true);
  });
});

describe("the platform's environment (ENV-01)", () => {
  const withKeys = {
    NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: publishable,
    CLERK_SECRET_KEY: "sk_test_not_a_real_secret",
    ...NAMED,
  };

  it.each([
    [
      { APP_ENV: "production", VERCEL_ENV: "preview" },
      "APP_ENV=production is not allowed when VERCEL_ENV=preview",
    ],
    [
      { APP_ENV: "production", VERCEL_ENV: "development" },
      "APP_ENV=production is not allowed when VERCEL_ENV=development",
    ],
    [
      { APP_ENV: "local", VERCEL_ENV: "preview" },
      "APP_ENV=local is not allowed when VERCEL_ENV=preview (set preview)",
    ],
    [
      { APP_ENV: "test", VERCEL_ENV: "preview" },
      "APP_ENV=test is not allowed when VERCEL_ENV=preview (set preview)",
    ],
    [
      { APP_ENV: "local", VERCEL_ENV: "production" },
      "APP_ENV=local is not allowed when VERCEL_ENV=production (set preview or production)",
    ],
    [
      { APP_ENV: "test", VERCEL_ENV: "production" },
      "APP_ENV=test is not allowed when VERCEL_ENV=production (set preview or production)",
    ],
  ])("refuses %o", (platform, message) => {
    expect(problems({ ...withKeys, ...platform })).toContain(message);
  });

  it.each([
    [{ APP_ENV: "preview", VERCEL_ENV: "preview" }, "preview"],
    [{ APP_ENV: "preview", VERCEL_ENV: "production" }, "preview"], // a first deployment, or a staging project
    [{ APP_ENV: "preview", VERCEL_ENV: "development" }, "preview"],
    [{ APP_ENV: "local", VERCEL_ENV: "development" }, "local"],
    [{ APP_ENV: "test", VERCEL_ENV: "development" }, "test"],
    [{ APP_ENV: "local" }, "local"],
    [{ APP_ENV: "test" }, "test"],
    [{ APP_ENV: "preview" }, "preview"],
    [{}, "local"],
  ])("accepts %o as %s", (platform, appEnv) => {
    expect(loadServerEnv({ ...withKeys, ...platform }, serving).appEnv).toBe(appEnv);
  });

  it("accepts production settings on a production deployment", () => {
    const production = {
      APP_ENV: "production",
      VERCEL_ENV: "production",
      NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: livePublishable,
      CLERK_SECRET_KEY: "sk_live_not_a_real_secret",
      ...NAMED,
    };
    expect(loadServerEnv(production, serving).appEnv).toBe("production");
  });

  it("takes an unset APP_ENV from the platform, so the deployment is tagged with its own environment", () => {
    expect(loadServerEnv({ ...withKeys, VERCEL: "1", VERCEL_ENV: "preview" }, serving).appEnv).toBe(
      "preview",
    );
    expect(loadServerEnv({ ...withKeys, VERCEL: "1", VERCEL_ENV: "development" }, serving).appEnv).toBe(
      "local",
    );
    const production = {
      VERCEL: "1",
      VERCEL_ENV: "production",
      NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: livePublishable,
      CLERK_SECRET_KEY: "sk_live_not_a_real_secret",
      ...NAMED,
    };
    expect(loadServerEnv(production, serving).appEnv).toBe("production");
    expect(problems({ ...production, NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: publishable })).toEqual([
      "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY must be a live key when APP_ENV=production",
    ]);
  });

  it("lets an explicit APP_ENV win over the derived one where the platform allows it", () => {
    expect(loadServerEnv({ ...withKeys, APP_ENV: "preview", VERCEL_ENV: "production" }, serving).appEnv).toBe(
      "preview",
    );
  });

  it("treats an empty APP_ENV as unset", () => {
    expect(loadServerEnv({ ...withKeys, APP_ENV: " ", VERCEL_ENV: "preview" }, serving).appEnv).toBe(
      "preview",
    );
  });

  it("refuses an unknown VERCEL_ENV by name, without echoing it", () => {
    const found = problems({ ...withKeys, VERCEL_ENV: "CANARY" });
    expect(found).toEqual(["VERCEL_ENV must be production, preview, or development"]);
  });

  it("reads VERCEL_ENV from the root .env like the API does", () => {
    expect(isWebVariable("VERCEL_ENV")).toBe(true);
  });
});

describe("a Vercel build or deployment (VERCEL=1)", () => {
  const vercelKeys = {
    VERCEL: "1",
    NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: publishable,
    CLERK_SECRET_KEY: "sk_test_not_a_real_secret",
    ...NAMED,
  };

  it("requires an explicit APP_ENV where nothing derives it, instead of tagging the deployment local", () => {
    expect(problems(vercelKeys, { serving: false })).toEqual([
      "APP_ENV is required on Vercel (set preview or production)",
    ]);
    expect(problems({ ...vercelKeys, APP_ENV: "preview" }, { serving: false })).toEqual([]);
    expect(problems({ ...vercelKeys, VERCEL_ENV: "preview" }, { serving: false })).toEqual([]);
  });

  it("requires CLERK_SECRET_KEY at build time, because Vercel serves the build output", () => {
    expect(
      problems({ ...vercelKeys, CLERK_SECRET_KEY: undefined, APP_ENV: "preview" }, { serving: false }),
    ).toEqual(["CLERK_SECRET_KEY is required"]);
  });

  it("leaves the account-free build alone, which sets no VERCEL variable", () => {
    const build = { NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: publishable };
    expect(problems(build, { serving: false })).toEqual([]);
    expect(loadServerEnv(build, { serving: false }).appEnv).toBe("local");
  });

  it.each(["0", "true", ""])("takes VERCEL=%j for no Vercel build", (value) => {
    expect(
      problems({ NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: publishable, VERCEL: value }, { serving: false }),
    ).toEqual([]);
  });

  it("accepts what the DEC-001 local proof builds: VERCEL=1 with its own .env", () => {
    // `vercel build` sets VERCEL=1 and no VERCEL_ENV; the proof's .env sets APP_ENV=local and both Clerk keys.
    expect(problems({ ...vercelKeys, APP_ENV: "local" }, { serving: false })).toEqual([]);
    // `vercel dev -L` sets VERCEL=1 and VERCEL_ENV=development.
    expect(problems({ ...vercelKeys, APP_ENV: "local", VERCEL_ENV: "development" }, serving)).toEqual([]);
  });
});

describe("explicit integration modes in a deployment (ENV-03)", () => {
  const deployed = (appEnv: string) => ({
    APP_ENV: appEnv,
    APP_BASE_URL: NAMED.APP_BASE_URL,
    NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: appEnv === "production" ? livePublishable : publishable,
    CLERK_SECRET_KEY: appEnv === "production" ? "sk_live_not_a_real_secret" : "sk_test_not_a_real_secret",
  });

  it.each(["preview", "production"])("names each telemetry mode when APP_ENV=%s", (appEnv) => {
    expect(problems(deployed(appEnv))).toEqual([
      `ANALYTICS_MODE is required when APP_ENV=${appEnv}`, // pack:posthog
      `ERROR_REPORTING_MODE is required when APP_ENV=${appEnv}`, // pack:sentry
    ]);
    expect(problems({ ...deployed(appEnv), ...NAMED })).toEqual([]);
    const blank = {
      ANALYTICS_MODE: " ", // pack:posthog
      ERROR_REPORTING_MODE: "", // pack:sentry
    };
    expect(problems({ ...deployed(appEnv), ...blank })).toEqual(problems(deployed(appEnv)));
  });

  it.each(["local", "test"])("keeps the defaults for APP_ENV=%s", (appEnv) => {
    expect(problems({ ...base, APP_ENV: appEnv })).toEqual([]);
  });
});

/** The rules every telemetry adapter's mode follows, whichever adapters the app has (EXAMPLE_MODE is none of them). */
describe("a telemetry mode (ENV-02, ENV-03)", () => {
  function read(raw: string | undefined, appEnv: AppEnv) {
    const found: string[] = [];
    return { mode: telemetryMode("EXAMPLE_MODE", raw, appEnv, found), problems: found };
  }

  it.each(["local", "test"] as const)(
    "is disabled when unset, and may be left unset, when APP_ENV=%s",
    (appEnv) => {
      expect(read(undefined, appEnv)).toEqual({ mode: "disabled", problems: [] });
    },
  );

  it.each(["preview", "production"] as const)("is required when APP_ENV=%s", (appEnv) => {
    expect(read(undefined, appEnv)).toEqual({
      mode: "disabled",
      problems: [`EXAMPLE_MODE is required when APP_ENV=${appEnv}`],
    });
  });

  it("refuses a value that is no mode, without echoing it", () => {
    const { mode, problems: found } = read("CANARY-pasted-into-the-wrong-field", "local");
    expect(mode).toBe("disabled");
    expect(found).toEqual(["EXAMPLE_MODE must be disabled, sandbox, or live"]);
    expect(found.join()).not.toContain("CANARY");
  });

  it.each(["local", "test", "preview"] as const)("refuses live when APP_ENV=%s", (appEnv) => {
    expect(read("live", appEnv).problems).toEqual([
      "EXAMPLE_MODE=live is only allowed when APP_ENV=production",
    ]);
  });

  it("refuses sandbox in production", () => {
    expect(read("sandbox", "production").problems).toEqual([
      "EXAMPLE_MODE=sandbox is not allowed when APP_ENV=production",
    ]);
  });

  it.each([
    ["disabled", "production"],
    ["live", "production"],
    ["sandbox", "preview"],
    ["sandbox", "local"],
    ["disabled", "preview"],
  ] as const)("accepts %s when APP_ENV=%s", (raw, appEnv) => {
    expect(read(raw, appEnv)).toEqual({ mode: raw, problems: [] });
  });
});

// pack:posthog:start
describe("PostHog's public key", () => {
  const SECRET_KEYS = ["phx", "phs", "pha", "phr"].map((prefix) => `${prefix}_CANARY0123456789abcdef`);

  it.each(["disabled", "sandbox"])("refuses a secret PostHog credential with ANALYTICS_MODE=%s", (mode) => {
    for (const key of SECRET_KEYS) {
      const found = problems({ ...base, ANALYTICS_MODE: mode, NEXT_PUBLIC_POSTHOG_KEY: key });
      expect(found).toEqual([
        "NEXT_PUBLIC_POSTHOG_KEY holds a secret PostHog credential (personal, secret or OAuth key); use the project token (phc_...) from Project settings",
      ]);
      expect(found.join()).not.toContain("CANARY");
    }
  });

  it("never echoes the value", () => {
    let message = "";
    try {
      loadServerEnv({ ...base, NEXT_PUBLIC_POSTHOG_KEY: SECRET_KEYS[0] }, serving);
    } catch (error) {
      message = (error as ConfigError).message;
    }
    expect(message).toContain("NEXT_PUBLIC_POSTHOG_KEY");
    expect(message).not.toContain("CANARY");
  });

  it.each(["token", "phc", "phc_ x", "pk_live_x", "sk_test_x"])("requires a project token, not %j", (key) => {
    expect(problems({ ...base, NEXT_PUBLIC_POSTHOG_KEY: key })).toEqual([
      "NEXT_PUBLIC_POSTHOG_KEY must be a PostHog project token (phc_...)",
    ]);
  });

  it("accepts a project token, and an unset or empty key", () => {
    expect(problems({ ...base, ANALYTICS_MODE: "sandbox", NEXT_PUBLIC_POSTHOG_KEY: "phc_x" })).toEqual([]);
    expect(problems({ ...base, NEXT_PUBLIC_POSTHOG_KEY: "phc_x" })).toEqual([]);
    expect(problems({ ...base, NEXT_PUBLIC_POSTHOG_KEY: "" })).toEqual([]);
  });
});
// pack:posthog:end

describe("the Clerk instance's public key (CLERK_JWT_KEY)", () => {
  const pem = RSA_2048;
  const key = (env: Record<string, string | undefined>) => loadServerEnv(env, serving).clerkJwtKey;

  // It generates an RSA key of 4096 bits, whose search for primes can take seconds on a slow runner.
  it(
    "is a 2048-bit RSA key with the exponent 65537, the only kind the proxy's SDK verifies with",
    { timeout: 30_000 },
    () => {
      expect(problems({ ...base, CLERK_JWT_KEY: pem })).toEqual([]);
      expect(problems({ ...base, CLERK_JWT_KEY: pem.replaceAll("\n", "\r\n") })).toEqual([]);
      for (const other of [
        publicPem("ec"),
        publicPem("rsa", { modulusLength: 1024 }),
        publicPem("rsa", { modulusLength: 4096 }),
        publicPem("rsa", { publicExponent: 3 }),
        // The same key framed as PKCS#1, which the SDK cannot cut the modulus out of.
        pem
          .replace("BEGIN PUBLIC KEY", "BEGIN RSA PUBLIC KEY")
          .replace("END PUBLIC KEY", "END RSA PUBLIC KEY"),
        pem.replace(/\n(?=-----END)/, "\nAAAA\n"), // a 2048-bit key with something after it
        pem.replace("\n", "\n "), // a space inside the body, which the SDK keeps in the modulus
      ]) {
        expect(problems({ ...base, CLERK_JWT_KEY: other })).toEqual([JWT_KEY_PROBLEM]);
      }
    },
  );

  it("refuses the wrong key under APP_ENV=test too, as the API does", () => {
    expect(problems({ APP_ENV: "test", CLERK_JWT_KEY: publicPem("ec") })).toContain(JWT_KEY_PROBLEM);
  });

  it("is empty when unset or blank, so the proxy fetches Clerk's key set", () => {
    expect(key(base)).toBe("");
    expect(key({ ...base, CLERK_JWT_KEY: " " })).toBe("");
  });

  it("is the PEM as given, and a one-line value's \\n escapes become line breaks, as in the API", () => {
    expect(key({ ...base, CLERK_JWT_KEY: pem })).toBe(pem);
    expect(key({ ...base, CLERK_JWT_KEY: pem.replaceAll("\n", "\\n") })).toBe(pem);
  });

  it("ends at the last armor line: a trailing line break, real or escaped, is dropped", () => {
    expect(key({ ...base, CLERK_JWT_KEY: `${pem}\n` })).toBe(pem);
    expect(key({ ...base, CLERK_JWT_KEY: `${pem.replaceAll("\n", "\\n")}\\n` })).toBe(pem);
  });

  it("is read from the repository .env", () => {
    expect(isWebVariable("CLERK_JWT_KEY")).toBe(true);
  });
});

describe("the placeholder pair .env.example ships (ENV-04)", () => {
  const PREVIEW = { ...base, ...NAMED, APP_ENV: "preview" };
  const pair = {
    NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: `pk_test_${Buffer.from("clerk.not-configured-yet.invalid$").toString("base64")}`,
    CLERK_SECRET_KEY: "sk_test_clerk_not_configured_yet",
  };
  const PUBLISHABLE_PROBLEM =
    "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is the .env.example placeholder, which no Clerk instance answers, so nobody could sign in to this preview: set the publishable key of your Clerk development instance (Clerk Dashboard > API keys)";
  const SECRET_PROBLEM =
    "CLERK_SECRET_KEY is the .env.example placeholder, so nobody could sign in to this preview: set the secret key of your Clerk development instance (Clerk Dashboard > API keys)";

  it("is refused on a preview, each half on its own, with what to set instead", () => {
    expect(problems(PREVIEW)).toEqual([]);
    expect(
      problems({ ...PREVIEW, NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: pair.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY }),
    ).toEqual([PUBLISHABLE_PROBLEM]);
    expect(problems({ ...PREVIEW, CLERK_SECRET_KEY: pair.CLERK_SECRET_KEY })).toEqual([SECRET_PROBLEM]);
    expect(problems({ ...PREVIEW, ...pair })).toEqual([PUBLISHABLE_PROBLEM, SECRET_PROBLEM]);
    // The build has no secret key: the publishable half is still refused there.
    expect(problems({ ...PREVIEW, ...pair, CLERK_SECRET_KEY: undefined }, { serving: false })).toEqual([
      PUBLISHABLE_PROBLEM,
    ]);
  });

  it("is the pair the repository's .env.example ships", () => {
    const example = readFileSync(path.resolve(import.meta.dirname, "../../../../.env.example"), "utf8");
    const value = (name: string) => new RegExp(`^${name}=(.*)$`, "m").exec(example)?.[1];
    expect({
      NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: value("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY"),
      CLERK_SECRET_KEY: value("CLERK_SECRET_KEY"),
    }).toEqual(pair);
  });

  it("is how the template runs locally and in tests, before a Clerk instance exists", () => {
    expect(problems({ ...base, ...pair })).toEqual([]);
    expect(problems({ ...base, ...pair, APP_ENV: "test" })).toEqual([]);
  });

  it("is refused by its own host only: another Frontend API host under .invalid passes, as the DEC-001 proof uses", () => {
    const elsewhere = `pk_test_${Buffer.from("proof-dec-001.clerk.invalid$").toString("base64")}`;
    expect(problems({ ...PREVIEW, NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: elsewhere })).toEqual([]);
  });
});

describe("the origins sessions are accepted from (ENV-03, SEC-14)", () => {
  const PREVIEW = {
    ...base,
    ...NAMED,
    APP_ENV: "preview",
    APP_BASE_URL: "https://preview.example.com",
  };
  const PLATFORM = {
    VERCEL_ENV: "preview",
    VERCEL_URL: "my-app-abc123-team.vercel.app",
    VERCEL_BRANCH_URL: "my-app-git-feature-team.vercel.app",
  };
  const parties = (env: Record<string, string | undefined>) =>
    loadServerEnv(env, serving).clerkAuthorizedParties;

  it("reads both variables from the repository .env, and the platform's URLs only from the process", () => {
    expect(isWebVariable("APP_BASE_URL")).toBe(true);
    expect(isWebVariable("CLERK_AUTHORIZED_PARTIES")).toBe(true);
    // A file must not imitate the platform: a deployment's own URLs come from Vercel.
    expect(isWebVariable("VERCEL_URL")).toBe(false);
    expect(isWebVariable("VERCEL_BRANCH_URL")).toBe(false);
  });

  it("trusts the origin of APP_BASE_URL when no list is given, and localhost for local development", () => {
    expect(parties(base)).toEqual(["http://localhost:3000"]);
    expect(parties({ ...base, APP_BASE_URL: "http://127.0.0.1:3100/" })).toEqual(["http://127.0.0.1:3100"]);
    expect(parties({ ...PREVIEW })).toEqual(["https://preview.example.com"]);
  });

  it("lists exactly what is named, in the form a browser sends, and never changes the result afterwards", () => {
    const listed = parties({
      ...base,
      CLERK_AUTHORIZED_PARTIES: " HTTP://Localhost:3000/ ,https://App.Example.com:443",
    });
    expect(listed).toEqual(["http://localhost:3000", "https://app.example.com"]);
    expect(Object.isFrozen(listed)).toBe(true);
  });

  it("is a list the proxy can check tokens against only when it names the pages being served", () => {
    expect(problems({ ...base, CLERK_AUTHORIZED_PARTIES: "https://other.example.com" })).toEqual([
      "CLERK_AUTHORIZED_PARTIES must list the origin of APP_BASE_URL",
    ]);
    expect(problems({ ...base, APP_BASE_URL: "https://app.example.com/x" })).toEqual([
      "APP_BASE_URL must be an http(s) origin (scheme, host, optional port; no path or credentials)",
      "CLERK_AUTHORIZED_PARTIES is required (comma-separated frontend origins)",
    ]);
  });

  it("names the variable, never the value, of an entry that is no origin", () => {
    const canary = "https://CANARY-user@a.example/CANARY";
    const found = problems({ ...base, CLERK_AUTHORIZED_PARTIES: `http://localhost:3000,${canary}` });
    expect(found).toEqual([
      "CLERK_AUTHORIZED_PARTIES must list http(s) origins (scheme, host, optional port; no path or credentials)",
    ]);
    expect(found.join()).not.toContain("CANARY");
    expect(problems({ ...base, APP_BASE_URL: canary }).join()).not.toContain("CANARY");
  });

  it("makes a deployment say where it is served from, over https in production", () => {
    expect(problems({ ...PREVIEW, APP_BASE_URL: undefined })).toEqual([
      "APP_BASE_URL is required when APP_ENV=preview",
    ]);
    expect(problems({ ...PREVIEW, APP_BASE_URL: " " })).toEqual([
      "APP_BASE_URL is required when APP_ENV=preview",
    ]);
    const production = {
      ...NAMED,
      APP_ENV: "production",
      NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: livePublishable,
      CLERK_SECRET_KEY: "sk_live_not_a_real_secret",
    };
    expect(problems({ ...production, APP_BASE_URL: "http://app.example.com" })).toEqual([
      "APP_BASE_URL must use https in production",
    ]);
    expect(problems({ ...production, APP_BASE_URL: "HTTPS://App.Example.com:443/" })).toEqual([]);
    // Local development and the tests keep the default.
    expect(problems({ ...base, APP_ENV: "test" })).toEqual([]);
  });

  describe("on a Vercel preview deployment", () => {
    it("also trusts the deployment's own origin and its branch's, after the list and without repeating it", () => {
      expect(parties({ ...PREVIEW, ...PLATFORM })).toEqual([
        "https://preview.example.com",
        "https://my-app-abc123-team.vercel.app",
        "https://my-app-git-feature-team.vercel.app",
      ]);
      expect(
        parties({
          ...PREVIEW,
          ...PLATFORM,
          CLERK_AUTHORIZED_PARTIES: "https://preview.example.com,https://my-app-abc123-team.vercel.app",
        }),
      ).toEqual([
        "https://preview.example.com",
        "https://my-app-abc123-team.vercel.app",
        "https://my-app-git-feature-team.vercel.app",
      ]);
    });

    it.each([
      ["a staging project on Vercel production", { ...PLATFORM, VERCEL_ENV: "production" }],
      ["a development environment", { ...PLATFORM, VERCEL_ENV: "development", APP_ENV: "local" }],
      ["no platform environment", { ...PLATFORM, VERCEL_ENV: undefined }],
    ])("derives nothing on %s", (_label, platform) => {
      expect(parties({ ...PREVIEW, ...platform })).toEqual(["https://preview.example.com"]);
    });

    it("derives nothing in production, even with a preview-looking URL", () => {
      const production = {
        ...NAMED,
        APP_ENV: "production",
        NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: livePublishable,
        CLERK_SECRET_KEY: "sk_live_not_a_real_secret",
        VERCEL_ENV: "production",
        VERCEL_URL: PLATFORM.VERCEL_URL,
      };
      expect(parties(production)).toEqual(["https://app.example.com"]);
    });

    it.each([
      "https://my-app-abc123-team.vercel.app",
      "my-app-abc123-team.vercel.app/x",
      "my-app-abc123-team.vercel.app:3000",
      "MY-APP.vercel.app",
      " my-app-abc123-team.vercel.app",
      "*.vercel.app",
      "localhost",
      "",
    ])("takes only a bare hostname from the platform, not %j", (value) => {
      expect(parties({ ...PREVIEW, ...PLATFORM, VERCEL_URL: value, VERCEL_BRANCH_URL: undefined })).toEqual([
        "https://preview.example.com",
      ]);
    });
  });

  describe("under APP_ENV=test (no Clerk instance)", () => {
    it("defaults nothing, so the proxy checks no token, and checks no entry", () => {
      expect(parties({ APP_ENV: "test" })).toEqual([]);
      expect(parties({ APP_ENV: "test", CLERK_AUTHORIZED_PARTIES: "not an origin" })).toEqual([
        "not an origin",
      ]);
    });
  });
});
// pack:seo:start

describe("the site's address for search engines, from APP_BASE_URL alone (docs/features/seo.md)", () => {
  const origin = (value?: string) => loadServerEnv({ ...base, APP_BASE_URL: value }, serving).siteOrigin;

  it.each([
    [undefined, "http://localhost:3000"],
    ["https://App.Example.com:443/", "https://app.example.com"],
    ["http://127.0.0.1:3100", "http://127.0.0.1:3100"],
  ])("is the origin of %j", (value, expected) => {
    expect(origin(value)).toBe(expected);
  });

  it("has the same default in code that no build configured (a unit test)", async () => {
    vi.stubEnv("NEXT_PUBLIC_SITE_ORIGIN", undefined);
    vi.resetModules();
    const { publicEnv } = await import("./env");
    vi.unstubAllEnvs();
    expect(publicEnv.siteOrigin).toBe(origin(undefined));
  });
});
// pack:seo:end
