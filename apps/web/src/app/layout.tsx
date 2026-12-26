import { ClerkProvider } from "@clerk/nextjs";
import type { Metadata } from "next";
import type { ReactNode } from "react";

import { AppSearchDialog } from "@/features/app-search"; // pack:app-search
import { NotificationBell } from "@/features/notifications"; // pack:notifications
import { rootMetadata } from "@/features/seo"; // pack:seo
import { SiteFooter } from "@/features/site"; // pack:site
import { AnalyticsProvider } from "@/lib/analytics-provider"; // pack:posthog
import { clerkRedirectOrigins } from "@/lib/clerk-redirects";
import { DiagnosticsAccessProvider } from "@/lib/diagnostics-access";
import { PageGate } from "@/ui/page-gate";
import { SiteHeader } from "@/ui/site-header";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "SaaS Template", template: "%s · SaaS Template" },
  description: [
    "Open-source SaaS starter: auth, organizations,",
    "billing,", // pack:stripe
    "and observability.",
  ].join(" "),
};
// Nothing is indexed unless a public page asks, and pages show the site's card (docs/features/seo.md). // pack:seo
Object.assign(metadata, rootMetadata()); // pack:seo

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        {/* telemetry={false}: no SDK telemetry to Clerk, and csp.ts leaves its host out (ADR-0004 §29). */}
        {/* allowedRedirectOrigins: a redirect parameter may name only the authorized parties (SEC-14). */}
        <ClerkProvider
          signInUrl="/sign-in"
          signUpUrl="/sign-up"
          afterSignOutUrl="/"
          telemetry={false}
          allowedRedirectOrigins={clerkRedirectOrigins()}
        >
          <DiagnosticsAccessProvider>
            <a href="#main" className="skip-link">
              Skip to content
            </a>
            <SiteHeader
              signedIn={<NotificationBell />} // pack:notifications
            />
            <main id="main" className="container" tabIndex={-1}>
              <PageGate>{children}</PageGate>
            </main>
            {/* pack:site:start */}
            <SiteFooter />
            {/* pack:site:end */}
            {/* pack:app-search:start */}
            <AppSearchDialog />
            {/* pack:app-search:end */}
          </DiagnosticsAccessProvider>
          {/* pack:posthog:start */}
          <AnalyticsProvider />
          {/* pack:posthog:end */}
        </ClerkProvider>
      </body>
    </html>
  );
}
