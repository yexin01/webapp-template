// @vitest-environment node
import { PHASE_PRODUCTION_BUILD } from "next/constants";

/** SITE-04: the addresses a search engine reads are built from APP_BASE_URL, when the web app is built. */
async function builtWith(APP_BASE_URL?: string) {
  vi.stubEnv("SKIP_ROOT_ENV_FILE", "1");
  vi.stubEnv("APP_ENV", "test");
  vi.stubEnv("APP_BASE_URL", APP_BASE_URL);
  vi.resetModules();
  const { default: nextConfig } = await import("../../../next.config");
  return nextConfig(PHASE_PRODUCTION_BUILD).env?.NEXT_PUBLIC_SITE_ORIGIN;
}

afterEach(() => vi.unstubAllEnvs());

describe("the public origin next.config.ts hands the web app", () => {
  it("is APP_BASE_URL's, as a browser writes an origin", async () => {
    expect(await builtWith("https://app.example.com")).toBe("https://app.example.com");
    expect(await builtWith("https://App.Example.com:443/")).toBe("https://app.example.com");
  });

  it("is this machine's development server when APP_BASE_URL is unset", async () => {
    expect(await builtWith(undefined)).toBe("http://localhost:3000");
  });
});
