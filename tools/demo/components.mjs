/**
 * The two scripts Clerk serves to every page: its client, which the web app has installed, and its components (the
 * organization switcher, the account menu, the sign-in form), which no package of the app contains. They come from
 * the npm registry once, in the version and with the checksum below, and stay in node_modules/.cache.
 */
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { execFileSync } from "node:child_process";
import path from "node:path";

const VERSION = "1.47.5";
const INTEGRITY = "sha512-x5CT1hAfiz+VQBcfxaLDAxVkpNvuBSKWmmXyV2kLiM5xRhOXhtIGDjGIjrdyR6OgV6lcynWGvPcgfEJNQwHP2Q==";

/** Resolves with `(package, file) => bytes`. */
export async function clerkComponents(root, say) {
  const cache = path.join(root, "node_modules/.cache/demo");
  const folder = path.join(cache, `clerk-ui-${VERSION}`);
  if (!existsSync(folder)) {
    say("Fetching Clerk's components from the npm registry (once).");
    const response = await fetch(`https://registry.npmjs.org/@clerk/ui/-/ui-${VERSION}.tgz`).catch((error) => {
      throw new Error(`the npm registry could not be reached for @clerk/ui ${VERSION}: ${error.cause?.message ?? error.message}`);
    });
    if (!response.ok) throw new Error(`the npm registry answered ${response.status} for @clerk/ui ${VERSION}`);
    const archive = Buffer.from(await response.arrayBuffer());
    if (`sha512-${createHash("sha512").update(archive).digest("base64")}` !== INTEGRITY) {
      throw new Error(`@clerk/ui ${VERSION} from the npm registry is not the file this demo knows: its checksum differs`);
    }
    mkdirSync(cache, { recursive: true });
    const made = mkdtempSync(path.join(cache, "new-"));
    writeFileSync(path.join(made, "ui.tgz"), archive);
    execFileSync("tar", ["-xzf", "ui.tgz", "package/dist"], { cwd: made });
    renameSync(path.join(made, "package"), folder);
    rmSync(made, { recursive: true });
  }
  const folders = { ui: folder, "clerk-js": path.join(root, "apps/web/node_modules/@clerk/clerk-js") };
  return (name, file) => readFile(path.join(folders[name], "dist", file));
}
