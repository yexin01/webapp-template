"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ComponentProps } from "react";

type NavLinkProps = Omit<ComponentProps<typeof Link>, "href" | "aria-current"> & {
  /** An absolute path of this app, without a trailing slash. */
  href: string;
};

/** Whether the page being shown is `href` or below it: /dashboard is current on /dashboard/projects, and / only on /. */
export function isCurrent(pathname: string, href: string): boolean {
  if (href === "/") return pathname === "/";
  return pathname === href || pathname.startsWith(`${href}/`);
}

/**
 * A link to a page of this app that says so when it points at the page being shown (aria-current="page"), so that
 * assistive technology can tell which item of the navigation is the current one. The header stays a Server
 * Component: only this link reads the pathname in the browser.
 */
export function NavLink({ href, ...props }: NavLinkProps) {
  const pathname = usePathname();
  return <Link href={href} aria-current={isCurrent(pathname, href) ? "page" : undefined} {...props} />;
}
