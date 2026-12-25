import { ClerkForm } from "../clerk-form";

export const metadata = { title: "Sign in" };

export default function SignInPage() {
  return <ClerkForm form="sign-in" />;
}
