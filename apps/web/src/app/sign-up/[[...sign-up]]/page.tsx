import { pageMetadata } from "@/features/seo"; // pack:seo
import { ClerkForm } from "../../sign-in/clerk-form";

export const metadata = { title: "Sign up" };
// pack:seo:start
// The card of a shared link; a search engine does not list this page (docs/features/seo.md).
Object.assign(
  metadata,
  pageMetadata({ title: metadata.title, description: "Create an account.", path: "/sign-up" }),
);
// pack:seo:end

export default function SignUpPage() {
  return <ClerkForm form="sign-up" />;
}
