import { publicEnv } from "@/lib/env";

/** The card a page shows in a message or a social post, drawn at build time by app/opengraph-image.tsx. */
export const CARD = {
  id: "card.png",
  /** Served here. The extension lets the proxy's matcher skip it: a crawler signed out is not sent to sign in. */
  path: "/opengraph-image/card.png",
  size: { width: 1200, height: 630 },
  contentType: "image/png",
  /** The card's second line, under the app's name: write your product's here, in characters the font draws. */
  line: "Sign in to get started.",
} as const;

/** What the card shows, for a reader who does not see it. */
export function cardAlt(): string {
  return `${publicEnv.siteName}. ${CARD.line}`;
}

/** The card's picture as next/og draws it: the app's name and one line, in the font next/og ships. */
export function cardElement() {
  return (
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        flexDirection: "column",
        justifyContent: "center",
        padding: 96,
        backgroundColor: "#0f172a",
        color: "#f8fafc",
      }}
    >
      <div style={{ display: "flex", fontSize: 80 }}>{publicEnv.siteName}</div>
      <div style={{ display: "flex", fontSize: 40, marginTop: 32, color: "#cbd5e1" }}>{CARD.line}</div>
    </div>
  );
}
