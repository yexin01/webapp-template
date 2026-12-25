// @vitest-environment node
import { afterEach, describe, expect, it, vi } from "vitest";

import { isPublicPage } from "@/lib/page-access";

import { loadSeo, randomText, seeded, SITE } from "./site.testing";

afterEach(() => vi.unstubAllEnvs());

const card = {
  url: "https://app.example.com/opengraph-image/card.png",
  width: 1200,
  height: 630,
  alt: "Example App. Sign in to get started.",
  type: "image/png",
};

describe("rootMetadata", () => {
  it("lets no page be indexed, and names the site's origin, its name and its card", async () => {
    const { rootMetadata } = await loadSeo();
    expect(rootMetadata()).toEqual({
      metadataBase: new URL("https://app.example.com"),
      robots: { index: false, follow: false },
      openGraph: { type: "website", siteName: "Example App", images: [card] },
      twitter: { card: "summary_large_image" },
    });
  });
});

// Why the card is named in the metadata, with its whole address: for the image file alone, Next.js takes a preview
// deployment's own address, whatever metadataBase says.
it("Next.js would put a Vercel preview's own address before a relative card image", async () => {
  const { getSocialImageMetadataBaseFallback } = await import("next/dist/lib/metadata/resolvers/resolve-url");
  vi.stubEnv("NODE_ENV", "production");
  vi.stubEnv("VERCEL_ENV", "preview");
  vi.stubEnv("VERCEL_URL", "preview-abc.vercel.app");
  const site = new URL("https://app.example.com");
  expect(getSocialImageMetadataBaseFallback(site).href).toBe("https://preview-abc.vercel.app/");
});

describe("pageMetadata", () => {
  it("gives a public page its title, description, canonical address and cards, indexed in production", async () => {
    const { pageMetadata } = await loadSeo();
    expect(pageMetadata({ title: "Pricing", description: "What it costs.", path: "/" })).toEqual({
      title: "Pricing",
      description: "What it costs.",
      alternates: { canonical: "https://app.example.com/" },
      openGraph: {
        type: "website",
        siteName: "Example App",
        title: "Pricing",
        description: "What it costs.",
        url: "https://app.example.com/",
        images: [card],
      },
      twitter: {
        card: "summary_large_image",
        title: "Pricing",
        description: "What it costs.",
        images: [card],
      },
      robots: { index: true, follow: true },
    });
  });

  it("names the site alone, without the title template, when a page gives no title (the home page)", async () => {
    const { pageMetadata } = await loadSeo();
    const metadata = pageMetadata({ description: "What it does.", path: "/" });
    expect(metadata.title).toEqual({ absolute: SITE.name });
    expect(metadata.openGraph).toMatchObject({ title: SITE.name });
  });

  it.each(["local", "test", "preview"])(
    "keeps the site's addresses and lets nothing be indexed in %s",
    async (appEnv) => {
      const { pageMetadata } = await loadSeo({ appEnv });
      const metadata = pageMetadata({ description: "What it does.", path: "/" });
      expect(metadata.robots).toEqual({ index: false, follow: false });
      expect(metadata.alternates).toEqual({ canonical: "https://app.example.com/" });
    },
  );

  it("never indexes a page that is not public, whatever path it is given", async () => {
    const { pageMetadata } = await loadSeo();
    const random = seeded(77);
    const segments = [
      "/",
      "/",
      "dashboard",
      "sign-in",
      "sign-up",
      "sign-inx",
      "Sign-in",
      "%73",
      "é",
      "a",
      "-",
    ];
    const paths = Array.from({ length: 2000 }, () => `/${randomText(random, segments, 5)}`);
    let held = 0;
    for (const path of ["/dashboard", "/Sign-in", "/%73ign-in", ...paths]) {
      if (isPublicPage(path) || path.startsWith("//")) continue;
      held += 1;
      expect(pageMetadata({ description: "d", path }).robots, path).toEqual({ index: false, follow: false });
    }
    expect(held, "the generator makes paths of pages behind the sign-in").toBeGreaterThan(500);
  });

  it("never indexes a public page that is not meant to be found", async () => {
    const { pageMetadata } = await loadSeo();
    const metadata = pageMetadata({ title: "Sign in", description: "d", path: "/sign-in" });
    expect(metadata.robots).toEqual({ index: false, follow: false });
    expect(metadata.alternates).toEqual({ canonical: "https://app.example.com/sign-in" });
  });

  it("takes a card of the page's own, on the site", async () => {
    const { pageMetadata } = await loadSeo();
    const metadata = pageMetadata({
      title: "Pricing",
      description: "d",
      path: "/pricing",
      card: { path: "/pricing/opengraph-image/card.png", alt: "The prices" },
    });
    const own = {
      ...card,
      url: "https://app.example.com/pricing/opengraph-image/card.png",
      alt: "The prices",
    };
    expect(metadata.openGraph).toMatchObject({ images: [own] });
    expect(metadata.twitter).toMatchObject({ images: [own] });
  });

  it.each(["/?utm=1", "/#top", "//evil.test", "https://evil.test/", "/a/.."])(
    "refuses %j as a page's path: a canonical address names a page of this application",
    async (path) => {
      const { pageMetadata } = await loadSeo();
      expect(() => pageMetadata({ description: "d", path })).toThrow(/path/);
    },
  );

  it("refuses a card that is not a path of this application", async () => {
    const { pageMetadata } = await loadSeo();
    const card = { path: "https://evil.test/card.png", alt: "x" };
    expect(() => pageMetadata({ description: "d", path: "/", card })).toThrow(
      /not a path of this application/,
    );
  });
});
