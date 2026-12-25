/**
 * Test support (not a test file itself): loads the feature with the public settings a build would hand it, and a
 * seeded source of generated input.
 */
import { vi } from "vitest";

export type Site = { appEnv: string; origin: string; name: string };

export const SITE: Site = { appEnv: "production", origin: "https://app.example.com", name: "Example App" };

/** Set what next.config.ts would have inlined, before the next import of the feature (vi.resetModules). */
export function stubSite(site: Partial<Site> = {}): Site {
  const chosen = { ...SITE, ...site };
  vi.resetModules();
  vi.stubEnv("NEXT_PUBLIC_APP_ENV", chosen.appEnv);
  vi.stubEnv("NEXT_PUBLIC_SITE_ORIGIN", chosen.origin);
  vi.stubEnv("NEXT_PUBLIC_SITE_NAME", chosen.name);
  return chosen;
}

/** The feature as a page imports it, built with `site`. */
export async function loadSeo(site: Partial<Site> = {}) {
  stubSite(site);
  return import("./index");
}

/** mulberry32: the same sequence in [0, 1) on every run for the same seed. */
export function seeded(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** A string of up to `length` pieces drawn from `alphabet`. */
export function randomText(random: () => number, alphabet: readonly string[], length: number): string {
  const pieces = Math.floor(random() * (length + 1));
  return Array.from({ length: pieces }, () => alphabet[Math.floor(random() * alphabet.length)]).join("");
}
