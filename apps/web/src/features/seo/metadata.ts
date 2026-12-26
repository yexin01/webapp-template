import type { Metadata } from "next";

import { publicEnv } from "@/lib/env";

import { absoluteUrl } from "./address";
import { CARD, cardAlt } from "./card";
import { mayBeIndexed } from "./indexing";

/** A card a page draws of its own (docs/features/seo.md): the path it is served at, and what it shows. */
export type Card = { path: string; alt: string };

const siteCard = (): Card => ({ path: CARD.path, alt: cardAlt() });

const images = ({ path, alt }: Card) => [
  { url: absoluteUrl(path), ...CARD.size, alt, type: CARD.contentType },
];

const robots = (index: boolean) => ({ index, follow: index });

/**
 * The root layout's metadata: nothing is indexed unless a page asks (pageMetadata), and a page without a card of its
 * own shows the site's. The card is named here with the site's origin: for the image file of app/opengraph-image.tsx
 * alone, Next.js would put a Vercel preview deployment's own address before it. The 404 page merges it too
 * (app/not-found.tsx): Next.js reads its metadata as a level of its own over that file.
 */
export function rootMetadata(): Metadata {
  return {
    metadataBase: new URL(publicEnv.siteOrigin),
    robots: robots(false),
    openGraph: { type: "website", siteName: publicEnv.siteName, images: images(siteCard()) },
    twitter: { card: "summary_large_image" },
  };
}

/** A public page's metadata: title, description, canonical address, cards, and whether it may be indexed. */
export function pageMetadata({
  title,
  description,
  path,
  card = siteCard(),
}: {
  /** Omit on the home page: it is titled with the app's name alone, without the title template. */
  title?: string;
  description: string;
  /** The page's own path, as PUBLIC_PAGES names it. */
  path: string;
  card?: Card;
}): Metadata {
  if (/[?#]/.test(path)) {
    throw new Error(`${JSON.stringify(path)} is not a page's path: it holds a query or a fragment.`);
  }
  const url = absoluteUrl(path);
  const heading = title ?? publicEnv.siteName;
  const shown = images(card);
  return {
    title: title ?? { absolute: publicEnv.siteName },
    description,
    alternates: { canonical: url },
    openGraph: {
      type: "website",
      siteName: publicEnv.siteName,
      title: heading,
      description,
      url,
      images: shown,
    },
    twitter: { card: "summary_large_image", title: heading, description, images: shown },
    robots: robots(mayBeIndexed(path)),
  };
}
