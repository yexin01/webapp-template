import { mkdtempSync, realpathSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

/**
 * A new folder under the system's temporary folder, removed after the test (`t` is the test's context).
 * It returns the real path: macOS's temporary folder is a symlink (/var -> /private/var) and git reports
 * physical paths, so a path compared with git's output must be the real one.
 */
export function tempDir(t) {
  const dir = realpathSync(mkdtempSync(path.join(tmpdir(), "factory-test-")));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return dir;
}
