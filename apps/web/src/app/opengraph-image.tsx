import { ImageResponse } from "next/og";

import { CARD, cardAlt, cardElement } from "@/features/seo";

/**
 * The site's card, drawn at build time and served at /opengraph-image/card.png (docs/features/seo.md). The `id` puts
 * the extension in the address: without one the proxy would send a signed-out crawler to sign in.
 */
export function generateImageMetadata() {
  return [{ id: CARD.id, alt: cardAlt(), size: CARD.size, contentType: CARD.contentType }];
}

export default function OpengraphImage() {
  return new ImageResponse(cardElement(), CARD.size);
}
