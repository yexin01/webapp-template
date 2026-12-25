/**
 * The public half of the configuration (ENV-03): env.server.ts validates each value without the space around it,
 * so the browser must get it that way too.
 */
import { DEFAULT_POSTHOG_HOST } from "./env"; // pack:posthog

afterEach(() => {
  vi.unstubAllEnvs();
  vi.resetModules();
});

/** `publicEnv` as a build with these variables holds it. */
async function publicEnvWith(variables: Record<string, string>) {
  for (const [name, value] of Object.entries(variables)) vi.stubEnv(name, value);
  vi.resetModules();
  return (await import("./env")).publicEnv;
}

describe("the public configuration", () => {
  it("drops the space and line break around the Clerk publishable key", async () => {
    const env = await publicEnvWith({ NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: " pk_test_example\n" });
    expect(env.clerkPublishableKey).toBe("pk_test_example");
  });

  // pack:posthog:start
  it("drops them around the PostHog token and host, and reads a blank host as unset", async () => {
    const spaced = await publicEnvWith({
      NEXT_PUBLIC_POSTHOG_KEY: "phc_example\n",
      NEXT_PUBLIC_POSTHOG_HOST: " https://eu.i.posthog.com ",
    });
    expect(spaced.analytics).toMatchObject({ key: "phc_example", host: "https://eu.i.posthog.com" });
    const blank = await publicEnvWith({ NEXT_PUBLIC_POSTHOG_HOST: "  " });
    expect(blank.analytics.host).toBe(DEFAULT_POSTHOG_HOST);
  });
  // pack:posthog:end

  // pack:sentry:start
  it("drops them around the Sentry DSN, which the SDK would refuse with a space in front", async () => {
    const env = await publicEnvWith({
      NEXT_PUBLIC_SENTRY_DSN: " https://public@o1.ingest.sentry.io/1\n",
    });
    expect(env.errorReporting.dsn).toBe("https://public@o1.ingest.sentry.io/1");
  });
  // pack:sentry:end
});
