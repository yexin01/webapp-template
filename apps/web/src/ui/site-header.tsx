import { OrganizationSwitcher, SignInButton, SignUpButton, UserButton } from "@clerk/nextjs";
import Link from "next/link";
import type { ReactNode } from "react";

import { NavLink } from "./nav-link";
import { OperatorOnly } from "./operator-only";
import { SignedInOnly, SignedOutOnly, SignInUnavailable } from "./signed-in-state";
import { ToolsMenu } from "./tools-menu";

/**
 * `signedIn`: what the app puts before the account controls of a signed-in user. The root layout composes it, since
 * ui/ imports no feature.
 */
export function SiteHeader({ signedIn }: { signedIn?: ReactNode }) {
  return (
    <header className="site-header">
      <nav aria-label="Main" className="nav">
        <Link href="/" className="brand">
          SaaS Template
        </Link>
        <SignedInOnly>
          <ul className="nav-links">
            <li>
              <NavLink href="/dashboard">Dashboard</NavLink>
            </li>
            {/* pack:stripe:start */}
            <li>
              <NavLink href="/pro">Pro feature</NavLink>
            </li>
            <li>
              <NavLink href="/billing">Billing</NavLink>
            </li>
            {/* pack:stripe:end */}
            <ToolsMenu />
            {/* pack:flags:start */}
            <OperatorOnly>
              <li>
                <NavLink href="/flags">Feature flags</NavLink>
              </li>
            </OperatorOnly>
            {/* pack:flags:end */}
            <OperatorOnly>
              <li>
                <NavLink href="/integrations">Integrations</NavLink>
              </li>
            </OperatorOnly>
            {/* pack:backoffice:start */}
            <OperatorOnly>
              <li>
                <NavLink href="/backoffice">Operations</NavLink>
              </li>
            </OperatorOnly>
            {/* pack:backoffice:end */}
          </ul>
        </SignedInOnly>
        <div className="nav-actions">
          <SignedInOnly>
            {signedIn}
            <OrganizationSwitcher
              afterSelectOrganizationUrl="/dashboard"
              afterSelectPersonalUrl="/dashboard"
            />
            <UserButton />
          </SignedInOnly>
          <SignedOutOnly>
            <SignInButton>
              <button type="button" className="button">
                Sign in
              </button>
            </SignInButton>
            <SignUpButton>
              <button type="button" className="button button-primary">
                Sign up
              </button>
            </SignUpButton>
          </SignedOutOnly>
          <SignInUnavailable />
        </div>
      </nav>
    </header>
  );
}
