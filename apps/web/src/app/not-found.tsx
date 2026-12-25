import Link from "next/link";

import { rootMetadata } from "@/features/seo"; // pack:seo

export const metadata = { title: "Page not found" };
// Next.js reads a 404's metadata as a level of its own over the root's card file, so the card is named here too, or a // pack:seo
// Vercel preview's card would name the preview deployment's own address (docs/features/seo.md). // pack:seo
Object.assign(metadata, rootMetadata()); // pack:seo

export default function NotFound() {
  return (
    <section className="state state-error">
      <h1>Page not found</h1>
      <p>The page you are looking for does not exist or has moved.</p>
      <div className="button-row">
        <Link className="button button-primary" href="/">
          Go home
        </Link>
        <Link className="button" href="/dashboard">
          Dashboard
        </Link>
      </div>
    </section>
  );
}
