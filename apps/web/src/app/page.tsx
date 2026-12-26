import { SignUpButton } from "@clerk/nextjs";
import type { Metadata } from "next"; // pack:site
import Link from "next/link";

import { indexedPage, LandingSections } from "@/features/site"; // pack:site
import { OperatorOnly } from "@/ui/operator-only";
import { SignedInOnly, SignedOutOnly } from "@/ui/signed-in-state";

// pack:site:start
export const metadata: Metadata = indexedPage("/");

// pack:site:end
/** What the template gives, one clause a line: a pack's clause goes with the pack. */
const LEAD = [
  "Authentication, organizations,",
  "Free and Pro billing,", // pack:stripe
  "and observability — with tenant isolation enforced on the server.",
].join(" ");

export default function HomePage() {
  return (
    // pack:site:start
    <>
      {/* pack:site:end */}
      <section className="hero">
        <h1>Ship your SaaS on a secure foundation</h1>
        <p className="lead">{LEAD}</p>
        <div className="button-row">
          <SignedInOnly>
            <Link className="button button-primary" href="/dashboard">
              Open dashboard
            </Link>
            <OperatorOnly>
              <Link className="button" href="/integrations">
                Check integrations
              </Link>
            </OperatorOnly>
          </SignedInOnly>
          <SignedOutOnly>
            <SignUpButton>
              <button type="button" className="button button-primary">
                Get started free
              </button>
            </SignUpButton>
          </SignedOutOnly>
        </div>
      </section>
      {/* pack:site:start */}
      <LandingSections />
    </>
    // pack:site:end
  );
}
