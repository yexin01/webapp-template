import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

/** Where Next.js looks for the root layout: under src/, as this app does, or at the web app's own folder. */
const ROOT_LAYOUTS = ["src/app/layout.tsx", "app/layout.tsx"];

/**
 * The app's name for the pages a search engine reads: the root layout's `title.default`, which `pnpm init-template`
 * writes when it renames the app. next.config.ts reads it when it builds, so there is no second copy of the name.
 */
export function siteNameFromLayout(webDir: string): string {
  const layout = ROOT_LAYOUTS.map((file) => path.join(webDir, file)).find((file) => existsSync(file));
  if (!layout) {
    throw new Error(`${webDir} has no root layout: it is read from ${ROOT_LAYOUTS.join(" or ")}.`);
  }
  const found = /\btitle:\s*\{[^}]*?\bdefault:\s*"((?:[^"\\\n]|\\.)+)"/.exec(readFileSync(layout, "utf8"));
  if (!found?.[1]) {
    throw new Error(
      `${layout} names no app: give its metadata a title: { default: "Your app's name", template: "%s · Your app's name" }.`,
    );
  }
  return JSON.parse(`"${found[1]}"`) as string;
}
