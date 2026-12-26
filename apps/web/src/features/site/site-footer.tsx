import Link from "next/link";

import styles from "./site.module.css";

/** At the foot of every page: the links to the legal pages (SITE-03). */
export function SiteFooter() {
  return (
    <footer className={styles.footer}>
      <nav className={styles.links} aria-label="Legal">
        <Link href="/terms">Terms of service</Link>
        <Link href="/privacy">Privacy policy</Link>
      </nav>
    </footer>
  );
}
