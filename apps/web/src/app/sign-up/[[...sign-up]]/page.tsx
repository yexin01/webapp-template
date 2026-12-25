import { SignUp } from "@clerk/nextjs";
import { pageMetadata } from "@/features/seo"; // pack:seo

export const metadata = { title: "Sign up" };
// pack:seo:start
// The card of a shared link; a search engine does not list this page (docs/features/seo.md).
Object.assign(
  metadata,
  pageMetadata({ title: metadata.title, description: "Create an account.", path: "/sign-up" }),
);
// pack:seo:end

export default function SignUpPage() {
  return (
    <div className="auth-page">
      <SignUp />
    </div>
  );
}
