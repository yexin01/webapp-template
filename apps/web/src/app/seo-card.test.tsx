// @vitest-environment node
import { AsyncLocalStorage } from "node:async_hooks";
import path from "node:path";

import type { Metadata } from "next";
import { unstable_doesMiddlewareMatch } from "next/experimental/testing/server";
import { ImageResponse } from "next/og";

import { siteNameFromLayout } from "../seo.build";

// The proxy's session check is not under test: only which addresses its matcher takes.
vi.mock("@clerk/nextjs/server", () => ({ clerkMiddleware: () => () => undefined }));

/** The addresses asked for over the network while drawing: each is refused, so nothing leaves the machine. */
const fetched: string[] = [];

beforeAll(() => {
  vi.stubGlobal("AsyncLocalStorage", AsyncLocalStorage);
  const real = globalThis.fetch;
  vi.stubGlobal("fetch", async (input: string | URL, init?: RequestInit) => {
    const address = String(input);
    // next/og loads its own WebAssembly from a data: address, which names no server.
    if (address.startsWith("data:")) return real(address, init);
    fetched.push(address);
    throw new Error("a test fetches nothing");
  });
});
beforeEach(() => fetched.splice(0));
afterAll(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

async function load(name = "Example App") {
  vi.resetModules();
  vi.stubEnv("NEXT_PUBLIC_SITE_NAME", name);
  vi.stubEnv("NEXT_PUBLIC_SITE_ORIGIN", "https://app.example.com");
  return { route: await import("./opengraph-image"), feature: await import("@/features/seo") };
}

/** The size a PNG declares in its header. */
function pngSize(bytes: Uint8Array): { width: number; height: number } {
  expect(Array.from(bytes.slice(0, 8))).toEqual([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  const view = new DataView(bytes.buffer, bytes.byteOffset);
  return { width: view.getUint32(16), height: view.getUint32(20) };
}

// Each test loads the module it asks about anew, the root layout among them: slow on a busy machine.
describe("the card image", { timeout: 30_000 }, () => {
  it("is named card.png, so that its address ends as the proxy's matcher skips", async () => {
    const { route, feature } = await load();
    expect(route.generateImageMetadata()).toEqual([
      {
        id: "card.png",
        alt: "Example App. Sign in to get started.",
        size: { width: 1200, height: 630 },
        contentType: "image/png",
      },
    ]);
    expect(feature.CARD.path).toBe(`/opengraph-image/${feature.CARD.id}`);
    const { config } = await import("@/proxy");
    for (const address of [
      feature.CARD.path,
      `${feature.CARD.path}?0123abcd`,
      "/robots.txt",
      "/sitemap.xml",
    ]) {
      const url = `https://app.example.com${address}`;
      expect(unstable_doesMiddlewareMatch({ config, url }), address).toBe(false);
    }
  });

  it("is a PNG of 1200 by 630 drawn from the app's own name, with nothing fetched", async () => {
    const { route } = await load(siteNameFromLayout(path.resolve(import.meta.dirname, "../..")));
    const response = route.default();
    expect(response.headers.get("content-type")).toBe("image/png");
    const bytes = await response.arrayBuffer().catch(() => new ArrayBuffer(0));
    expect(
      fetched,
      "next/og fetches a font for a character its own lacks: keep to them in the app's name and CARD.line",
    ).toEqual([]);
    expect(pngSize(new Uint8Array(bytes))).toEqual({ width: 1200, height: 630 });
  });

  // What the guide says of a card of a page's own: the address Next.js gives one, before the id of its image.
  it("has its address from the page's folder, with a suffix under a route group", async () => {
    const { fillMetadataSegment } = await import("next/dist/lib/metadata/get-metadata-route");
    expect(fillMetadataSegment("/pricing", {}, "opengraph-image", false)).toBe("/pricing/opengraph-image");
    expect(fillMetadataSegment("/(shop)/pricing", {}, "opengraph-image", false)).toMatch(
      /^\/pricing\/opengraph-image-[a-z0-9]+$/,
    );
  });

  // A 404 is a level of its own over the root's image file, and a level that names no image takes the file's, for which
  // Next.js takes a preview deployment's own address, whatever metadataBase says (metadata.test.ts). So not-found.tsx
  // names the card too: its images replace the file's, and Twitter's card takes the same.
  it("is named with the site's origin on the 404 page too, under a Vercel preview's variables", async () => {
    await load();
    onTestFinished(() => void vi.unstubAllEnvs());
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("VERCEL_ENV", "preview");
    vi.stubEnv("VERCEL_BRANCH_URL", "app-git-branch.vercel.app");
    vi.stubEnv("VERCEL_URL", "preview-abc.vercel.app");
    const [{ metadata: layout }, { metadata }] = await Promise.all([
      import("./layout"),
      import("./not-found"),
    ]);
    const notFound = metadata as Metadata;
    expect([notFound.openGraph?.images ?? []].flat()).toEqual([
      expect.objectContaining({ url: "https://app.example.com/opengraph-image/card.png" }),
    ]);
    // The page stays out of search, and naming the card gives it nothing else: beside its title, the export says only
    // what the root layout says.
    expect(notFound.robots).toEqual({ index: false, follow: false });
    const { metadataBase, robots, openGraph, twitter } = layout;
    expect(notFound).toEqual({ title: "Page not found", metadataBase, robots, openGraph, twitter });
  });

  it.each([
    [
      "a font for a character the shipped one lacks, at Google Fonts",
      "漢字",
      "https://fonts.googleapis.com/",
    ],
    ["a picture for an emoji, at jsDelivr", "\u{1F600}", "https://cdn.jsdelivr.net/"],
  ])("would fetch %s, and this test would see it", async (_what, text, origin) => {
    await new ImageResponse(<div style={{ display: "flex" }}>{text}</div>, { width: 1200, height: 630 })
      .arrayBuffer()
      .catch(() => undefined);
    expect(fetched.join(" ")).toContain(origin);
  });
});
