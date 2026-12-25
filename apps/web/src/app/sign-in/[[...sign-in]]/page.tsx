import { pageMetadata } from "@/features/seo"; // pack:seo
import { ClerkForm } from "../clerk-form";

export const metadata = { title: "Sign in" };
// pack:seo:start
// The card of a shared link; a search engine does not list this page (docs/features/seo.md).
Object.assign(
  metadata,
  pageMetadata({ title: metadata.title, description: "Sign in to your account.", path: "/sign-in" }),
);
// pack:seo:end

export default function SignInPage() {
  return <ClerkForm form="sign-in" />;
}
