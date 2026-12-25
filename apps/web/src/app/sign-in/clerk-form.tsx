"use client";

import { SignIn, SignUp } from "@clerk/nextjs";

import { ApiError } from "@/lib/api/errors";
import { reloadPage, useClerkUnavailable } from "@/lib/use-resource";
import { ErrorState, LoadingState } from "@/ui/state-views";

/**
 * Clerk's sign-in or sign-up form, which is all the page of either holds. Clerk draws nothing until clerk-js has
 * loaded, so a state of the app's own stands in until then, carrying the page's one h1 (FE-01) and replaced by
 * Clerk's; where Clerk cannot load, the page says so and offers a reload (§16.4).
 */
export function ClerkForm({ form }: { form: "sign-in" | "sign-up" }) {
  const unavailable = useClerkUnavailable();
  if (unavailable) return <ErrorState error={ApiError.authUnavailable()} onRetry={reloadPage} heading />;
  const loading = <LoadingState heading />;
  return (
    <div className="auth-page">
      {form === "sign-in" ? <SignIn fallback={loading} /> : <SignUp fallback={loading} />}
    </div>
  );
}
