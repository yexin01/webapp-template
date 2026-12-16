/**
 * Stack frame paths in the web server's Sentry events (OBS-02).
 *
 * The Node SDK records each frame's file as the absolute path the server ran it from, which on a developer's
 * machine lies in a home folder and names the person. Each path is sent relative to the repository instead, as the
 * API sends its own (app/kernel/infrastructure/observability.py). A file outside the repository keeps its path from
 * its first node_modules folder on, or else nothing but its name. A path that is not absolute stays as it is:
 * Node's own files (node:internal/...) and the build output the SDK already renamed (app:///_next/...). One that
 * names a home folder all the same, once read from the root of the file system (a path whose leading separator was
 * cut off, a source path whose `..` climbs out of its project), is rewritten as an absolute path is, as the API does.
 */
import type { Event, StackFrame } from "@sentry/nextjs";

/** The folder dependencies are installed in. */
const PACKAGES = "node_modules";

/** A path from the root of a file system into a home folder: /home/<account>/, /Users/<account>/ or /root/. */
const HOME_FOLDER = /^\/(?:(?:home|Users)\/[^/]+|root)\/./;

/** A path with forward slashes, from a file URL if it is one, without the slash a URL puts before a drive. */
function normalized(path: string): string {
  let local = path.replace(/\\/g, "/");
  if (local.startsWith("file://")) {
    local = local.slice("file://".length);
    try {
      local = decodeURIComponent(local);
    } catch {
      // Not percent-encoded after all: compared as it is.
    }
  }
  return /^\/[A-Za-z]:\//.test(local) ? local.slice(1) : local;
}

/** Whether a normalized path starts at the root of a file system or of a drive. */
const isAbsolute = (path: string) => path.startsWith("/") || /^[A-Za-z]:\//.test(path);

/**
 * A normalized absolute path without `.` or `..` segments or doubled separators, as the API compares its own
 * (`_normalized`): cut as text, a path whose `..` climbs out of the repository or a node_modules folder would keep
 * the folders it climbs back into. A `..` at the root of a file system or a drive stays there. Other paths as they are.
 */
function withoutDotSegments(path: string): string {
  const top = /^(?:[A-Za-z]:)?\//.exec(path)?.[0];
  if (top === undefined) return path;
  const kept: string[] = [];
  for (const segment of path.slice(top.length).split("/")) {
    if (segment === "..") kept.pop();
    else if (segment !== "" && segment !== ".") kept.push(segment);
  }
  return top + kept.join("/");
}

/**
 * The repository the web server runs in, from its working directory: Next.js runs the server from apps/web, on a
 * developer's machine and on Vercel alike. Any other directory is taken as the repository itself. Undefined for the
 * root of a file system or a drive, which holds every home folder, and for a directory that is not absolute.
 */
export function repositoryRoot(workingDirectory: string): string | undefined {
  const directory = withoutDotSegments(normalized(workingDirectory)).replace(/\/+$/, "");
  const root = directory.replace(/\/apps\/web$/, "");
  return isAbsolute(directory) && root !== "" && !/^[A-Za-z]:$/.test(root) ? root : undefined;
}

/**
 * A stack frame's file path without a home folder: relative to `root` when the file is in it, from the file's first
 * node_modules folder on when it is in one, else undefined, each once its dot segments are resolved. A path that is not
 * absolute is returned as it is, unless it names a home folder once read from the root of the file system: it is then
 * cut as that absolute path would be.
 */
export function framePath(path: string, root: string | undefined): string | undefined {
  const given = normalized(path);
  const local = withoutDotSegments(isAbsolute(given) ? given : `/${given}`);
  if (!isAbsolute(given) && !HOME_FOLDER.test(local)) return path;
  if (root !== undefined && local.startsWith(`${root}/`)) return local.slice(root.length + 1);
  const parts = local.split("/");
  const packages = parts.indexOf(PACKAGES);
  return packages !== -1 && packages < parts.length - 1 ? parts.slice(packages).join("/") : undefined;
}

/** The last part of a path: the file's name. */
function fileName(path: string): string {
  const local = normalized(path);
  return local.slice(local.lastIndexOf("/") + 1);
}

/** Rewrites a frame's paths in place: `filename` keeps at least the file's name, `abs_path` goes if nothing is left. */
function rewrite(frame: StackFrame, root: string | undefined): void {
  if (typeof frame.filename === "string") {
    frame.filename = framePath(frame.filename, root) ?? fileName(frame.filename);
  }
  if (typeof frame.abs_path === "string") {
    const kept = framePath(frame.abs_path, root);
    if (kept === undefined) delete frame.abs_path;
    else frame.abs_path = kept;
  }
}

/**
 * An event processor that rewrites the file paths of every stack frame of an event, its exceptions' and its
 * threads', so that none names a home folder. `root` is the repository's directory, undefined where there is none
 * to know (the edge runtime). A path it already rewrote stays as it is, so a frame can pass twice.
 */
export function withoutHomePaths(root: string | undefined): (event: Event) => Event {
  return (event) => {
    const stacks = [...(event.exception?.values ?? []), ...(event.threads?.values ?? [])];
    for (const { stacktrace } of stacks) {
      for (const frame of stacktrace?.frames ?? []) rewrite(frame, root);
    }
    return event;
  };
}
