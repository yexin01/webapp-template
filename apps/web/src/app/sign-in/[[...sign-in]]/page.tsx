import { SignIn } from "@clerk/nextjs";
import { pageMetadata } from "@/features/seo"; // pack:seo

export const metadata = { title: "Sign in" };
// pack:seo:start
// The card of a shared link; a search engine does not list this page (docs/features/seo.md).
Object.assign(
  metadata,
  pageMetadata({ title: metadata.title, description: "Sign in to your account.", path: "/sign-in" }),
);
// pack:seo:end

export default function SignInPage() {
  return (
    <div className="auth-page">
      <SignIn />
    </div>
  );
}
