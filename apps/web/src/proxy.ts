import { clerkMiddleware } from "@clerk/nextjs/server";
import { type NextRequest, NextResponse } from "next/server";

import { isPublicPage, signInUrlFor } from "@/lib/page-access";

// The origins a session token may have been issued for (its azp claim), derived by next.config.ts from
// CLERK_AUTHORIZED_PARTIES and APP_BASE_URL with the API's rules. Empty only under APP_ENV=test.
const authorizedParties = (process.env.NEXT_PUBLIC_CLERK_AUTHORIZED_PARTIES ?? "").split(",").filter(Boolean);
// The instance's PEM public key from CLERK_JWT_KEY, derived by next.config.ts. Set, the proxy verifies session
// tokens with it and never fetches Clerk's key set. Empty: it fetches the set, as before.
const jwtKey = process.env.NEXT_PUBLIC_CLERK_JWT_KEY ?? "";
// Where a refusal may name the configuration: local, test and preview. Any other APP_ENV, or none (the build
// did not pass it down), counts as production, so the refusal names nothing.
const explainsRefusals = ["local", "test", "preview"].includes(process.env.NEXT_PUBLIC_APP_ENV ?? "");

/**
 * Page access for presentation only (FE-05): a signed-out visitor is sent to
 * sign-in from every page except the ones listed in lib/page-access.ts, so a
 * new page requires sign-in by default. Every API operation is authorized
 * independently by the Python backend; this never replaces it. The browser
 * half is the page gate (ui/page-gate.tsx), for a deployment where this does
 * not run.
 *
 * The proxy builds the redirect itself, as the page gate does, instead of
 * calling `auth.protect()`: Clerk builds that one from the forwarded host and
 * protocol headers, which a client can set, and puts the absolute address in
 * the return path (SEC-14). Here the return path is relative by construction
 * (signInUrlFor), and a session with a step left to finish (pending) goes to
 * the sign-in flow's tasks, as protect() sends it.
 */
export default clerkMiddleware(
  async (auth, request) => {
    const { pathname, search } = request.nextUrl;
    if (isPublicPage(pathname)) return;
    const { userId, sessionStatus } = await auth();
    if (userId) return;
    const refused = refusedSessionOrigin(request);
    if (refused !== undefined) return notSetUpForSignIn(refused);
    const signIn = signInUrlFor(pathname, search);
    const target = sessionStatus === "pending" ? signIn.replace("/sign-in?", "/sign-in/tasks?") : signIn;
    return NextResponse.redirect(new URL(target, request.url));
  },
  {
    signInUrl: "/sign-in",
    signUpUrl: "/sign-up",
    authorizedParties: authorizedParties.length > 0 ? authorizedParties : undefined,
    jwtKey: jwtKey || undefined,
  },
);

/**
 * The origin of the session this visitor signed in with at this very address, when that origin is not one the
 * proxy accepts sessions from. Such a visitor counts as signed out here, and the sign-in page, which sees
 * the session, sends them straight back: a loop. The token is decoded, not verified: this only chooses which
 * refusal the visitor sees, and grants nothing.
 */
function refusedSessionOrigin(request: NextRequest): string | undefined {
  if (authorizedParties.length === 0) return undefined; // no origin is checked (APP_ENV=test)
  const host = request.headers.get("host")?.toLowerCase();
  for (const { name, value } of request.cookies.getAll()) {
    if (name !== "__session" && !name.startsWith("__session_")) continue;
    const azp = claimedOrigin(value);
    if (azp !== undefined && !authorizedParties.includes(azp) && new URL(azp).host === host) return azp;
  }
  return undefined;
}

/** The `azp` claim of a token, when it is an http(s) origin. */
function claimedOrigin(token: string): string | undefined {
  const payload = token.split(".")[1] ?? "";
  try {
    const { azp } = JSON.parse(Buffer.from(payload, "base64url").toString("utf8")) as { azp?: unknown };
    if (typeof azp !== "string" || !/^https?:\/\/[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?$/.test(azp))
      return undefined;
    return new URL(azp).origin === azp ? azp : undefined;
  } catch {
    return undefined;
  }
}

/** A plain refusal instead of the redirect that would loop. Outside production it names the setting to change. */
function notSetUpForSignIn(origin: string): NextResponse {
  const detail = explainsRefusals
    ? ` Sessions started at ${origin} are refused: CLERK_AUTHORIZED_PARTIES lists ${authorizedParties.join(", ")}.` +
      " Add this origin to it and build the web app again, or open the app at a listed origin."
    : "";
  return new NextResponse(`This address is not set up for sign-in.${detail}\n`, {
    status: 403,
    headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" },
  });
}

export const config = {
  matcher: [
    // Skip Next internals, static files, and the rewritten Python API (/api/v1),
    // whose webhooks need the raw body and whose auth is enforced server-side.
    "/((?!_next|api/v1|[^?]*\\.(?:html?|css|js(?!on)|jpe?g|webp|png|gif|svg|ttf|woff2?|ico|csv|docx?|xlsx?|zip|webmanifest|txt|xml)).*)",
    // Clerk's Frontend API proxy and the clerk-js files it serves end in .js, which the pattern above skips.
    "/__clerk/(.*)",
  ],
};
