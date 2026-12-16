import { clerkFrontendApiOrigin } from "./csp";

/**
 * Whether an entry is an http(s) origin exactly as a browser writes it (scheme, host, optional port; no path,
 * credentials, or trailing slash), and has no `*`: Clerk reads each entry as a pattern in which `*` matches
 * anything.
 */
function isExactOrigin(entry: string): boolean {
  if (entry.includes("*")) return false;
  try {
    const url = new URL(entry);
    return (url.protocol === "https:" || url.protocol === "http:") && url.origin === entry;
  } catch {
    return false;
  }
}

/**
 * The origins Clerk may send a visitor to after signing in, signing up, or signing out, besides the page's own
 * origin, which it always allows: its `allowedRedirectOrigins` (SEC-14, T-19). Left to its default, Clerk also
 * allows the registrable domain of the Frontend API host and every subdomain of it (`https://*.<eTLD+1>`), so
 * `/sign-in?redirect_url=https://anything.<eTLD+1>/...` would send a signed-in visitor to any sibling host:
 * user content, a forgotten preview, a dangling DNS record.
 *
 * The list is the origins sessions are accepted from (CLERK_AUTHORIZED_PARTIES, which next.config.ts checks and
 * hands down as NEXT_PUBLIC_CLERK_AUTHORIZED_PARTIES), plus, for a development instance (a `pk_test_` key), its
 * Frontend API origin, which Clerk's default adds there too. An entry that is not an exact origin is left out
 * rather than widening the list. An empty list (under APP_ENV=test only, where there is no Clerk instance and
 * nothing is checked) leaves Clerk its default.
 */
export function allowedRedirectOrigins(
  authorizedParties: string | undefined,
  publishableKey: string | undefined,
): string[] {
  const origins = [
    ...new Set(
      (authorizedParties ?? "")
        .split(",")
        .map((entry) => entry.trim())
        .filter(isExactOrigin),
    ),
  ];
  const frontendApi = publishableKey?.startsWith("pk_test_") ? clerkFrontendApiOrigin(publishableKey) : null;
  if (origins.length > 0 && frontendApi && !origins.includes(frontendApi)) origins.push(frontendApi);
  return origins;
}

/** The list for the root layout's ClerkProvider, from the values next.config.ts hands down. */
export function clerkRedirectOrigins(): string[] {
  return allowedRedirectOrigins(
    process.env.NEXT_PUBLIC_CLERK_AUTHORIZED_PARTIES,
    process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY,
  );
}
