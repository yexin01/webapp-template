import type { ReactNode } from "react";

/**
 * Whether `address` is a web address: the only kind that is made a link, or followed. What a person, a page, a model
 * or a provider gives may be any text where an address belongs, `javascript:` among them.
 */
export const isWebAddress = (address: string): boolean => /^https?:\/\//i.test(address);

/**
 * A link to an address that is not the app's: one that a person, a page, a model or a provider gave. It opens in
 * another tab, so that this page and what is under way on it stay, and tells the other site nothing of this one.
 * A screen reader is told that it does. The caller decides which addresses are links: only web addresses
 * (`isWebAddress`).
 */
export function OutsideLink({
  href,
  className,
  children,
}: {
  href: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <a className={className} href={href} rel="noopener noreferrer nofollow" target="_blank">
      {children}
      {/* No space comes before them: it would show, underlined, and be copied. */}
      <span className="visually-hidden new-tab-words">, opens in a new tab</span>
    </a>
  );
}
